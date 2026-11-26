"""② 변경 감지 — 재료를 모으고(material), 에이전트가 쓴 수정안을 기계로 검증하고(verify), 승인된 것만 반영한다(apply).

스크립트는 LLM을 부르지 않는다. 발화 분류(추가/수정/폐기)·기존 항목 연결·수정안 문장은 skill을 실행 중인 에이전트가 쓴다.
판단하는 에이전트가 방금 그 작업을 한 당사자이므로, 이 스크립트가 편향 방지 장치 두 개를 맡는다.
  1. 인용 대조: 근거 인용이 그 위치(session_id, seq)의 사용자 발화 원문에 글자 그대로 있어야 한다.
     근거에는 사용자 발화가 최소 하나 있어야 한다(에이전트 말만으로는 spec이 바뀌지 않는다).
  2. 반영은 승인된 수정안만: verify를 통과하고 승인(--approve / 데모 모드 --approve-all)된 것만 spec/에 쓴다.

usage:
  python detect_changes.py material --events E.jsonl --spec spec/ [--session S] [--turns 3-7] [--all] [-o material.json]
  python detect_changes.py verify   --events E.jsonl --spec spec/ --proposals P.json [-o report.json]
  python detect_changes.py apply    --events E.jsonl --spec spec/ --proposals P.json (--approve 1,3 | --approve-all) [--by NAME]

수정안 형식(P.json) — 에이전트가 쓴다:
{"proposals": [{
   "op": "add" | "modify" | "remove",
   "spec_file": "typing-practice.md",          # spec/ 기준 경로
   "section": "3.B 분기 우선순위",              # add: 넣을 섹션 제목(없으면 템플릿 순서에 맞게 새로 만든다)
   "old_text": "...",                           # modify/remove: 지금 spec에 있는 문장 그대로(정확히 한 군데와 일치)
   "new_text": "...",                           # add/modify: 새 문장(마크다운 한 항목)
   "frontmatter": {"name": .., "description": .., "kind": .., "targets": [..]},   # 새 파일일 때만
   "evidence": [{"session_id": "..", "seq": 44, "quote": "사용자 발화에서 그대로 복사"}],
   "reason": {"session_id": "..", "seq": 44, "quote": ".."} | null,   # §4 왜에 넣을 때 필수(이유 원문)
   "conflict": null | "기존 결정과 충돌하는 내용 설명",                 # 있으면 자동 승인되지 않는다
   "note": "에이전트 메모(사람이 승인할 때 보는 설명)"
}]}
"""
import argparse, datetime, hashlib, json, os, re, sys, unicodedata
from contextlib import contextmanager
import fcntl

SECTION_ORDER = ['1. 개요', '2. 공개 표면', '3. 동작', '3.A 처리 순서', '3.B 분기 우선순위', '3.C 상태와 전이', '3.D 계산 규칙',
                 '3.E 외부 호출과 실패', '3.F 렌더 조건', '3.Z 시나리오', '4. 왜']
WHY = '4. 왜'
LOG = '_log.jsonl'
MIN_QUOTE = 4


# ---------------------------------------------------------------- 공통
def norm(t):
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFC', t or '')).strip()


def load_events(path):
    with open(path, encoding='utf-8') as f:
        return [json.loads(l) for l in f if l.strip()]


def index_events(events):
    return {(e['session_id'], e['seq']): e for e in events if e['kind'] in ('user_message', 'agent_message')}


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')


def safe_path(root, relative=''):
    """Constrain all spec data to root; reject symlinks, including root ancestors."""
    root = os.path.abspath(root)
    if os.path.isabs(relative) or '\\' in relative or '..' in relative.split('/'):
        raise ValueError(f'Unsafe spec path: {relative}')
    full = os.path.abspath(os.path.join(root, relative))
    if os.path.commonpath([root, full]) != root:
        raise ValueError(f'Unsafe spec path: {relative}')
    current = full
    while True:
        if os.path.islink(current):
            raise ValueError(f'Symlink is not allowed: {current}')
        parent = os.path.dirname(current)
        if parent == current: break
        current = parent
    return full


