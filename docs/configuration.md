# 설정과 실행

## 환경 변수

| 변수 | 기본값 | 뜻 |
|---|---|---|
| `HANDOFF_PROJECT` | 없음 (`run.py`가 넣음) | 프로젝트 이름. 없으면 등록된 폴더의 프로젝트 |
| `HANDOFF_HARNESS_DIR` | 없음 (`run.py`가 넣음) | 프로젝트 하네스 폴더. 없으면 등록된 폴더에서 찾는다 |
| `HANDOFF_HARNESS_STATE` | 하네스 폴더 옆 `harness_state` | 올린 하네스와 실행 기록 폴더 |
| `HANDOFF_MEMORY_URL`, `HANDOFF_MEMORY_SCOPE` | 없음 (`run.py`가 넣음) | 과거 에피소드를 받을 agentmem 주소와 프로젝트 이름 |
| `HANDOFF_PROJECT_REPO` | 없음 | 하네스 폴더에 여러 프로젝트가 섞여 있을 때: 목록 범위를 repo_id로 |
| `HANDOFF_PROJECT_PATH` | 없음 | 하네스 폴더에 여러 프로젝트가 섞여 있을 때: 목록 범위를 경로로 |
| `HANDOFF_AUTO_APPROVE` | 없음 | `1`이면 진행 확인 없이 하네스 적용. 없으면 묻고, UI가 없으면 시작하지 않는다 |
| `HANDOFF_MODE` | `user` | `dev`면 개발 모드 |
| `PI_CODING_AGENT_DIR` | `~/.pi/agent` | pi 설정 위치 (pi 규칙). 확장 연결, 폴더 등록, 로컬 저장소가 여기 있다 |
| `HANDOFF_SRC` | `../handoff` | `run.py`: `build`, `publish`, `--scenario gir`에 쓰는 handoff 저장소 |
| `DOCUMENT_AGENT_PYTHON` | 통합 저장소 `.venv/bin/python` (Windows: `.venv/Scripts/python.exe`) | 내장 문서 패키지를 설치한 Python |
| `SPEC_PYTHON` | 위와 같은 `.venv` Python | 내장 Spec 스크립트를 실행할 Python |
| `DOCUMENT_AGENTMEM_URL`, `DOCUMENT_MEMORY_SCOPE`, `DOCUMENT_REPO_ID` | 없음 | 문서용 선택적 agentmem 이력. 세 값을 명시하며 `HANDOFF_MEMORY_URL`을 자동으로 쓰지 않음. scope는 agentmem 프로젝트 이름(`memory_status.projects`)이며 없는 이름이면 `AGENTMEM_SCOPE_UNKNOWN` |
| `SPEC_DB_BACKEND`, `SPEC_DB_URL`, `SPEC_DB_PATH`, `SPEC_DB_SCOPE` | `none`, 없음, 없음, 없음 | Spec 과거 결정. `agentmem`: agentmem MCP `memory_ask`(`SPEC_DB_URL`, 서버 LLM 필요, 확실한 결정만·없으면 비움). `sqlite`: 결정 DB 직접 읽기(`SPEC_DB_PATH`), 검증 안 된 키워드 후보 |

## 프로젝트, 하네스 폴더, agentmem

