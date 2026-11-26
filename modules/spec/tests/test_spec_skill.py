"""spec skill ①② 회귀 테스트.  실행: python -m pytest tests -q   (spec_skill 폴더에서)"""
import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
import collect as C
import detect_changes as D

SID = 's1'
EVENTS = [
    {'kind': 'session', 'session_id': SID, 'agent': 'claude_code', 'cwd': '/p', 'started_at': 't0', 'source': 'x'},
    {'kind': 'user_message', 'session_id': SID, 'turn': 1, 'seq': 2, 'ts': 't1', 'text': '버튼을 누르면 0.3초 동안 반짝이게 해줘. 너무 길면 거슬려서.'},
    {'kind': 'agent_message', 'session_id': SID, 'turn': 1, 'seq': 5, 'ts': 't2', 'text': '반짝임을 0.5초로 구현했습니다.', 'final': True},
    {'kind': 'file_change', 'session_id': SID, 'turn': 1, 'seq': 4, 'ts': 't2', 'file': 'Button.tsx', 'op': 'update', 'status': 'applied', 'ranges': [[3, 9]]},
]


def prop(**kw):
    p = {'op': 'add', 'spec_file': 'button.md', 'section': '3.F 렌더 조건', 'new_text': '1. 클릭하면 `0.3`초 동안 반짝인다',
         'frontmatter': {'name': 'Button', 'kind': 'component', 'targets': ['Button.tsx']},
         'evidence': [{'session_id': SID, 'seq': 2, 'quote': '0.3초 동안 반짝이게'}], 'reason': None}
    p.update(kw); return p


def check(p, spec_dir):
    return D.verify(EVENTS, str(spec_dir), [p])['results'][0]


# ---- 편향 방지 장치 1: 인용 대조
def test_quote_must_exist_verbatim(tmp_path):
    assert check(prop(), tmp_path)['ok']
    bad = prop(evidence=[{'session_id': SID, 'seq': 2, 'quote': '0.5초 동안 반짝이게'}])   # 지어낸 인용
    r = check(bad, tmp_path)
    assert not r['ok'] and any('원문에 없음' in e for e in r['errors'])


def test_whitespace_differences_are_tolerated(tmp_path):
    assert check(prop(evidence=[{'session_id': SID, 'seq': 2, 'quote': '0.3초  동안\n반짝이게'}]), tmp_path)['ok']


def test_agent_message_alone_is_not_evidence(tmp_path):
    r = check(prop(evidence=[{'session_id': SID, 'seq': 5, 'quote': '0.5초로 구현했습니다'}]), tmp_path)
    assert not r['ok'] and any('사용자 발화 근거' in e for e in r['errors'])


def test_wrong_location_rejected(tmp_path):
    r = check(prop(evidence=[{'session_id': SID, 'seq': 99, 'quote': '0.3초 동안 반짝이게'}]), tmp_path)
    assert not r['ok']


# ---- §4 왜: 이유 원문 필수
def test_why_needs_reason(tmp_path):
    r = check(prop(section='4. 왜', new_text='- **0.3초** — 길면 거슬림'), tmp_path)
    assert not r['ok'] and any('reason' in e for e in r['errors'])
    ok = prop(section='4. 왜', new_text='- **0.3초** — 길면 거슬림', reason={'session_id': SID, 'seq': 2, 'quote': '너무 길면 거슬려서'})
    assert check(ok, tmp_path)['ok']


# ---- 대상 문장: 정확히 한 번
def test_modify_requires_unique_old_text(tmp_path):
    D.apply(EVENTS, str(tmp_path), [prop()], 'all', 't')
    good = prop(op='modify', old_text='1. 클릭하면 `0.3`초 동안 반짝인다', new_text='1. 클릭하면 `0.3`초 동안 노랗게 반짝인다')
    assert check(good, tmp_path)['ok']
    assert not check(prop(op='modify', old_text='없는 문장', new_text='x'), tmp_path)['ok']


def test_batch_new_file_then_more_adds(tmp_path):
    second = prop(section='1. 개요', new_text='클릭 피드백 버튼.', frontmatter=None)
    rep = D.verify(EVENTS, str(tmp_path), [prop(), second])
    assert [r['ok'] for r in rep['results']] == [True, True]
    assert not D.verify(EVENTS, str(tmp_path), [second])['results'][0]['ok']   # 파일을 만드는 앞 수정안이 없으면 실패


def test_duplicate_add_rejected(tmp_path):
    D.apply(EVENTS, str(tmp_path), [prop()], 'all', 't')
    assert not check(prop(), tmp_path)['ok']


# ---- 승인: 충돌 표시는 자동 승인 안 됨, 거부된 건 안 씀
def test_apply_respects_check_and_conflict(tmp_path):
    ps = [prop(), prop(new_text='2. 다른 규칙', conflict='기존 결정과 반대'), prop(new_text='3. x', evidence=[])]
    out = D.apply(EVENTS, str(tmp_path), ps, 'all', 't')
    assert [d for _, d, _ in out] == ['approved', 'held_conflict', 'rejected_by_check']
    text = (tmp_path / 'button.md').read_text(encoding='utf-8')
    assert '0.3' in text and '다른 규칙' not in text
    log = [json.loads(l) for l in (tmp_path / '_log.jsonl').read_text(encoding='utf-8').splitlines()]
    assert len(log) == 3 and log[0]['proposal']['evidence'][0]['seq'] == 2