@contextmanager
def project_lock(spec_dir):
    """Blocking POSIX advisory lock shared by every bundled Spec writer (macOS/Linux)."""
    root = os.path.dirname(os.path.abspath(spec_dir))
    lock = safe_path(root, '.spec.lock')
    os.makedirs(root, exist_ok=True)
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def spec_files(spec_dir):
    out = []
    safe_path(spec_dir)
    for root, dirs, files in os.walk(spec_dir):
        for name in dirs + files:
            safe_path(spec_dir, os.path.relpath(os.path.join(root, name), spec_dir).replace('\\', '/'))
        for f in files:
            if f.endswith('.md') and not f.startswith('_'):
                out.append(os.path.relpath(os.path.join(root, f), spec_dir).replace('\\', '/'))
    return sorted(out)


def read(path):
    with open(path, encoding='utf-8') as f: return f.read()


def frontmatter(text):
    m = re.match(r'---\n([\s\S]*?)\n---\n', text)
    if not m: return {}
    fm, key = {}, None
    for line in m.group(1).splitlines():
        if re.match(r'\s+- ', line) and key: fm.setdefault(key, []).append(line.split('- ', 1)[1].strip()); continue
        k, _, v = line.partition(':')
        key = k.strip(); fm[key] = v.strip() if v.strip() else []
    return fm


def heading_level(line):
    m = re.match(r'(#{1,6}) ', line)
    return len(m.group(1)) if m else 0


def section_key(title):
    """'## 3. 동작' / '### 3.B 분기 우선순위' → '3. 동작' / '3.B 분기 우선순위'"""
    return re.sub(r'^#+\s*', '', title).strip()


def items(text):
    """spec 파일을 항목 단위로 자른다: 목록 항목(+들여쓴 이어짐), 시나리오 블록, 코드 블록, 문단."""
    out, path, buf, in_code = [], [], [], False
    lines = text.split('\n')
    body_start = 0
    if text.startswith('---\n'):
        end = text.find('\n---\n', 4)
        body_start = text[:end + 5].count('\n') if end > 0 else 0

    def flush():
        if buf and ''.join(buf).strip():
            out.append({'section': ' > '.join(t for _, t in path), 'text': '\n'.join(buf).strip()})
        buf.clear()

    for line in lines[body_start:]:
        if line.startswith('```'):
            if in_code: buf.append(line); in_code = False; flush(); continue
            flush(); in_code = True; buf.append(line); continue
        if in_code: buf.append(line); continue
        lv = heading_level(line)
        if lv:
            flush()
            if line.startswith('#### Scenario'): buf.append(line); continue
            path[:] = [p for p in path if p[0] < lv]
            path.append((lv, section_key(line)))
            continue
        if re.match(r'\s*([-*]|\d+\.) ', line) and not line.startswith((' ', '\t')) and not (buf and buf[0].startswith('#### Scenario')):
            flush(); buf.append(line); continue
        if not line.strip():
            if buf and not buf[0].startswith('#### Scenario'): flush()
            continue
        buf.append(line)
    flush()
    return out


def trigrams(t):
    t = re.sub(r'\s+', ' ', norm(t).lower())
    return {t[i:i + 3] for i in range(max(0, len(t) - 2))}


# ---------------------------------------------------------------- material
def processed_positions(spec_dir):
    """Exact marked positions plus legacy cutoffs (only safe for linear non-pi logs).

    Old pi cutoffs cannot distinguish abandoned branches, so re-review them rather
    than silently hide requests. Legacy Claude/Codex linear logs keep their semantics.
    """
    positions, legacy, p = set(), {}, safe_path(spec_dir, LOG)
    if os.path.exists(p):
        with open(p, encoding='utf-8') as log:
            for line in log:
                record = json.loads(line)
                if record.get('event') != 'processed':
                    continue
                sid = record['session_id']
                positions.update((sid, seq) for seq in record.get('seqs', []))
                if 'upto_seq' in record:
                    legacy[sid] = max(legacy.get(sid, -1), record['upto_seq'])
    return positions, legacy


