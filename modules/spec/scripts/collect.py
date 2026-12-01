"""① 수집·정리 — 세션 로그(에이전트별 형식) → 공통 이벤트 4종(JSONL).

어댑터는 Codex, Claude Code, pi를 지원한다. ②③④는 이 파일의 출력 형식만 본다.
LLM을 부르지 않는다. 모든 변환은 기계적이다.

출력 레코드 (한 줄에 하나):
  {"kind": "session", "session_id", "agent", "cwd", "started_at", "source"}
  {"kind": "user_message",  "session_id", "turn", "seq", "ts", "text", ["via": "question_reply"]}
  {"kind": "agent_message", "session_id", "turn", "seq", "ts", "text", "final"}
  {"kind": "file_change",   "session_id", "turn", "seq", "ts", "file", "op", "status", "ranges"}
  {"kind": "command_run",   "session_id", "turn", "seq", "ts", "cmd", "exit_code", "ok", "out_tail"}

- 근거 위치는 항상 (session_id, seq). seq = Claude Code는 파일 안 줄 번호(0부터), Codex는 ordinal.
- turn = 같은 세션 안에서 실제 사용자 요청 하나와 그 처리 전체를 묶는 번호(1부터).
- file_change.ranges = 바뀐 뒤 파일 기준 [시작줄, 끝줄] 목록. diff 원문은 저장하지 않는다.
- file_change.status = applied | error | user_modified
- agent_message.final = 그 turn의 마지막 에이전트 답이면 true (완료 보고 후보. 보고만으로 구현 판정하지 않음).
- user_message.via = "question_reply": 에이전트가 질문 도구로 묻고 사용자가 고른 답('질문 → 답' 줄). 사용자 결정이므로 발화로 취급한다.

usage:
  python collect.py LOG [LOG ...] [-o events.jsonl] [--summary] [--keep-duplicates]
  LOG는 파일 또는 디렉터리(안의 *.jsonl, 하위 폴더 제외).
  여러 세션을 함께 넣으면 resume 세션이 복사해 온 이벤트는 처음 나온 곳만 남긴다.
"""
import argparse, json, os, re, sys

SYSR = re.compile(r'<system-reminder>[\s\S]*?</system-reminder>')
# 사용자가 친 말이 아니라 하네스가 끼워 넣는 블록. 블록만 지우고, 남는 글자가 없으면 발화가 아니다.
AUTO_BLOCK = re.compile(r'<(task-notification|artifact-view-context|bash-notification|user-prompt-submit-hook)\b[^>]*>[\s\S]*?</\1>')
AUTO_PREFIX = ('<local-command', '<command-name>', '<command-message>', '[Request interrupted',
               'This session is being continued from a previous conversation')   # 컨텍스트 압축 요약