# ---- 섹션 삽입: 템플릿 순서
def test_sections_created_in_template_order(tmp_path):
    D.apply(EVENTS, str(tmp_path), [prop(section='3.Z 시나리오', new_text='#### Scenario: 클릭\n- **WHEN** 클릭\n- **THEN** 반짝임')], 'all', 't')
    D.apply(EVENTS, str(tmp_path), [prop(section='1. 개요', new_text='클릭 피드백을 주는 버튼.')], 'all', 't')
    D.apply(EVENTS, str(tmp_path), [prop()], 'all', 't')
    text = (tmp_path / 'button.md').read_text(encoding='utf-8')
    order = [text.index(h) for h in ('## 1. 개요', '## 3. 동작', '### 3.F 렌더 조건', '### 3.Z 시나리오')]
    assert order == sorted(order), text
    assert text.startswith('---\nname: Button')


def test_items_parsed_with_section_path():
    txt = '---\nname: a\n---\n\n# A\n\n## 3. 동작\n\n### 3.B 분기 우선순위\n\n1. 첫째\n   - 상수\n2. 둘째\n'
    its = D.items(txt)
    assert [i['section'] for i in its][-2:] == ['A > 3. 동작 > 3.B 분기 우선순위'] * 2
    assert its[-2]['text'] == '1. 첫째\n   - 상수'


# ---- 워터마크: 처리한 발화는 다음 material에서 빠짐
def test_material_watermark(tmp_path):
    m = D.build_material(EVENTS, str(tmp_path))
    assert len(m['turns']) == 1
    D.mark_processed(str(tmp_path), m)
    assert D.build_material(EVENTS, str(tmp_path))['turns'] == []


def test_marking_later_branch_does_not_hide_earlier_branch_request(tmp_path):
    header = {**EVENTS[0], 'agent': 'pi'}
    branch_a = [header, EVENTS[1]]
    branch_b = [header, {**EVENTS[1], 'seq': 30, 'text': '다른 분기 요구'}]
    D.mark_processed(str(tmp_path), D.build_material(branch_b, str(tmp_path)))
    assert D.build_material(branch_b, str(tmp_path))['turns'] == []
    material_a = D.build_material(branch_a, str(tmp_path))
    assert [message['seq'] for turn in material_a['turns'] for message in turn['user_messages']] == [2]
    record = json.loads((tmp_path / D.LOG).read_text())
    assert record['seqs'] == [30]
    assert 'upto_seq' not in record
    D.mark_processed(str(tmp_path), material_a)
    assert D.build_material(branch_a, str(tmp_path))['turns'] == []


def test_legacy_cutoffs_keep_linear_logs_but_do_not_hide_pi_branches(tmp_path):
    (tmp_path / D.LOG).write_text(json.dumps({'event': 'processed', 'session_id': SID, 'upto_seq': 99}) + '\n')
    assert D.build_material(EVENTS, str(tmp_path))['turns'] == []
    pi_events = [{**EVENTS[0], 'agent': 'pi'}, *EVENTS[1:]]
    assert D.build_material(pi_events, str(tmp_path))['turns']
    assert D.build_material(EVENTS, str(tmp_path), include_all=True)['turns']


def test_proposal_section_is_one_exact_template_heading_not_a_material_path(tmp_path):
    assert check(prop(section='3. 동작'), tmp_path)['ok']
    for section in ('주문 합계 > 3. 동작', '3. 동작 > 3.F 렌더 조건', '## 3. 동작', '3. 동작 invented'):
        report = check(prop(section=section), tmp_path)
        assert not report['ok']
        assert any('단일 템플릿 제목' in error for error in report['errors'])


# ---- ① 수집: 자동 삽입 문구 제거, 중복 제거
def test_cc_prompt_filters_auto_blocks():
    mk = lambda t: {'type': 'user', 'message': {'content': t}}
    assert C.cc_prompt(mk('<task-notification><task-id>x</task-id></task-notification>')) is None
    assert C.cc_prompt(mk('This session is being continued from a previous conversation ...')) is None
    assert C.cc_prompt(mk('<system-reminder>r</system-reminder>진짜 요청')) == '진짜 요청'
    assert C.cc_prompt({'type': 'user', 'message': {'content': [{'type': 'tool_result', 'content': 'x'}]}}) is None


def test_ask_user_question_answers_become_user_text():
    content = 'The user answered: "글 길이는?"="사용자가 매번 고름", "영어 용어는?"="Korean only". Read the answers carefully'
    assert C.cc_answers({}, content) == '글 길이는? → 사용자가 매번 고름\n영어 용어는? → Korean only'
    assert C.cc_answers({'answers': {'Q': 'A'}}, 'ignored') == 'Q → A'


def test_codex_user_text_strips_preamble_and_reply():
    t = C.codex_user_text([{'type': 'text', 'text': '# Files mentioned by the user:\n\n## a.pdf: C:\\a.pdf\n\n## My request:\n이거 해줘'}])
    assert t == '이거 해줘'
    r = C.codex_user_text([{'type': 'text', 'text': '<send_user_message_question_reply>\n[{"answer":"안 보여요"}]\n</send_user_message_question_reply>'}])
    assert r == '안 보여요'


def test_dedupe_resumed_sessions():
    a = [{'kind': 'session', 'session_id': 'a'}, {'kind': 'user_message', 'session_id': 'a', 'ts': '1', 'text': 'x'}]
    b = [{'kind': 'session', 'session_id': 'b'}, {'kind': 'user_message', 'session_id': 'b', 'ts': '1', 'text': 'x'},
         {'kind': 'user_message', 'session_id': 'b', 'ts': '2', 'text': 'y'}]
    assert C.dedupe([a, b]) == 1 and [r['text'] for r in b[1:]] == ['y']


def test_relpath_and_mask():
    assert C.relpath('C:\\p\\src\\a.py', 'C:\\p') == 'src/a.py'
    assert C.relpath('/other/a.py', '/p') == '/other/a.py'
    assert 'sk-' not in C.mask('key sk-abcdefghijklmnopqrstuvwxyz123')
