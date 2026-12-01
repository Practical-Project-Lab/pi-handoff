# spec skill (프로토타입)

팀원 각자의 에이전트 대화에서 정해진 요구·변경·폐기를 팀 공용 `spec/` 파일로 옮기고, 다음 에이전트에게 관련 spec과 구현 상태만 돌려주는 skill.
설계 근거는 `workspace/handoff.md`(Spec 파트 인계 자료), spec 형식의 측정 근거는 `2026_note/spec-format-exp/v1/08·09_결과`.

에이전트가 읽는 지시문은 [`SKILL.md`](SKILL.md)다. 이 README는 사람용 개요다.

## 구성

```text
spec_skill/
├─ SKILL.md                  에이전트용 절차와 규칙 (작업 시작 ④ / 작업 끝 ①②③)
├─ scripts/
│  ├─ collect.py             ① 세션 로그 → 공통 이벤트 4종 (어댑터: Claude Code, Codex)
│  ├─ detect_changes.py      ② material(재료) → verify(인용 대조) → apply(승인분만 반영) → mark(처리 위치)
│  ├─ symbols.py             파일·함수 목록, spec §2 공개 표면 자동 생성 (Python, JS/TS)
│  ├─ judge_status.py        ③ 증거 기반 구현 상태 → spec/_status.json
│  ├─ query.py               ④ 지시문·작업 파일 → 관련 spec 항목 + 상태 (+ 과거 결정)
│  └─ db_adapter.py          팀 DB 조회를 감싸는 함수 하나 (none / sqlite / mcp)
├─ templates/spec_item.md    spec 형식 (04 잠정 템플릿 + §2에 import·모듈 상수 — 2026-11-14 고정)
├─ tests/                    41개 (python -m pytest tests -q)
└─ demo/
   ├─ monodreams/            SWE-chat 원본 세션 1개 → spec 3개
   └─ aisw/                  AISW 타자 마을 세션 4개 → spec 3개 + _status.json (11개 verified)
```

스크립트는 LLM을 부르지 않는다. 판단(발화 분류·수정안 작성)은 skill을 실행하는 에이전트가 하고, 스크립트는 재료를 모으고 결과를 기계로 검증한다.

## 편향 방지 장치

판단하는 에이전트가 방금 그 작업을 한 당사자라서 다음 셋을 스크립트가 강제한다.

1. **인용 대조** — spec 수정안의 근거 인용이 그 위치의 사용자 발화 원문에 글자 그대로 있어야 한다. 에이전트 말만으로는 spec이 안 바뀐다 (`detect_changes.py verify`)
2. **구현 상태는 증거로** — 같은 턴의 파일 수정 + 그 뒤 테스트 통과. 완료 보고는 안 쓴다. 출력을 파이프로 거른 테스트는 종료 코드 대신 출력의 결과 요약으로 판정한다 (`judge_status.py`)
3. **반영은 승인분만** — `apply`는 검증 통과 + 승인 번호만 쓴다. 충돌 표시가 있으면 데모 자동 승인에서도 빠진다

### Unified Pi integration

The injected workflow uses only `spec_*` tools, not this upstream skill's shell apply procedure. `spec_apply` and `spec_mark` enforce human approval at their API boundary; arbitrary shell/filesystem tools are not OS-sandboxed.

Pi evidence requires an exact original plain-text interactive/RPC input bound at `message_start` to the delivered text, SHA-256 and message timestamp. Expanded templates/skills, untracked messages, source-only legacy markers and identical queued inputs from mixed sources are excluded with material provenance notes; restate requirements directly in plain text. Existing approved records and historical status remain readable.

Processed material records exact `(session_id, seq)` positions so marking one branch cannot hide another. Legacy linear Claude/Codex cutoffs remain supported; old Pi cutoffs are conservatively re-reviewed. Proposal `section` is one exact template heading (`3. 동작`), never a hierarchy path (`주문 합계 > 3. 동작`).

All bundled apply/log, mark and status writers use the same blocking POSIX `flock` at the project `.spec.lock` (macOS/Linux). The final approval fingerprint check and apply writes share this lock. It is advisory: external editors do not participate.

When the active branch/session lacks an approved item's original request, status retains historical evidence with explicit stale/not-fresh-proof notes. Current target edits invalidate old verification, including edits detected from target-content snapshots; unresolved violations are not silently cleared by an unrelated session.

## 빠른 실행 (데모 B)

```bash
cd spec_skill
W=<AISW/WEEK2 경로>
python scripts/query.py --spec demo/aisw/spec "빈칸 힌트를 초성으로 바꿔줘" --files static/typing.js
python scripts/judge_status.py --events demo/aisw/typing_events.jsonl --spec demo/aisw/spec --project "$W" --markdown --dry-run
python scripts/judge_status.py --events demo/aisw/typing_events.jsonl --spec demo/aisw/spec --project "$W" --markdown --as-of 2026-09-14T05:47:12Z
python scripts/symbols.py surface "$W/static/typing.js" --root "$W"
```

## 알려진 한계 (차차 고칠 것)

- **지원 언어**: `symbols.py`는 Python·JS·TS만. Java·C#은 아직 없다 (monodreams는 C#이라 상태 판정의 함수 연결이 비어 있다)
- **verified의 뜻**: "이 spec의 테스트가 마지막 수정 뒤 통과했다". 항목 하나하나가 테스트로 덮였다는 뜻은 아니다
- **요청↔수정 연결**: 같은 턴(되묻기면 다음 턴까지) 기준. 여러 턴에 걸친 구현은 첫 턴 이후 같은 함수를 다시 고친 수정만 따라간다
- **조회 순위**: 파일 겹침 + 글자 trigram. 의미 검색(임베딩)은 없다
- **팀 DB**: `agentmem` 백엔드는 agentmem 서버의 MCP `memory_ask`로 묻는다. 서버가 후보를 판정·검증하고, 확실한 결정이 없으면 빈 목록을 돌려준다. `sqlite` 백엔드는 DB 파일을 직접 읽는 부분 문자열 검색이라 관련 없는 질문에도 후보를 내며, 결과를 "검증 안 된 후보"로 표시한다
- **skill 위치**: 지금은 `workspace/spec_skill/`. 팀 저장소에 넣을 때 `.claude/skills/spec/`로 옮기고 Codex용 `AGENTS.md` 안내를 붙인다
- **DB 팀원 요구 사항**(`reason`·`alternatives` 구조화 필드, 결정↔파일 연결, `competing_actives` 노출)은 인계 문서 목록 그대로 남아 있다