SECRET = [(re.compile(r'sk-[A-Za-z0-9_\-]{20,}'), '[MASKED_API_KEY]'),
          (re.compile(r'gh[pousr]_[A-Za-z0-9]{30,}'), '[MASKED_GH_TOKEN]'),
          (re.compile(r'hf_[A-Za-z0-9]{30,}'), '[MASKED_HF_TOKEN]'),
          (re.compile(r'(?i)\b(api[_-]?key|secret|token|password|passwd)\b(\s*[:=]\s*)\S+'), r'\1\2[MASKED]'),
          (re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----'), '[MASKED_PRIVATE_KEY]')]
HUNK = re.compile(r'^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@', re.M)


def mask(t):
    for rx, rep in SECRET: t = rx.sub(rep, t)
    return t


def relpath(path, cwd):
    """cwd 안의 파일이면 cwd 기준 상대 경로(슬래시)로, 아니면 원래 경로(슬래시)로."""
    if not path: return path
    p = path.replace('\\', '/')
    c = (cwd or '').replace('\\', '/').rstrip('/')
    if c and p.lower().startswith(c.lower() + '/'): return p[len(c) + 1:]
    return p


OUT_TAIL = 600


def tail(text, n=OUT_TAIL):
    """명령 출력의 끝부분. 테스트 결과 요약(예: '3 passed', '# fail 0')은 보통 끝에 나온다.
    파이프로 출력을 거른 명령은 종료 코드가 필터의 것이라, ③ 상태 판정이 이 텍스트로 통과 여부를 다시 본다."""
    text = (text or '').strip()
    return text[-n:]


def result_text(content):
    if isinstance(content, str): return content
    return '\n'.join(x.get('text', '') for x in content or [] if isinstance(x, dict))


def nlines(text):
    return text.count('\n') + (0 if text.endswith('\n') or not text else 1)


def detect(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            try: o = json.loads(line)
            except json.JSONDecodeError: continue
            if o.get('type') == 'session_meta' and 'payload' in o: return 'codex'
            if o.get('type') == 'session' and 'id' in o and 'cwd' in o: return 'pi'
            if 'sessionId' in o or o.get('type') in ('user', 'assistant', 'file-history-snapshot', 'summary'): return 'claude_code'
    return None


# ---------------------------------------------------------------- Claude Code
def cc_prompt(o):
    """실제 사용자 요청이면 정리한 텍스트, 아니면 None (rag_db episodes.is_real_prompt와 같은 경계)."""
    if o.get('type') != 'user' or o.get('isMeta') or o.get('isSidechain'): return None
    c = (o.get('message') or {}).get('content')
    if isinstance(c, str): t = c
    elif isinstance(c, list):
        if any(isinstance(b, dict) and b.get('type') == 'tool_result' for b in c): return None
        t = '\n'.join(b.get('text', '') for b in c if isinstance(b, dict) and b.get('type') == 'text')
    else: return None
    t = AUTO_BLOCK.sub('', SYSR.sub('', t)).strip()
    if not t or t.startswith(AUTO_PREFIX): return None
    return t


def cc_exit(is_error, tur):
    if not is_error: return 0
    m = re.search(r'Exit code (\d+)', tur if isinstance(tur, str) else json.dumps(tur or ''))
    return int(m.group(1)) if m else 1


def adapt_claude_code(path):
    rows = []
    with open(path, encoding='utf-8', errors='replace') as f:
        lines = [json.loads(l) if l.strip() else {} for l in f]
    sid = next((o['sessionId'] for o in lines if o.get('sessionId')), os.path.basename(path)[:-6])
    cwds = [o['cwd'] for o in lines if o.get('cwd') and not o.get('isSidechain')]
    cwd = max(set(cwds), key=cwds.count) if cwds else None
    started = next((o['timestamp'] for o in lines if o.get('timestamp')), None)
    rows.append({'kind': 'session', 'session_id': sid, 'agent': 'claude_code', 'cwd': cwd, 'started_at': started, 'source': path})
    turn, pending = 0, {}
    for seq, o in enumerate(lines):
        if o.get('isSidechain') or o.get('type') not in ('user', 'assistant'): continue
        ts = o.get('timestamp'); base = {'session_id': sid, 'seq': seq, 'ts': ts}
        prompt = cc_prompt(o)
        if prompt is not None:
            turn += 1
            rows.append({'kind': 'user_message', **base, 'turn': turn, 'text': mask(prompt)})
            continue
        if turn == 0: continue                       # 첫 요청 전의 잡음
        c = (o.get('message') or {}).get('content')
        if o['type'] == 'assistant':
            for b in c if isinstance(c, list) else []:
                if b.get('type') == 'text' and b.get('text', '').strip():
                    rows.append({'kind': 'agent_message', **base, 'turn': turn, 'text': mask(b['text'].strip()), 'final': False})
                elif b.get('type') == 'tool_use':
                    pending[b['id']] = (b.get('name'), b.get('input') or {}, seq, ts)
            continue
        for b in c if isinstance(c, list) else []:
            if not isinstance(b, dict) or b.get('type') != 'tool_result': continue
            name, inp, useq, uts = pending.pop(b.get('tool_use_id'), (None, {}, seq, ts))
            is_err = bool(b.get('is_error')); tur = o.get('toolUseResult')
            u = tur if isinstance(tur, dict) else {}
            ub = {'session_id': sid, 'seq': useq, 'ts': uts, 'turn': turn}
            if name in ('Edit', 'MultiEdit', 'Write', 'NotebookEdit'):
                fp = u.get('filePath') or inp.get('file_path') or inp.get('notebook_path')
                if name == 'Write' and u.get('type') == 'create': op, ranges = 'create', [[1, max(1, nlines(u.get('content') or inp.get('content') or ''))]]
                else:
                    op = 'update'
                    ranges = [[h['newStart'], h['newStart'] + max(h['newLines'], 1) - 1] for h in u.get('structuredPatch') or []]
                status = 'error' if is_err else ('user_modified' if u.get('userModified') else 'applied')
                rows.append({'kind': 'file_change', **ub, 'file': relpath(fp, cwd), 'op': op, 'status': status, 'ranges': ranges})
            elif name in ('Bash', 'PowerShell'):
                code = cc_exit(is_err, tur)
                out = (u.get('stdout', '') + '\n' + u.get('stderr', '')) if u else result_text(b.get('content'))
                rows.append({'kind': 'command_run', **ub, 'cmd': mask(inp.get('command', '')), 'exit_code': code, 'ok': code == 0,
                             'out_tail': mask(tail(out))})
            elif name == 'AskUserQuestion' and not is_err:
                # 에이전트 질문에 대한 사용자의 선택. tool_result로 오지만 사용자가 내린 결정이므로 발화로 꺼낸다.
                text = cc_answers(u, b.get('content'))
                if text: rows.append({'kind': 'user_message', 'session_id': sid, 'seq': seq, 'ts': ts, 'turn': turn,
                                      'text': mask(text), 'via': 'question_reply'})
    return rows


def cc_answers(tur, content):
    """'질문 → 답' 줄 목록. toolUseResult.answers가 있으면 그것을, 없으면 결과 문장에서 "질문"="답" 쌍을 뽑는다."""
    ans = tur.get('answers') if isinstance(tur.get('answers'), dict) else None
    if not ans:
        s = content if isinstance(content, str) else '\n'.join(x.get('text', '') for x in content or [] if isinstance(x, dict))
        ans = dict(re.findall(r'"([^"]+)"="([^"]*)"', s))
    return '\n'.join(f'{q} → {a}' for q, a in ans.items())


# ---------------------------------------------------------------- Codex
CODEX_REQ = re.compile(r'## My request(?: for Codex)?:\s*\n', re.I)


def codex_user_text(content):
    t = '\n'.join(b.get('text', '') for b in content or [] if isinstance(b, dict) and b.get('type') in ('text', 'Text'))
    t = AUTO_BLOCK.sub('', SYSR.sub('', t)).strip()
    m = CODEX_REQ.search(t)
    if m: t = t[m.end():].strip()               # 첨부 파일 안내 같은 자동 삽입 머리말 제거
    rep = re.fullmatch(r'<send_user_message_question_reply>\s*([\s\S]*?)\s*</send_user_message_question_reply>', t)
    if rep:                                      # 에이전트 질문에 대한 사용자 답: 답 문장만 남김
        try: t = '\n'.join(str(x.get('answer', '')) for x in json.loads(rep.group(1))).strip()
        except (json.JSONDecodeError, AttributeError): pass
    return t


def codex_cmd(it):
    pc = it.get('parsed_cmd') or []
    if pc and all(p.get('cmd') for p in pc): return ' && '.join(p['cmd'] for p in pc)
    c = it.get('command')
    if isinstance(c, list): return c[-1] if len(c) >= 3 and c[-2] in ('-Command', '-c', '-lc') else ' '.join(c)
    return c or ''


def adapt_codex(path):
    rows, sid, cwd, started, turns = [], None, None, None, {}
    with open(path, encoding='utf-8', errors='replace') as f:
        recs = [json.loads(l) for l in f if l.strip()]
    for o in recs:
        if o.get('type') == 'session_meta':
            p = o['payload']; sid = p.get('session_id') or p.get('id'); cwd = p.get('cwd'); started = p.get('timestamp') or o.get('timestamp')
            break
    sid = sid or os.path.basename(path)[:-6]
    rows.append({'kind': 'session', 'session_id': sid, 'agent': 'codex', 'cwd': cwd, 'started_at': started, 'source': path})
    for i, o in enumerate(recs):
        p = o.get('payload') or {}
        if o.get('type') != 'event_msg' or p.get('type') != 'item_completed': continue
        it = p.get('item') or {}; typ = it.get('type')
        if typ not in ('UserMessage', 'AgentMessage', 'FileChange', 'CommandExecution'): continue
        tid = p.get('turn_id') or '_'
        turn = turns.setdefault(tid, len(turns) + 1)
        base = {'session_id': sid, 'turn': turn, 'seq': o.get('ordinal', i), 'ts': o.get('timestamp')}
        if typ == 'UserMessage':
            raw = json.dumps(it.get('content'), ensure_ascii=False)
            t = codex_user_text(it.get('content'))
            if t: rows.append({'kind': 'user_message', **base, 'text': mask(t),
                               **({'via': 'question_reply'} if 'send_user_message_question_reply' in raw else {})})
        elif typ == 'AgentMessage':
            t = '\n'.join(b.get('text', '') for b in it.get('content') or [] if isinstance(b, dict)).strip()
            if t: rows.append({'kind': 'agent_message', **base, 'text': mask(t), 'final': it.get('phase') == 'final_answer', 'phase': it.get('phase')})
        elif typ == 'FileChange':
            status = 'applied' if it.get('status') in ('completed', 'applied', None) else 'error'
            for fp, ch in (it.get('changes') or {}).items():
                op = {'add': 'create', 'delete': 'delete'}.get(ch.get('type'), 'update')
                if op == 'create': ranges = [[1, max(1, nlines(ch.get('content') or ''))]]
                elif op == 'delete': ranges = []
                else: ranges = [[int(s), int(s) + max(int(n if n is not None else 1), 1) - 1] for s, n in HUNK.findall(ch.get('unified_diff') or '')]
                rows.append({'kind': 'file_change', **base, 'file': relpath(ch.get('move_path') or fp, cwd), 'op': op, 'status': status, 'ranges': ranges})
        else:
            code = it.get('exit_code')
            ok = code == 0 if code is not None else it.get('status') == 'completed'
            rows.append({'kind': 'command_run', **base, 'cmd': mask(codex_cmd(it)), 'exit_code': code, 'ok': ok,
                         'out_tail': mask(tail(it.get('aggregated_output') or ''))})
    return rows


# ---------------------------------------------------------------- common
ADAPTERS = {'claude_code': adapt_claude_code, 'codex': adapt_codex}


def adapt_pi(path):
    from pi_collect import collect_pi
    return collect_pi(path)


ADAPTERS['pi'] = adapt_pi


def mark_final(rows):
    """Claude Code에는 phase가 없으므로 turn별 마지막 agent_message를 final로 표시한다. Codex는 phase를 그대로 쓴다."""
    agent = next((r['agent'] for r in rows if r['kind'] == 'session'), None)
    if agent not in ('claude_code', 'pi'): return rows
    last = {}
    for i, r in enumerate(rows):
        if r['kind'] == 'agent_message': last[(r['session_id'], r['turn'])] = i
    for i in last.values(): rows[i]['final'] = True
    return rows


def collect(path):
    fmt = detect(path)
    if fmt is None: raise ValueError(f'알 수 없는 로그 형식: {path}')
    return mark_final(ADAPTERS[fmt](path))


def event_key(r):
    body = r.get('text') or r.get('cmd') or (r.get('file'), r.get('op'), json.dumps(r.get('ranges')))
    return (r['kind'], r.get('ts'), body)


def dedupe(sessions):
    """이어서 시작한(resume) 세션은 앞 세션의 대화를 그대로 복사해 들고 있다.
    시작 시각 순으로 훑으면서 이미 나온 이벤트(종류·시각·내용이 같음)는 버리고, 처음 나온 곳의 근거 위치를 남긴다."""
    seen, dropped = set(), 0
    for rs in sessions:
        keep = [rs[0]]
        for r in rs[1:]:
            k = event_key(r)
            if k in seen: dropped += 1; continue
            seen.add(k); keep.append(r)
        rs[:] = keep
    return dropped


def expand(paths):
    out = []
    for p in paths:
        if os.path.isdir(p): out += sorted(os.path.join(p, f) for f in os.listdir(p) if f.endswith('.jsonl'))
        else: out.append(p)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('logs', nargs='+')
    ap.add_argument('-o', '--out', help='출력 JSONL (기본: 표준 출력)')
    ap.add_argument('--summary', action='store_true', help='세션별 이벤트 수를 표준 오류에 출력')
    ap.add_argument('--keep-duplicates', action='store_true', help='resume 세션의 복사된 이벤트를 지우지 않음')
    a = ap.parse_args(argv)
    sessions = []
    for p in expand(a.logs):
        try: sessions.append(collect(p))
        except ValueError as e: print(f'건너뜀: {e}', file=sys.stderr)
    sessions.sort(key=lambda rs: rs[0].get('started_at') or '')   # 세션 시작 시각 순
    dropped = 0 if a.keep_duplicates else dedupe(sessions)
    out = open(a.out, 'w', encoding='utf-8', newline='\n') if a.out else sys.stdout
    for rs in sessions:
        for r in rs: out.write(json.dumps(r, ensure_ascii=False) + '\n')
    if a.out: out.close()
    if a.summary:
        for rs in sessions:
            s = rs[0]; c = {}
            for r in rs[1:]: c[r['kind']] = c.get(r['kind'], 0) + 1
            turns = max((r.get('turn', 0) for r in rs[1:]), default=0)
            print(f"{s['agent']:<11} {s['session_id'][:8]} {str(s['started_at'])[:16]} turns={turns} "
                  + ' '.join(f'{k}={c.get(k, 0)}' for k in ('user_message', 'agent_message', 'file_change', 'command_run')), file=sys.stderr)
        print(f'중복으로 버린 이벤트: {dropped}', file=sys.stderr)


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'): sys.stdout.reconfigure(encoding='utf-8'); sys.stderr.reconfigure(encoding='utf-8')
    main()
