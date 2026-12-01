"""③ symbols.py · judge_status.py 회귀 테스트.  실행: python -m pytest tests -q   (spec_skill 폴더에서)"""
import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
import detect_changes as D
import judge_status as J
import symbols as S

PY = '''"""모듈 설명."""
import os
from typing import Any

LIMIT = 30
_NAMES = ("a", "b")


class Cart:
    """장바구니."""
    items: list

    def total(self) -> int:
        return sum(self.items)

    def todo(self):
        raise NotImplementedError


def apply_coupon(code: str, *, rate: float = 0.1) -> None:
    ...
'''

JS = '''import { x } from "./x.js";
// 주석 { 괄호 } 는 무시
const RE = /\\{\\{([^{}]+)\\}\\}/g;
const KEEP = "\\uE000";
export const MAX = 3;

export function area(w, h = 2) {
  const s = "}{";
  return w * h;
}

export const twice = (n) => {
  return n * 2;
};

export class Box {
  constructor(v) { this.v = v; }
  get value() { return this.v; }
  stub() {}
}

export default Box;
'''


def write(tmp, name, text):
    p = tmp / name; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text, encoding='utf-8'); return p


# ---------------------------------------------------------------- symbols.py
def test_python_symbols_and_stubs(tmp_path):
    write(tmp_path, 'src/cart.py', PY)
    r = S.scan(str(tmp_path))
    by = {s['name']: s for s in r['symbols']}
    assert set(by) == {'Cart', 'Cart.total', 'Cart.todo', 'apply_coupon'}
    assert by['Cart.total']['lines'] == [13, 14] and not by['Cart.total']['is_stub']
    assert by['Cart.todo']['is_stub'] and by['apply_coupon']['is_stub']
    assert by['Cart.total']['file'] == 'src/cart.py'


def test_body_hash_changes_with_body_only(tmp_path):
    p = write(tmp_path, 'a.py', 'def f():\n    return 1\n')
    h1 = S.scan(str(tmp_path))['symbols'][0]['body_hash']
    p.write_text('def f():\n\n    return 1   \n', encoding='utf-8')            # 공백만 바뀜
    assert S.scan(str(tmp_path))['symbols'][0]['body_hash'] == h1
    p.write_text('def f():\n    return 2\n', encoding='utf-8')
    assert S.scan(str(tmp_path))['symbols'][0]['body_hash'] != h1


def test_python_surface_has_imports_constants_signatures(tmp_path):
    p = write(tmp_path, 'src/cart.py', PY)
    out = S.surface(str(p), str(tmp_path))
    for must in ('import os', 'from typing import Any', 'LIMIT = 30', '_NAMES = ("a", "b")', 'class Cart:', '"""장바구니."""',
                 'items: list', 'def total(self) -> int:', 'def apply_coupon(code: str, *, rate: float=0.1) -> None:'):
        assert must in out, must
    assert 'return sum' not in out                                             # 본문은 넣지 않는다
    assert out.startswith('```python\n# src/cart.py')


def test_js_scanner_ignores_braces_in_strings_comments_regex(tmp_path):
    write(tmp_path, 'static/m.js', JS)
    by = {s['name']: s for s in S.scan(str(tmp_path))['symbols']}
    assert by['area']['lines'] == [7, 10]
    assert by['twice']['kind'] == 'function' and by['twice']['lines'] == [12, 14]
    assert by['Box']['lines'] == [16, 20]
    assert by['Box.stub']['is_stub'] and not by['Box.value']['is_stub']


def test_js_surface_and_invisible_chars(tmp_path):
    p = write(tmp_path, 'static/m.js', JS)
    out = S.surface(str(p), str(tmp_path))
    for must in ('import { x } from "./x.js";', 'export const MAX = 3;', 'const KEEP = "\\uE000";',
                 'export function area(w, h = 2) { /* 본문은 §3 참조 */ }', 'export default Box;'):
        assert must in out, must
    assert 'return w * h' not in out


