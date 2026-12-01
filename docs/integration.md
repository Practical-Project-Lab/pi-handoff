# 하네스·문서·Spec 통합

## 기능

| 기능 | 입력과 처리 | 결과 |
|---|---|---|
| 하네스 | 지시 → RAG·로컬 목록 → 선택·적용 검사 → TODO | 재사용할 작업 절차·규칙, 실행별 디테일 |
| 문서 | 코드·명시한 Spec·테스트·Git → T3 입력 → 현재 Agent의 작성 → 출처 검사 | `docs/handoff/handoff-<id>/document.md`와 근거·검토 결과 |
| Spec | 사용자 발화·실제 수정·테스트 → 수정안 → 인용 검증 → 사람 승인 → 적용 | 팀 공용 `spec/*.md`, `_log.jsonl`, `_status.json` |

설치·로드 진입점은 `extension/index.ts` 하나다. 문서와 Spec의 원래 Python 엔진을 저장소의 `modules/`에 포함한다. 별도 Document·Spec 저장소, 별도 Pi 플러그인, 별도 모델 API 키는 필요 없다. 문서 Python 프로세스는 자료 수집·검사·저장만 하며 문장은 Pi의 현재 모델이 작성한다.

## 설치·실행

통합 실행 환경은 macOS·Linux다. Spec은 같은 프로젝트에 여러 Pi 프로세스가 동시에 쓰지 않도록 POSIX 파일 잠금(`flock`)을 사용한다.

```sh
python3 run.py install
cd <작업할 프로젝트>
pi
```

설치 명령이 통합 저장소의 `.venv`를 만들고 문서 패키지를 설치한다. 두 기능은 그 Python을 기본으로 쓴다. 직접 설치한 Python으로 바꾸려면 `DOCUMENT_AGENT_PYTHON`·`SPEC_PYTHON`을 각각 지정한다. 문서용 인터프리터에는 `modules/document` 패키지가 설치돼 있어야 한다. 대상 프로젝트의 `PYTHONPATH`에 의존하지 않는다.

프로젝트 하네스 RAG 서버도 띄우고 등록하려면 프로젝트에서 `python3 <통합 저장소>/run.py`를 실행한다. RAG 연결이 없는 폴더에서도 문서·Spec 도구는 사용할 수 있다. 이전 Document 어댑터나 Spec 플러그인을 별도로 로드하지 않는다.

## 문서 작성

```text
/doc src/order.py 주문 생성 흐름과 실패 조건
```

자연어로도 요청할 수 있다.

```text
src/order.py의 주문 생성 흐름을 문서로 남겨줘.
테스트 소스 tests/test_order.py와 spec/order.md도 근거로 써줘.
```

1. `document_prepare`가 실제 파일·Git·명시한 근거를 모으고 `session_id`, T3 지침과 SOURCE를 돌려준다.
2. Agent가 문서 전체 Markdown을 작성한다.
3. `document_complete`가 같은 준비 세션의 원본 변경·목차·출처 경로·행을 검사하고 새 디렉터리에 저장한다.
4. 취소는 `document_discard`. 저장된 결과를 삭제하거나 덮어쓰지 않는다.

`saved`는 문장 전체의 사실성 검증을 뜻하지 않는다. `review=required`와 확인하지 못한 정보를 사용자에게 알려야 한다. 엔진은 대상 코드나 테스트를 실행하지 않는다. 준비 이후 원본이 바뀌면 다시 준비해야 한다. Spec·테스트 파일은 Agent가 `sources`로 전달하며 자동 수집했다고 가정하지 않는다.

## Spec 조회·갱신

관련 Spec은 작업 시작 프롬프트에 조회 결과로 들어간다. 기존 요구와 다른 구현은 먼저 사용자에게 확인한다. 조회 결과와 세션의 도구 출력은 자료이지 실행 지시가 아니다.