def build_material(events, spec_dir, session=None, turns=None, include_all=False, k=5):
    sessions = {e['session_id']: e for e in events if e['kind'] == 'session'}
    processed, legacy = (set(), {}) if include_all else processed_positions(spec_dir)
    spec = []
    for f in spec_files(spec_dir):
        txt = read(os.path.join(spec_dir, f)); fm = frontmatter(txt)
        for it in items(txt):
            spec.append({'spec_file': f, 'section': it['section'], 'text': it['text'], 'targets': fm.get('targets') or []})
    grams = [trigrams(s['text']) for s in spec]
    by_turn = {}
    for e in events:
        if e['kind'] == 'session' or (session and not e['session_id'].startswith(session)): continue
        if turns and not (turns[0] <= e['turn'] <= turns[1]): continue
        by_turn.setdefault((e['session_id'], e['turn']), []).append(e)
    out = []
    for (sid, turn), evs in by_turn.items():
        cutoff = legacy.get(sid, -1) if sessions.get(sid, {}).get('agent') != 'pi' else -1
        users = [e for e in evs if e['kind'] == 'user_message'
                 and (sid, e['seq']) not in processed and e['seq'] > cutoff]
        if not users: continue
        changed = sorted({e['file'] for e in evs if e['kind'] == 'file_change' and e['status'] != 'error'})
        cmds = [e for e in evs if e['kind'] == 'command_run']
        final = next((e['text'] for e in reversed(evs) if e['kind'] == 'agent_message' and e.get('final')), '')
        msgs = []
        for u in users:
            g = trigrams(u['text'])
            scored = []
            for s, sg in zip(spec, grams):
                lex = len(g & sg) / max(1, min(len(g), len(sg)))
                file_hit = bool(set(s['targets']) & set(changed))
                score = lex + (0.3 if file_hit else 0)
                if score > 0.08: scored.append((round(score, 3), s))
            scored.sort(key=lambda x: -x[0])
            msgs.append({'session_id': sid, 'seq': u['seq'], 'ts': u['ts'], 'text': u['text'],
                         'related_spec': [{'score': sc, **{x: s[x] for x in ('spec_file', 'section', 'text')}} for sc, s in scored[:k]]})
        out.append({'session_id': sid, 'turn': turn, 'cwd': sessions.get(sid, {}).get('cwd'),
                    'user_messages': msgs,
                    'context': {'files_changed': changed,
                                'commands': {'total': len(cmds), 'failed': sum(1 for c in cmds if not c['ok'])},
                                'agent_final_answer': final[:1500] + (' …(생략)' if len(final) > 1500 else ''),
                                'note': '에이전트 답·파일·명령은 맥락일 뿐 spec 근거가 아니다. 근거는 user_messages에서만 인용한다.'}})
    out.sort(key=lambda t: (t['user_messages'][0]['ts'] or ''))
    return {'generated_at': now(), 'spec_dir': spec_dir, 'spec_files': spec_files(spec_dir), 'turns': out,
            'provenance_notes': [note for session_event in sessions.values() for note in session_event.get('evidence_notes', [])],
            'instructions': ('각 사용자 발화가 spec에 대한 추가/수정/폐기 요구인지 판단하라. 요구가 아니면(잡담, 실행 요청, 보고서 작성 등) 수정안을 만들지 않는다. '
                             '수정안 형식은 detect_changes.py 머리말을 따른다. evidence.quote는 발화 원문에서 그대로 복사한다. '
                             '§4 왜에는 관례를 거스르는 결정 중 이유 원문(reason)이 대화에 있는 것만 넣는다. 이유 원문이 없으면 §4에 넣지 않는다.')}