def test_tests_excluded_by_default(tmp_path):
    write(tmp_path, 'tests/test_a.py', 'def test_x():\n    assert 1\n')
    write(tmp_path, 'a.py', 'def f():\n    return 1\n')
    assert [s['name'] for s in S.scan(str(tmp_path))['symbols']] == ['f']
    assert len(S.scan(str(tmp_path), include_tests=True)['symbols']) == 2


# ---------------------------------------------------------------- 테스트 실행 판별
def test_test_runner_detection():
    yes = ['python -m pytest -q', 'cd app && npm test', 'node --test tests/a.test.js 2>&1 | head', 'pytest tests/test_x.py; echo done']
    no = ['python -m pip list | Select-String "pytest"', 'cat tests/test_x.py', 'grep pytest README.md', 'npm install']
    assert all(J.test_runner(c, []) for c in yes)
    assert not any(J.test_runner(c, []) for c in no)
    assert J.test_runner('make check', ['make check'])


def test_piped_test_outcome_reads_output_not_exit_code():
    masked = {'cmd': 'python -m pytest -q 2>&1 | Select-Object -Last 2', 'ok': True, 'out_tail': '1 failed, 31 passed in 0.9s'}
    assert J.test_outcome(masked, []) == (False, 'output')
    good = {'cmd': 'npm test | Select-String "# fail"', 'ok': False, 'out_tail': '# tests 14\n# pass 14\n# fail 0'}
    assert J.test_outcome(good, []) == (True, 'output')
    single = {'cmd': 'python -m pytest -q', 'ok': False, 'out_tail': ''}
    assert J.test_outcome(single, []) == (False, 'exit_code')


# ---------------------------------------------------------------- 상태 판정
SID = 's1'


def make_project(tmp):
    write(tmp / 'proj', 'src/btn.py', 'def flash(sec=0.3):\n    return sec\n\n\ndef other():\n    return 1\n')
    return str(tmp / 'proj')


def base_events(extra):
    ev = [{'kind': 'session', 'session_id': SID, 'agent': 'claude_code', 'cwd': '/p', 'started_at': 't0', 'source': 'x'},
          {'kind': 'user_message', 'session_id': SID, 'turn': 1, 'seq': 1, 'ts': '2026-01-01T00:00:01Z', 'text': '버튼은 0.3초 동안 반짝이게 해줘'}]
    return ev + extra


def approve(spec_dir):
    p = {'op': 'add', 'spec_file': 'btn.md', 'section': '3.F 렌더 조건', 'new_text': '1. 클릭하면 `0.3`초 반짝인다',
         'frontmatter': {'name': 'Button', 'kind': 'component', 'targets': ['src/btn.py']},
         'evidence': [{'session_id': SID, 'seq': 1, 'quote': '0.3초 동안 반짝이게'}]}
    D.apply(base_events([]), spec_dir, [p], 'all', 't')


def change(seq, turn, ts, ranges=((1, 2),), file='src/btn.py'):
    return {'kind': 'file_change', 'session_id': SID, 'turn': turn, 'seq': seq, 'ts': ts, 'file': file, 'op': 'update', 'status': 'applied', 'ranges': [list(r) for r in ranges]}


def run_cmd(seq, turn, ts, ok, cmd='python -m pytest -q', out=''):
    return {'kind': 'command_run', 'session_id': SID, 'turn': turn, 'seq': seq, 'ts': ts, 'cmd': cmd, 'exit_code': 0 if ok else 1, 'ok': ok, 'out_tail': out}


def status(tmp, extra, complaints=None):
    spec = str(tmp / 'spec'); approve(spec)
    return J.judge(base_events(extra), spec, make_project(tmp), complaints)['items'][0]


def test_planned_when_no_change(tmp_path):
    assert status(tmp_path, [])['status'] == 'planned'


def test_completion_report_alone_is_not_implemented(tmp_path):
    report = {'kind': 'agent_message', 'session_id': SID, 'turn': 1, 'seq': 5, 'ts': '2026-01-01T00:00:05Z', 'text': '구현 완료했습니다!', 'final': True}
    assert status(tmp_path, [report])['status'] == 'planned'