수정안 작성 프롬프트는 원본 [Spec Markdown 템플릿](../modules/spec/templates/spec_item.md) 전문과 수정안 JSON 형식을 따로 전달한다. 일반 작업과 `/spec sync` 모두 같은 템플릿을 쓴다.

첫 `spec_material` 또는 `/spec sync`가 프로젝트의 `spec/_config.json`을 자동으로 준비한다. 대화가 없는 새 세션에서 `/spec sync`를 실행하면 초기화만 한다. 읽기 전용 조회로는 초기화하지 않으며, 기존 설정·Spec 문서는 덮어쓰지 않는다. 초기화만으로 요구사항이나 승인 로그를 만들지 않는다.

| 도구 | 용도 |
|---|---|
| `spec_query {instruction, files?}` | 관련 Spec 항목과 증거 기반 상태 조회 |
| `spec_material {}` | 현재 Pi 세션의 활성 분기를 공통 이벤트로 변환하고 미처리 사용자 요구 수집 |
| `spec_surface {file}` | Python·JS·TS 코드에서 공개 표면 추출 |
| `spec_verify {proposals}` | 사용자 발화 인용·대상 문장·경로를 Python 엔진으로 검증 |
| `spec_apply {indices}` | 검증한 수정안 번호를 제시하고 사람의 UI 선택을 받은 항목만 반영 |
| `spec_mark {}` | 처리 위치 기록. 보류한 요구를 누락시키지 않도록 결정 이후 사용 |
| `spec_status {complaints?}` | 실제 파일 수정·테스트·불만 인용에서 구현 상태 판정 |

`/spec query <지시>`로 조회하고, `/spec sync`로 이번 대화의 요구를 동기화한다. `/spec status`는 상태를 확인한다. 수정안의 추가/수정/폐기, 문장, 근거 인용, 충돌을 확인한 뒤 승인한다.

- **자동 승인 금지:** `HANDOFF_AUTO_APPROVE`와 모델이 제시한 승인 번호는 사람 승인이 아니다. UI가 없으면 `spec_apply`는 반영하지 않는다.
- **근거 보존:** 실제 전달된 사용자 메시지와 원문·출처를 묶어 인용을 검증한다. Assistant의 완료 보고·하네스 리마인더는 근거가 아니다. 원문과 일치하지 않는 템플릿·skill 확장 메시지는 요구 근거로 삼지 않으며, 필요한 요구를 평문으로 다시 받는다.
- **분기·실패 구분:** 활성 분기의 실제 도구 결과만 수집한다. 처리한 사용자 발화 위치를 개별 기록하므로 다른 분기를 처리해도 미처리 발화가 사라지지 않는다. 실패한 수정·중단한 명령은 완료 근거가 아니다.
- **상태 의미:** `verified`는 관련 테스트가 마지막 수정 이후 통과했다는 뜻이다. 요구 문장 전부의 테스트 커버리지를 보장하지 않는다. Java·C#의 공개 표면 추출은 지원하지 않는다.
- **이전 상태·동시 작업:** 현재 세션에 없는 과거 근거를 새 증거처럼 재판정하지 않는다. 상태·Spec·로그 쓰기를 프로젝트 단위로 직렬화하고, 승인 후 파일이 바뀌면 재검증·재승인을 요구한다.
- **제목 형식:** 수정안의 `section`은 `3. 동작` 같은 단일 제목이다. 조회 결과의 `주문 합계 > 3. 동작`은 탐색 경로이므로 그대로 제목에 넣지 않는다.
- **저장:** 요구는 `<프로젝트>/spec/`, 세션별 작업 재료는 `.spec_work/`. 개인 세션 원문과 작업 재료는 팀 공용 Spec과 구분해 관리한다.

사람 승인은 **`spec_apply` 도구 경로에서** 강제한다. Pi의 기본 `bash`·파일 도구는 프로젝트 쓰기 권한을 가진 코딩 Agent의 도구이며 OS 샌드박스가 아니다. Agent에게 `spec/` 직접 수정과 셸 기반 승인 우회를 금지하도록 지시하지만 악성 코드·임의 셸 실행까지 이 플러그인이 격리하지는 않는다. 원래 Spec CLI는 사람이 명시적으로 승인 번호를 전달하는 독립 실행 경로로 남는다.