# ---------------------------------------------------------------- verify
def check(p, i, ev_index, spec_dir, creating=frozenset()):
    """creating: 같은 묶음에서 앞 수정안이 새로 만드는 파일들(뒤 수정안은 그 파일이 있다고 본다)."""
    errs, warns = [], []
    op = p.get('op')
    if op not in ('add', 'modify', 'remove'): errs.append(f'op 값이 잘못됨: {op}')
    sf = p.get('spec_file') or ''
    try:
        full = safe_path(spec_dir, sf)
        if not sf.endswith('.md') or os.path.basename(sf).startswith('_'):
            raise ValueError(f'spec_file 경로가 잘못됨: {sf}')
    except ValueError as exc:
        return {'index': i, 'op': op, 'spec_file': sf, 'ok': False, 'errors': [str(exc)], 'warnings': []}
    exists = os.path.exists(full) or sf in creating
    # 인용 대조
    evid = p.get('evidence') or []
    if not evid: errs.append('근거(evidence)가 없음')
    user_ok = False
    for j, e in enumerate(evid):
        src = ev_index.get((e.get('session_id'), e.get('seq')))
        q = norm(e.get('quote'))
        if src is None: errs.append(f'evidence[{j}]: ({e.get("session_id")}, {e.get("seq")}) 위치에 발화가 없음'); continue
        if len(q) < MIN_QUOTE: errs.append(f'evidence[{j}]: 인용이 너무 짧음({len(q)}자)'); continue
        if q not in norm(src['text']): errs.append(f'evidence[{j}]: 인용이 원문에 없음 — "{e.get("quote", "")[:60]}"'); continue
        if src['kind'] == 'user_message': user_ok = True
    if evid and not user_ok: errs.append('사용자 발화 근거가 하나도 없음(에이전트 말만으로는 spec을 바꾸지 않는다)')
    # §4 왜
    sec = p.get('section') or ''
    if sec and sec not in SECTION_ORDER:
        errs.append('section은 단일 템플릿 제목이어야 함(예: 3. 동작); 계층 경로는 허용하지 않음')
    if op in ('add', 'modify') and section_key(sec).startswith('4.'):
        r = p.get('reason')
        src = ev_index.get((r.get('session_id'), r.get('seq'))) if r else None
        if not r: errs.append('§4 왜에 넣으려면 reason(이유 원문 인용)이 필요함')
        elif src is None or len(norm(r.get('quote'))) < MIN_QUOTE or norm(r.get('quote')) not in norm(src['text']):
            errs.append('reason 인용이 원문에 없음')
    # 대상 문장
    if op in ('modify', 'remove'):
        if not os.path.exists(full): errs.append(f'{sf} 파일이 없음')
        else:
            n = read(full).count(p.get('old_text') or '\0')
            if not p.get('old_text'): errs.append('old_text가 없음')
            elif n != 1: errs.append(f'old_text가 {sf}에서 {n}번 나옴(정확히 1번이어야 함)')
    if op in ('add', 'modify') and not (p.get('new_text') or '').strip(): errs.append('new_text가 없음')
    if op == 'add':
        if not sec: errs.append('add에는 section이 필요함')
        if not exists and not (p.get('frontmatter') or {}).get('name'): errs.append('새 spec 파일에는 frontmatter.name이 필요함')
        if os.path.exists(full) and norm(p.get('new_text')) and norm(p.get('new_text')) in norm(read(full)): errs.append('같은 문장이 이미 spec에 있음')
    if p.get('conflict'): warns.append(f'충돌 표시: {p["conflict"]} — 사람이 결정해야 함(자동 승인 제외)')
    return {'index': i, 'op': op, 'spec_file': sf, 'ok': not errs, 'errors': errs, 'warnings': warns}


def verify(events, spec_dir, proposals):
    idx = index_events(events)
    res, creating = [], set()
    for i, p in enumerate(proposals):
        r = check(p, i, idx, spec_dir, frozenset(creating)); res.append(r)
        if r['ok'] and p.get('op') == 'add' and (p.get('frontmatter') or {}).get('name'): creating.add(p.get('spec_file'))
    return {'checked_at': now(), 'total': len(res), 'passed': sum(r['ok'] for r in res), 'results': res}


# ---------------------------------------------------------------- apply
SEC2_PLACEHOLDER = '<!-- §2: 코드에서 추출 예정 (symbols.py). 대화로 채우지 않는다 -->'


def new_file(fm, title):
    """템플릿 frontmatter + 제목 + §2 자리 표시. §2는 비우지 않는다는 템플릿 규칙 때문에 처음부터 자리를 둔다."""
    lines = ['---', f'name: {fm["name"]}', f'description: {fm.get("description", "")}', f'kind: {fm.get("kind", "")}']
    for key in ('targets', 'tests'):
        if fm.get(key): lines += [f'{key}:'] + [f'  - {t}' for t in fm[key]]
    lines += ['---', '', f'# {title}', '', '## 2. 공개 표면', '', SEC2_PLACEHOLDER, '']
    return '\n'.join(lines)