def test_implemented_then_verified(tmp_path):
    ch = change(2, 1, '2026-01-01T00:00:02Z')
    it = status(tmp_path, [ch])
    assert it['status'] == 'implemented' and it['touched_symbols'][0]['name'] == 'flash'
    it = status(tmp_path / 'b', [ch, run_cmd(3, 1, '2026-01-01T00:00:03Z', True)])
    assert it['status'] == 'verified'


def test_test_before_change_does_not_verify(tmp_path):
    it = status(tmp_path, [run_cmd(2, 1, '2026-01-01T00:00:02Z', True), change(3, 1, '2026-01-01T00:00:03Z')])
    assert it['status'] == 'implemented'


def test_failed_test_after_change(tmp_path):
    it = status(tmp_path, [change(2, 1, '2026-01-01T00:00:02Z'), run_cmd(3, 1, '2026-01-01T00:00:03Z', False)])
    assert it['status'] == 'implemented' and '실패' in it['notes'][0]


def test_unrelated_later_change_is_not_linked(tmp_path):
    later = change(9, 4, '2026-01-01T00:09:00Z', ranges=((5, 6),))          # 다른 턴, 다른 함수(other)
    it = status(tmp_path, [change(2, 1, '2026-01-01T00:00:02Z'), run_cmd(3, 1, '2026-01-01T00:00:03Z', True), later])
    assert it['status'] == 'verified' and [c['seq'] for c in it['changes']] == [2]


def test_violated_by_verified_complaint_only(tmp_path):
    comp_msg = {'kind': 'user_message', 'session_id': SID, 'turn': 2, 'seq': 10, 'ts': '2026-01-01T00:10:00Z', 'text': '반짝임이 안 보이는데?'}
    ev = [change(2, 1, '2026-01-01T00:00:02Z'), run_cmd(3, 1, '2026-01-01T00:00:03Z', True), comp_msg]
    good = [{'spec_file': 'btn.md', 'item': '반짝인다', 'session_id': SID, 'seq': 10, 'quote': '반짝임이 안 보이는데'}]
    assert status(tmp_path, ev, good)['status'] == 'violated'
    fake = [{'spec_file': 'btn.md', 'item': '반짝인다', 'session_id': SID, 'seq': 10, 'quote': '색이 이상해'}]
    assert status(tmp_path / 'b', ev, fake)['status'] == 'verified'


def test_complaint_resolved_by_later_fix(tmp_path):
    comp_msg = {'kind': 'user_message', 'session_id': SID, 'turn': 2, 'seq': 10, 'ts': '2026-01-01T00:10:00Z', 'text': '반짝임이 안 보이는데?'}
    fix = change(11, 2, '2026-01-01T00:11:00Z')
    ev = [change(2, 1, '2026-01-01T00:00:02Z'), comp_msg, fix, run_cmd(12, 2, '2026-01-01T00:12:00Z', True)]
    comps = [{'spec_file': 'btn.md', 'item': '반짝인다', 'session_id': SID, 'seq': 10, 'quote': '반짝임이 안 보이는데'}]
    assert status(tmp_path, ev, comps)['status'] == 'verified'


def test_stub_change_stays_planned(tmp_path):
    spec = str(tmp_path / 'spec'); approve(spec)
    write(tmp_path / 'proj', 'src/btn.py', 'def flash(sec=0.3):\n    raise NotImplementedError\n')
    it = J.judge(base_events([change(2, 1, '2026-01-01T00:00:02Z')]), spec, str(tmp_path / 'proj'))['items'][0]
    assert it['status'] == 'planned' and 'stub' in it['notes'][0]