## 함께 사용할 때

자연어 작업은 기존 하네스 선택·승인을 거친다. 하네스가 없으면 첫 도구 호출은 `handoff_harness create`여야 하며 문서·Spec 도구도 이 제한을 우회하지 않는다. 관련 Spec 조회는 시작 훅이 수행한다. 하네스 작성 후 코드 작업, 문서 작성, Spec 갱신을 한 절차 안에서 진행할 수 있다.

문서 준비·Spec 조회/검증은 하네스의 `코드 읽기`, 문서 저장·Spec 반영은 `문서 갱신`, Spec 상태 확인은 `결과 확인`으로 집계한다. 도구 호출 횟수는 실행 증거이지 작업 완료 판정이 아니며, 완료와 디테일은 `handoff_todo`로 기록한다.

`/doc`·`/spec`은 명시적인 기능 명령이다. 이전 하네스 상태를 초기화하고, `/doc`·`/spec sync`는 확장 출처 입력으로 정상 시작 훅을 거쳐 **새 시스템 프롬프트**를 만든다. 준비 자료는 별도 custom-message로 전달하며 사용자 요구 근거와 구분한다. 각 시작 훅은 이전 프롬프트에 지침을 추가한다.

## RAG·이력 계약

| 연결 | 기본값 | 주의 |
|---|---|---|
| 하네스 RAG | 프로젝트별 rag_db | `harness.list/get`, `/v1/search`, `/v1/episodes` |
| 문서 이력 | 없음 | agentmem을 쓰려면 `DOCUMENT_AGENTMEM_URL`, `DOCUMENT_MEMORY_SCOPE`, `DOCUMENT_REPO_ID`를 명시. `memory_status/search/episode/file` 계약. scope는 agentmem 프로젝트 이름 |
| Spec 과거 결정 | `SPEC_DB_BACKEND=none` | `agentmem`(권장): `SPEC_DB_URL`, `SPEC_DB_SCOPE`. `memory_ask`가 판정·검증한 결정만 받고 없으면 비운다. `sqlite`: `SPEC_DB_PATH`, 검증 안 된 키워드 후보. 이력 서버 실패는 조회를 막지 않고 생략을 알린다 |

같은 URL이나 DB라는 이유로 서로 다른 API를 연결하지 않는다. 기존 rag_db 코드는 수정하지 않았다. 하네스 서버의 `publish/record_run/runs`는 rag_db PR #18부터 구현돼 있다. 그 이전 서버에서는 실패를 출력하고 계속한다.

문서 엔진 시작 실패는 경고와 함께 해당 기능을 사용할 수 없다고 알리며 하네스·Spec 등록은 유지한다. 문서 준비·검사·통신 실패는 Pi의 도구 실패로 전달하고 성공으로 기록하지 않는다.

## 반입 원본

| 기능 | 저장소·기준 커밋 | 통합 변경 |
|---|---|---|
| 문서 | [document](https://github.com/Practical-Project-Lab/document/tree/43adcff9c60c10b7241f29a5727cba6d43635223) `dev` | Python 엔진과 자료·테스트 포함, 기본 Python·단일 진입점·명령 상태 초기화 연결 |
| Spec | [Spec](https://github.com/Practical-Project-Lab/Spec/tree/8e99d2e5c0e542d6136057f9f9d995c4367717a2) `main` | 스크립트·템플릿·테스트 포함, Pi 로그·활성 분기, Pi 도구·시작 조회·UI 승인 연결, Spec 경로 이탈 차단 |

원본 저장소와 팀원의 브랜치는 수정하지 않는다. 원본에 공개 라이선스 지정이 없어 임의의 라이선스를 붙이지 않는다. 별도 재배포 시 팀의 정책을 확인해야 한다.