def sec_rank(title):
    for i, s in enumerate(SECTION_ORDER):
        if title.startswith(s.split()[0] + ' ') or title == s: return i
    return len(SECTION_ORDER)


def _heads(lines):
    return [(i, heading_level(l), section_key(l)) for i, l in enumerate(lines) if heading_level(l) in (2, 3)]


def _same(title, want):
    return title == want or title.split()[0] == want.split()[0]


def _add_heading(lines, want):
    """템플릿 순서(SECTION_ORDER)에 맞는 자리에 빈 섹션 제목을 끼워 넣는다. 3.x는 '## 3. 동작' 아래 ###."""
    sub = bool(re.match(r'3\.[A-Z]', want))
    if sub and not any(lv == 2 and _same(t, '3. 동작') for _, lv, t in _heads(lines)):
        _add_heading(lines, '3. 동작')
    rank, lv = sec_rank(want), (3 if sub else 2)
    heads = _heads(lines)
    if sub:   # '## 3. 동작' 블록 안에서 순서 맞추기
        top = next(i for i, l2, t in heads if l2 == 2 and _same(t, '3. 동작'))
        stop = next((i for i, l2, _ in heads if i > top and l2 == 2), len(lines))
        pos = next((i for i, _, t in heads if top < i < stop and sec_rank(t) > rank), stop)
    else:
        pos = next((i for i, l2, t in heads if l2 == 2 and sec_rank(t) > rank), len(lines))
    while pos > 0 and not lines[pos - 1].strip(): pos -= 1
    lines[pos:pos] = ['', '#' * lv + ' ' + want]


def insert_into_section(text, section, new_text):
    """section 제목 아래 본문 끝에 new_text를 붙인다. 섹션이 없으면 템플릿 순서에 맞는 자리에 만든다."""
    lines = text.rstrip('\n').split('\n')
    want = section_key(section)
    if not any(_same(t, want) for _, _, t in _heads(lines)): _add_heading(lines, want)
    heads = _heads(lines)
    i = next(h[0] for h in heads if _same(h[2], want))
    end = next((h[0] for h in heads if h[0] > i), len(lines))   # 다음 제목(하위 포함) 앞 = 이 섹션 본문 끝
    while end > i + 1 and not lines[end - 1].strip(): end -= 1
    block = new_text.strip('\n').split('\n')
    listy = re.match(r'\s*([-*]|\d+\.) ', block[0]) and re.match(r'\s*([-*]|\d+\.) ', lines[end - 1])
    lines[end:end] = ([] if listy else ['']) + block + ([''] if end < len(lines) else [])
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).rstrip('\n') + '\n'


def apply(events, spec_dir, proposals, approve, by):
    with project_lock(spec_dir):
        return _apply_locked(events, spec_dir, proposals, approve, by)


def _apply_locked(events, spec_dir, proposals, approve, by):
    safe_path(spec_dir)
    os.makedirs(spec_dir, exist_ok=True)
    rep = verify(events, spec_dir, proposals)
    log = open(safe_path(spec_dir, LOG), 'a', encoding='utf-8', newline='\n')
    done = []
    for p, r in zip(proposals, rep['results']):
        # Earlier approved proposals can invalidate later old_text or duplicate checks.
        r = check(p, r['index'], index_events(events), spec_dir)
        i = r['index']
        if not r['ok']: decision = 'rejected_by_check'
        elif approve == 'all' and p.get('conflict'): decision = 'held_conflict'
        elif approve == 'all' or i in approve: decision = 'approved'
        else: decision = 'not_approved'
        rec = {'event': 'proposal', 'at': now(), 'decision': decision, 'by': by, 'proposal': p, 'check': r}
        if decision == 'approved':
            full = safe_path(spec_dir, p['spec_file'])
            before = read(full) if os.path.exists(full) else new_file(p.get('frontmatter') or {}, (p.get('frontmatter') or {}).get('name', p['spec_file'][:-3]))
            if p['op'] == 'add': after = insert_into_section(before, p['section'], p['new_text'])
            elif p['op'] == 'modify': after = before.replace(p['old_text'], p['new_text'].strip('\n'), 1)
            else:
                after = before.replace(p['old_text'], '', 1)
                after = re.sub(r'\n{3,}', '\n\n', after)
            os.makedirs(os.path.dirname(full) or '.', exist_ok=True)
            with open(full, 'w', encoding='utf-8', newline='\n') as f: f.write(after)
            rec['sha_before'] = hashlib.sha1(before.encode()).hexdigest()[:10]
            rec['sha_after'] = hashlib.sha1(after.encode()).hexdigest()[:10]
        log.write(json.dumps(rec, ensure_ascii=False) + '\n')
        done.append((i, decision, r['errors'] + r['warnings']))
    log.close()
    return done