def test_later_session_preserves_historical_verification_but_not_fresh_proof(tmp_path):
    spec = str(tmp_path / 'spec')
    approve(spec)
    project = make_project(tmp_path)
    events = base_events([change(2, 1, '2026-01-01T00:00:02Z'),
                          run_cmd(3, 1, '2026-01-01T00:00:03Z', True)])
    original = J.judge(events, spec, project)
    assert original['items'][0]['status'] == 'verified'
    write(tmp_path / 'spec', J.STATUS_FILE, json.dumps(original))
    later = [{'kind': 'session', 'session_id': 's2', 'agent': 'pi', 'cwd': project}]
    historical = J.judge(later, spec, project)
    item = historical['items'][0]
    assert item['status'] == 'verified'
    assert item['last_test'] == original['items'][0]['last_test']
    assert item['evidence_scope'] == 'historical'
    assert 'not fresh proof' in J.markdown(historical)
    write(tmp_path / 'spec', J.STATUS_FILE, json.dumps(historical))
    write(tmp_path / 'proj', 'src/btn.py', 'def flash(sec=0.3):\n    return sec + 1\n')
    invalidated = J.judge(later, spec, project)['items'][0]
    assert invalidated['status'] == 'planned'
    assert invalidated['evidence_scope'] == 'stale'
    assert any('invalidate' in note for note in invalidated['notes'])


def test_missing_request_current_target_edits_do_not_reuse_old_passing_test(tmp_path):
    spec = str(tmp_path / 'spec')
    approve(spec)
    project = make_project(tmp_path)
    old = J.judge(base_events([change(2, 1, '2026-01-01T00:00:02Z'),
                              run_cmd(3, 1, '2026-01-01T00:00:03Z', True)]), spec, project)
    write(tmp_path / 'spec', J.STATUS_FILE, json.dumps(old))
    later = [{'kind': 'session', 'session_id': 's2', 'agent': 'pi', 'cwd': project},
             {**change(2, 1, '2026-01-02T00:00:02Z'), 'session_id': 's2'},
             {**run_cmd(3, 1, '2026-01-02T00:00:03Z', True), 'session_id': 's2'}]
    item = J.judge(later, spec, project)['items'][0]
    assert item['status'] == 'implemented'
    assert item['last_test']['session_id'] == SID
    assert item['evidence_scope'] == 'stale'


def test_historical_violation_stays_unresolved_in_another_session_even_after_unlinked_edit(tmp_path):
    spec = str(tmp_path / 'spec')
    approve(spec)
    project = make_project(tmp_path)
    complaint = {'kind': 'user_message', 'session_id': SID, 'turn': 2, 'seq': 10,
                 'ts': '2026-01-01T00:10:00Z', 'text': '반짝임이 안 보이는데?'}
    complaints = [{'spec_file': 'btn.md', 'item': '반짝인다', 'session_id': SID, 'seq': 10,
                   'quote': '반짝임이 안 보이는데'}]
    old = J.judge(base_events([complaint]), spec, project, complaints)
    write(tmp_path / 'spec', J.STATUS_FILE, json.dumps(old))
    later = [{'kind': 'session', 'session_id': 's2', 'agent': 'pi', 'cwd': project}]
    historical = J.judge(later, spec, project)
    assert historical['items'][0]['status'] == 'violated'
    assert historical['items'][0]['complaints'] == old['items'][0]['complaints']
    assert 'not fresh proof' in J.markdown(historical)
    write(tmp_path / 'spec', J.STATUS_FILE, json.dumps(historical))
    write(tmp_path / 'proj', 'src/btn.py', 'def flash():\n    return 99\n')
    stale = J.judge(later, spec, project)['items'][0]
    assert stale['status'] == 'violated'
    assert stale['evidence_scope'] == 'stale'


def test_old_active_session_passing_test_does_not_reverify_off_transcript_code_edit(tmp_path):
    spec = str(tmp_path / 'spec')
    approve(spec)
    project = make_project(tmp_path)
    events = base_events([change(2, 1, '2026-01-01T00:00:02Z'),
                          run_cmd(3, 1, '2026-01-01T00:00:03Z', True)])
    original = J.judge(events, spec, project)
    write(tmp_path / 'spec', J.STATUS_FILE, json.dumps(original))
    write(tmp_path / 'proj', 'src/btn.py', 'def flash():\n    return 99\n')
    item = J.judge(events, spec, project)['items'][0]
    assert item['status'] == 'implemented'
    assert item['evidence_scope'] == 'stale'
    write(tmp_path / 'spec', J.STATUS_FILE, json.dumps(J.judge(events, spec, project)))
    again = J.judge(events, spec, project)['items'][0]
    assert again['status'] == 'implemented'
    assert again['evidence_scope'] == 'stale'
