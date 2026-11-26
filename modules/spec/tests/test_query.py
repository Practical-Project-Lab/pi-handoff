"""④ query.py · db_adapter.py 회귀 테스트.  실행: python -m pytest tests -q   (spec_skill 폴더에서)"""
import json, os, sqlite3, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
import db_adapter as A
import query as Q

SPEC_A = """---
name: Button
targets:
  - src/btn.tsx
---

# Button

## 1. 개요

클릭 피드백 버튼.

## 3. 동작

### 3.F 렌더 조건

1. 클릭하면 `0.3`초 동안 반짝인다
2. 다크모드에서도 강조 색은 배경보다 밝다
"""
SPEC_B = """---
name: Cart
targets:
  - src/cart.py
---

# Cart

## 3. 동작

### 3.D 계산 규칙

1. 쿠폰 할인은 합계에서 빼고 0 아래로 내려가지 않는다
"""


def make_spec(tmp, status=None):
    d = tmp / 'spec'; d.mkdir()
    (d / 'btn.md').write_text(SPEC_A, encoding='utf-8'); (d / 'cart.md').write_text(SPEC_B, encoding='utf-8')
    if status: (d / '_status.json').write_text(json.dumps({'items': status}, ensure_ascii=False), encoding='utf-8')
    return str(d)


def test_file_overlap_ranks_first(tmp_path):
    spec = make_spec(tmp_path)
    r = Q.search(spec, '쿠폰 할인 계산', files=['src/btn.tsx'])
    assert r['items'][0]['spec_file'] == 'btn.md'                 # 작업 파일이 겹치는 spec이 먼저
    assert any(h['spec_file'] == 'cart.md' for h in r['items'])    # 지시문과 겹치는 다른 spec도 나온다


def test_lexical_match_without_files(tmp_path):
    spec = make_spec(tmp_path)
    r = Q.search(spec, '쿠폰 할인이 음수가 돼요')
    assert r['items'] and r['items'][0]['spec_file'] == 'cart.md'


def test_status_attached_and_violation_flagged(tmp_path):
    st = [{'spec_file': 'btn.md', 'text': '2. 다크모드에서도 강조 색은 배경보다 밝다', 'status': 'violated', 'notes': [], 'touched_symbols': []},
          {'spec_file': 'btn.md', 'text': '1. 클릭하면 `0.3`초 동안 반짝인다', 'status': 'verified', 'notes': [],
           'touched_symbols': [{'file': 'src/btn.tsx', 'name': 'flash'}]}]
    spec = make_spec(tmp_path, st)
    r = Q.search(spec, '버튼 색', files=['src/btn.tsx'])
    by = {h['text'].split('\n')[0]: h for h in r['items']}
    assert by['2. 다크모드에서도 강조 색은 배경보다 밝다']['status'] == 'violated'
    assert by['1. 클릭하면 `0.3`초 동안 반짝인다']['code'] == ['src/btn.tsx:flash']
    out = Q.render(r, None)
    assert '[!]' in out and '위반 보고 있음' in out and '[x]' in out


def test_db_off_by_default(monkeypatch):
    monkeypatch.delenv('SPEC_DB_BACKEND', raising=False)
    assert A.past_decisions('아무거나') == []


def test_mcp_backend_not_implemented():
    import pytest
    with pytest.raises(NotImplementedError):
        A.past_decisions('x', backend='mcp')


def test_sqlite_backend_normalizes_and_follows_chain(tmp_path):
    p = tmp_path / 'd.db'
    con = sqlite3.connect(p)
    con.execute('CREATE TABLE decisions (decision_id TEXT, session_id TEXT, decision TEXT, reason TEXT, quote TEXT, msg_seq INTEGER, '
                'decided_at TEXT, status TEXT, superseded_by TEXT, quote_verified INTEGER, scope TEXT)')
    rows = [('D-1', 's', '버튼 반짝임은 0.5초로 한다', None, 'q', 1, '2026-01-01', 'superseded', 'D-2', 1, 'app'),
            ('D-2', 's', '버튼 반짝임은 0.3초로 줄인다', '길면 거슬린다', 'q', 2, '2026-01-02', 'active', None, 1, 'app'),
            ('D-3', 's', '로그는 한국어로 쓴다', None, 'q', 3, '2026-01-03', 'active', None, 1, 'other')]
    con.executemany('INSERT INTO decisions VALUES (?,?,?,?,?,?,?,?,?,?,?)', rows); con.commit(); con.close()
    out = A.past_decisions('버튼 반짝임 시간', backend='sqlite', db_path=str(p), scope='app')
    assert [d['id'] for d in out] == ['D-2']                      # 대체된 D-1은 현재 결정 D-2로 합쳐진다
    d = out[0]
    assert d['reason'] == '길면 거슬린다' and d['reason_missing'] is False
    assert [h['id'] for h in d['history']] == ['D-1', 'D-2']


def test_keywords_handle_short_korean_and_particles():
    kws = A._keywords('충돌 판정이 튀는 문제 TransformCollisionDetectionSystem.cs')
    assert '충돌' in kws and '판정' in kws and 'TransformCollisionDetectionSystem' in kws and '문제' not in kws