- 프로젝트마다 하네스 폴더가 하나다(`.data/projects/<프로젝트>/harnesses/`). 서버를 띄우지 않는다.
- 과거 에피소드는 agentmem 하나에서 받는다. agentmem의 프로젝트 이름(scope)은 `--memory-scope`, 없으면 이 폴더의 git 원격(`owner/repo`)이나 이 프로젝트 이름과 **정확히 같은** agentmem 프로젝트다. 그 밖에는 추측하지 않는다(agentmem에 프로젝트가 하나뿐이어도 무관한 폴더에 연결하지 않는다). 정하지 못하거나 agentmem이 응답하지 않으면 에피소드 조회 없이 진행한다.
- 에피소드는 scope가 있을 때만 받고, 받은 에피소드마다 `project.repo_id`가 scope와 같은지 확인한다. agentmem은 에피소드 id를 모든 프로젝트에서 찾기 때문이다.
- 프로젝트 이름(`--project`가 없을 때): 이미 등록된 폴더(또는 그 하위)면 그 프로젝트(단 그 안의 별도 git 저장소, 또는 그 프로젝트의 다른 폴더와 git 원격이 다른 저장소는 제외), git 원격이 있으면 `owner__repo`(같은 저장소의 다른 클론은 하네스를 공유), 없으면 폴더 이름이다. 같은 이름으로 다른 폴더가 이미 등록돼 있으면 경로 해시를 붙여 나눈다(`a/api`와 `b/api`는 `api`, `api-<해시>`).
- 확장이 프로젝트를 찾는 순서:
  1. `HANDOFF_HARNESS_DIR`과 `HANDOFF_PROJECT` (`run.py`가 넣는다)
  2. `~/.pi/agent/pi-handoff.json`에 등록된 폴더 중 현재 폴더를 포함하는 가장 깊은 것. 사이에 별도 git 저장소(`.git`)가 있으면 제외 (`run.py`가 실행할 때 등록하고, 한 폴더는 한 프로젝트에만 남긴다)
  3. 둘 다 없으면 하네스 없이 진행하고 그렇다고 알린다.

## `run.py`

표준 라이브러리만 쓰는 실행 도구다.

| 명령 | 하는 일 |
|---|---|
| `install [--dev]` | pi 0.73.1 설치, 문서 엔진용 `.venv` 설치, 통합 확장 한 개 연결, `config/models.json` 복사. `--dev`는 TS·Python 테스트 의존성도 설치 |
| (없음) | agentmem을 확인하고 폴더를 등록한 뒤 pi 실행. 기본 모델 `--provider openai-codex --model gpt-6-luna` |
| `build --project P [--memory-url U] [--memory-scope S]` | agentmem에 있는 P의 전체 세션으로 handoff가 하네스를 만들어 P의 하네스 폴더에 두기 |
| `publish --project P --workspace <dir>` | handoff 작업공간의 승인된 하네스를 P의 하네스 폴더에 두기 |
| `projects` | 프로젝트, 하네스 수, agentmem, 연결된 폴더 |

실행 옵션:

| 옵션 | 뜻 |
|---|---|
| `--project P` | 프로젝트 이름 |
| `--workdir DIR` | pi가 작업할 폴더 |
| `--scenario gir` | `gir` 프로젝트(GIR 세션과 하네스)와 새로 만든 GIR 모양 저장소 |
| `--dev` | 개발 모드 |
| `--auto-approve` | 진행 확인 없이 적용 |
| `--memory-url URL` | agentmem 서버 (기본 `HANDOFF_MEMORY_URL`, 없으면 `http://127.0.0.1:8765`) |
| `--memory-scope NAME` | agentmem 프로젝트 이름 |
| `-- <pi 인자>` | `--` 뒤는 pi에 그대로 (예: `-- --mode json -p "지시"`) |

## 프로젝트 데이터

| 항목 | 위치 |
|---|---|
| 프로젝트 하네스 | `.data/projects/<프로젝트>/harnesses/` |
| 올린 하네스, 실행 기록 | `.data/projects/<프로젝트>/harness_state/` |
| handoff 작업공간 (`build`) | `.data/projects/<프로젝트>/workspace/` |
| 폴더 등록 | `~/.pi/agent/pi-handoff.json`: 프로젝트마다 `paths`, `harnesses`, `state`, `memory{url, scope}` |

이전 버전(프로젝트마다 rag_db Docker 서버)에서 옮길 때: `.data/projects/<프로젝트>/harnesses/`는 그대로 쓴다. 에피소드는 agentmem으로 수집하고(`agentmem update`), 남은 `pi-handoff-rag-*` 컨테이너는 `docker rm -f`로 지운다. 폴더 등록은 `run.py`를 한 번 실행하면 새 형식으로 바뀐다.

## pi

- 모델 목록: `config/models.json`(ChatGPT 계정 모델)을 `install`이 `~/.pi/agent/models.json`으로 복사한다.
- 로그인: pi 안에서 `/login`. 정보는 `~/.pi/agent/auth.json`.