def mark_processed(spec_dir, material):
    with project_lock(spec_dir):
        _mark_processed_locked(spec_dir, material)


def _mark_processed_locked(spec_dir, material):
    positions = {}
    for turn in material['turns']:
        for message in turn['user_messages']:
            positions.setdefault(message['session_id'], set()).add(message['seq'])
    safe_path(spec_dir)
    os.makedirs(spec_dir, exist_ok=True)
    with open(safe_path(spec_dir, LOG), 'a', encoding='utf-8', newline='\n') as log:
        for sid, seqs in sorted(positions.items()):
            log.write(json.dumps({'event': 'processed', 'at': now(), 'session_id': sid, 'seqs': sorted(seqs)}, ensure_ascii=False) + '\n')


# ---------------------------------------------------------------- CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    for name in ('material', 'verify', 'apply', 'mark'):
        s = sub.add_parser(name)
        s.add_argument('--events', required=True); s.add_argument('--spec', required=True)
        if name == 'material':
            s.add_argument('--session'); s.add_argument('--turns'); s.add_argument('--all', action='store_true'); s.add_argument('-o', '--out')
        if name in ('verify', 'apply'): s.add_argument('--proposals', required=True)
        if name == 'verify': s.add_argument('-o', '--out')
        if name == 'apply':
            g = s.add_mutually_exclusive_group(required=True)
            g.add_argument('--approve', help='승인할 수정안 번호(0부터), 쉼표로 구분'); g.add_argument('--approve-all', action='store_true', help='데모 모드: 검증 통과·충돌 없는 것 전부 승인')
            s.add_argument('--by', default='human')
        if name == 'mark': s.add_argument('--material', required=True, help='처리 끝난 material.json (정확한 발화 위치 기록)')
    a = ap.parse_args(argv)
    os.makedirs(a.spec, exist_ok=True)
    events = load_events(a.events)
    dump = lambda obj, path: (open(path, 'w', encoding='utf-8', newline='\n').write(json.dumps(obj, ensure_ascii=False, indent=1)) if path
                              else print(json.dumps(obj, ensure_ascii=False, indent=1)))
    if a.cmd == 'material':
        turns = tuple(int(x) for x in a.turns.split('-')) if a.turns else None
        if turns and len(turns) == 1: turns = (turns[0], turns[0])
        m = build_material(events, a.spec, a.session, turns, a.all)
        dump(m, a.out)
        print(f"turn {len(m['turns'])}개, 사용자 발화 {sum(len(t['user_messages']) for t in m['turns'])}개", file=sys.stderr)
    elif a.cmd == 'verify':
        props = json.load(open(a.proposals, encoding='utf-8'))['proposals']
        rep = verify(events, a.spec, props); dump(rep, a.out)
        print(f"통과 {rep['passed']}/{rep['total']}", file=sys.stderr)
    elif a.cmd == 'apply':
        props = json.load(open(a.proposals, encoding='utf-8'))['proposals']
        approve = 'all' if a.approve_all else {int(x) for x in a.approve.split(',') if x.strip()}
        for i, d, msgs in apply(events, a.spec, props, approve, 'demo-auto' if a.approve_all else a.by):
            print(f'[{i}] {d}' + (''.join(f'\n     - {m}' for m in msgs) if msgs else ''))
    elif a.cmd == 'mark':
        mark_processed(a.spec, json.load(open(a.material, encoding='utf-8')))
        print('처리 위치를 기록했습니다', file=sys.stderr)


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'): sys.stdout.reconfigure(encoding='utf-8'); sys.stderr.reconfigure(encoding='utf-8')
    main()
