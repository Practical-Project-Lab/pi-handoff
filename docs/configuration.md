# 설정과 실행

## 환경 변수

| 변수 | 기본값 | 뜻 |
|---|---|---|
| `HANDOFF_SERVER_URL` | 없음 (`run.py`가 넣음) | 프로젝트 rag 서버의 MCP 주소(`…/mcp`). 없으면 등록된 폴더에서 찾는다 |
| `HANDOFF_PROJECT` | 없음 (`run.py`가 넣음) | 프로젝트 이름. 없으면 등록된 폴더의 프로젝트 |
| `HANDOFF_PROJECT_REPO` | 없음 | 여러 프로젝트가 한 서버를 쓸 때: `harness.list` 범위를 repo_id로 |
| `HANDOFF_PROJECT_PATH` | 없음 | 여러 프로젝트가 한 서버를 쓸 때: `harness.list` 범위를 경로로 |
| `HANDOFF_AUTO_APPROVE` | 없음 | `1`이면 진행 확인 없이 하네스 적용. 없으면 묻고, UI가 없으면 시작하지 않는다 |
| `HANDOFF_MODE` | `user` | `dev`면 개발 모드 |
| `PI_CODING_AGENT_DIR` | `~/.pi/agent` | pi 설정 위치 (pi 규칙). 확장 연결, 폴더 등록, 로컬 저장소가 여기 있다 |
| `RAG_DB_SRC` | `../rag_db` | `run.py`: rag 서버 이미지를 빌드할 소스 |
| `HANDOFF_SRC` | `../handoff` | `run.py`: `build`, `publish`, `--scenario gir`에 쓰는 handoff 저장소 |
| `DOCUMENT_AGENT_PYTHON` | 통합 저장소 `.venv/bin/python` (Windows: `.venv/Scripts/python.exe`) | 내장 문서 패키지를 설치한 Python |
| `SPEC_PYTHON` | 위와 같은 `.venv` Python | 내장 Spec 스크립트를 실행할 Python |
| `DOCUMENT_AGENTMEM_URL`, `DOCUMENT_MEMORY_SCOPE`, `DOCUMENT_REPO_ID` | 없음 | 문서용 선택적 agentmem 이력. 세 값을 명시하며 하네스 RAG URL로 자동 연결하지 않음. scope는 agentmem 프로젝트 이름(`memory_status.projects`)이며 없는 이름이면 `AGENTMEM_SCOPE_UNKNOWN` |
| `SPEC_DB_BACKEND`, `SPEC_DB_URL`, `SPEC_DB_PATH`, `SPEC_DB_SCOPE` | `none`, 없음, 없음, 없음 | Spec 과거 결정. `agentmem`: agentmem MCP `memory_ask`(`SPEC_DB_URL`, 서버 LLM 필요, 확실한 결정만·없으면 비움). `sqlite`: 결정 DB 직접 읽기(`SPEC_DB_PATH`), 검증 안 된 키워드 후보 |

## 프로젝트와 rag 서버

- 프로젝트마다 rag 서버가 하나다. 에피소드 DB와 서버 쪽 하네스가 프로젝트별로 나뉜다.
- 프로젝트 이름은 작업 폴더 이름이고, `run.py --project`로 바꾼다.
- 확장이 프로젝트를 찾는 순서:
  1. `HANDOFF_SERVER_URL`과 `HANDOFF_PROJECT` (`run.py`가 넣는다)
  2. `~/.pi/agent/pi-handoff.json`에 등록된 폴더 중 현재 폴더를 포함하는 가장 깊은 것 (`run.py`가 실행할 때 등록한다)
  3. 둘 다 없으면 하네스 없이 진행하고 그렇다고 알린다.

## `run.py`

표준 라이브러리만 쓰는 실행 도구다.

| 명령 | 하는 일 |
|---|---|
| `install [--dev]` | pi 0.73.1 설치, 문서 엔진용 `.venv` 설치, 통합 확장 한 개 연결, `config/models.json` 복사. `--dev`는 TS·Python 테스트 의존성도 설치 |
| (없음) | 프로젝트 rag 서버를 띄우고 폴더를 등록한 뒤 pi 실행. 기본 모델 `--provider openai-codex --model gpt-6-luna` |
| `ingest --project P <파일>...` | claude-code·omp 세션 JSONL을 P의 에피소드 DB에 넣기 |
| `build --project P` | P의 전체 세션으로 handoff가 하네스를 만들어 서버 하네스 디렉터리에 두기 |
| `publish --project P --workspace <dir>` | handoff 작업공간의 승인된 하네스를 서버 하네스 디렉터리에 두기 |
| `projects` | 프로젝트, 서버 상태, 하네스 수, 주소, 연결된 폴더 |
| `stop [--project P]` | rag 서버 컨테이너 정지 |

실행 옵션:

| 옵션 | 뜻 |
|---|---|
| `--project P` | 프로젝트 이름 |
| `--workdir DIR` | pi가 작업할 폴더 |
| `--scenario gir` | `gir` 프로젝트(GIR 세션과 하네스)와 새로 만든 GIR 모양 저장소 |
| `--dev` | 개발 모드 |
| `--auto-approve` | 진행 확인 없이 적용 |
| `--rebuild` | rag 서버 이미지 다시 빌드 |
| `-- <pi 인자>` | `--` 뒤는 pi에 그대로 (예: `-- --mode json -p "지시"`) |

## rag 서버 컨테이너

| 항목 | 값 |
|---|---|
| 이름 | `pi-handoff-rag-<프로젝트>` (`--restart unless-stopped`) |
| 이미지 | `pi-handoff-rag` (rag_db 소스로 빌드) |
| 주소 | `127.0.0.1:<프로젝트 고정 포트>` (`.data/projects/<프로젝트>/port`) |
| 데이터 | `.data/projects/<프로젝트>/rag/episodes.db` |
| 서버 쪽 하네스 | `.data/projects/<프로젝트>/harnesses/` (읽기 전용 마운트) |

## pi

- 모델 목록: `config/models.json`(ChatGPT 계정 모델)을 `install`이 `~/.pi/agent/models.json`으로 복사한다.
- 로그인: pi 안에서 `/login`. 정보는 `~/.pi/agent/auth.json`.
