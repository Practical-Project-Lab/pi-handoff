# pi-handoff

[pi](https://github.com/badlogic/pi-mono) 코딩 에이전트의 **하네스·문서·Spec 통합 플러그인**이다. 설치와 진입점은 하나이며, 팀의 문서 엔진과 Spec 절차도 이 저장소에 포함한다.

## 기능

| 기능 | 내용 |
|---|---|
| 문서 작성 | 코드·Spec·테스트·Git 근거를 수집하고 Agent가 작성한 한국어 문서를 검사·저장한다 (`/doc`, `document_*`) |
| Spec 조회·갱신 | 관련 요구·구현 상태를 조회하고, 사용자 발화 인용 검증과 사람 승인을 거친 수정안만 `spec/`에 반영한다 (`/spec`) |
| 하네스 선택 | 프로젝트 하네스 + 로컬 목록에서 지시에 맞는 하네스를 고른다 |
| 하네스 작성 | 맞는 하네스가 없으면 pi가 첫 도구 호출로 하네스(카테고리, 단계 제목, 규칙)를 작성한다 |
| 적용 검사 | 하네스를 이 환경과 이 지시에 그대로 적용할 수 있는지 확인하고, 수정된 하네스를 출력한다 |
| handoff TODO | 하네스 절차를 진행 목록으로 보여 주고, 단계마다 한 일(디테일)과 도구 호출을 기록한다 |
| 작업 종료 처리 | 디테일을 프로젝트 실행 기록에 남기고, 작업 중 바뀐 하네스를 다시 분류해 로컬에 저장한다 |
| 로컬 저장·업로드 | 에이전트가 만든 하네스는 로컬에 두고, 10회 사용되면 프로젝트 하네스로 올린다 |
| 개발 모드 | 모든 단계와 도구 호출 분류를 기계적으로 표시한다 |

자세한 설명은 [docs/](docs/README.md). 구성 요소가 연결되는 구조는 [docs/architecture.md](docs/architecture.md).

## 필요한 것

- Node.js 22 이상과 npm (pi 설치)
- Python 3.11 이상과 venv/pip (문서·Spec 엔진 및 `run.py`)
- 과거 에피소드 조회와 하네스 일괄 생성(`build`)에: [agentmem](https://github.com/Practical-Project-Lab/agentmem) 서버 (`agentmem serve`, 기본 `http://127.0.0.1:8765`). 없어도 하네스는 동작한다
- 하네스 일괄 생성(`build`, `publish`)과 `--scenario gir`에만: 옆 디렉터리의 [handoff](https://github.com/Practical-Project-Lab/handoff) `dev`와 `uv` (`HANDOFF_SRC`로 위치 변경)

Docker와 rag_db는 더 이상 필요 없다. 하네스는 파일로, 과거 에피소드는 agentmem으로 받는다([docs/storage.md](docs/storage.md)).

## 설치

```sh
git clone https://github.com/Practical-Project-Lab/pi-handoff.git
cd pi-handoff
python3 run.py install
```

`install`이 하는 일:
- pi 0.73.1을 `npm install -g @mariozechner/pi-coding-agent@0.73.1`로 설치한다(버전이 다를 때).
- 이 저장소의 `.venv`를 만들고 내장 `modules/document` Python 엔진을 설치한다. Spec도 같은 Python을 쓴다.
- `~/.pi/agent/extensions/pi-handoff`를 이 저장소의 `extension/`에 연결한다. 어느 폴더에서 `pi`를 켜도 확장이 로드된다.
- `config/models.json`을 `~/.pi/agent/models.json`으로 복사한다(없을 때만).

`document`와 `Spec` 저장소를 별도로 설치하거나 플러그인을 추가 로드하지 않는다. 팀원 플러그인을 이미 따로 로드했다면 중복 등록을 피하도록 그 로드를 제거하고 이 플러그인만 사용한다.

처음 한 번 pi 안에서 `/login`으로 로그인한다.

## 사용

```sh
cd <프로젝트 폴더>
python3 <pi-handoff>/run.py
```

- 그 폴더의 프로젝트로 pi를 연다. 프로젝트 이름(`--project`로 바꿈)은:
  - 이미 등록된 폴더(또는 그 하위)면 그 프로젝트. 단 그 안의 별도 git 저장소나 git 원격이 다른 저장소는 따로 본다.
  - git 원격이 있으면 `owner__repo` (같은 저장소의 다른 클론은 하네스를 공유).
  - 없으면 폴더 이름. 같은 이름의 다른 폴더가 이미 등록돼 있으면 경로 해시를 붙인다.
- 하네스는 `.data/projects/<프로젝트>/harnesses/`에서 읽는다. 과거 에피소드는 agentmem에서 받는다. agentmem 프로젝트는 git 원격(`owner/repo`)이나 프로젝트 이름과 **정확히 같은** 것만 자동으로 고르고, 없으면 과거 에피소드 조회 없이 진행한다. 다른 이름이면 `--memory-scope`로 지정한다.
- 한 번 실행한 폴더(와 그 하위 폴더)에서는 그냥 `pi`만 켜도 같은 프로젝트로 동작한다. 하위의 별도 git 저장소는 제외한다.

| 명령 | 하는 일 |
|---|---|
| `python3 run.py` | 현재 폴더의 프로젝트로 pi 실행 |
| `python3 run.py --dev` | 개발 모드로 실행 |
| `python3 run.py --auto-approve -- -p "지시"` | 확인 없이 한 번 실행 (`--` 뒤는 pi 인자) |
| `python3 run.py --scenario gir` | GIR 시험 프로젝트와 GIR 모양 저장소로 실행 |
| `python3 run.py --memory-url URL --memory-scope NAME` | agentmem 주소와 프로젝트 지정 |
| `python3 run.py build --project P` | agentmem에 있는 P의 세션으로 handoff가 하네스를 만들어 P의 하네스 폴더에 두기 |
| `python3 run.py publish --project P --workspace <dir>` | 이미 만든 handoff 작업공간의 하네스를 P의 하네스 폴더에 두기 |
| `python3 run.py projects` | 프로젝트, 하네스 수, agentmem, 연결된 폴더 |

세션 넣기는 agentmem이 한다(`agentmem update`, `agentmem watch`, 또는 agentmem의 pi 확장).

pi 안에서: `/harness status | list | show | approve auto | approve ask | dev on | dev off | off | on`

문서·Spec 사용법과 저장 위치, 승인 조건은 [docs/integration.md](docs/integration.md). `--auto-approve`는 **하네스 적용에만** 해당하며 Spec 수정 승인에는 적용되지 않는다.

- `/doc <기능 또는 파일>`: 코드 근거 수집 → Agent 문서 작성 → 검사·저장.
- `/spec`: 팀 요구사항 조회·동기화·상태 확인. 반영에는 별도 사람 승인이 필요하다.
- 등록되지 않은 프로젝트에서도 `pi`로 문서·Spec 기능을 쓸 수 있다. 하네스 RAG 연결은 `run.py`가 담당한다.

## 개발

```sh
python3 run.py install --dev
npm run check
npm test
DOCUMENT_TEST_PYTHON="$PWD/.venv/bin/python" node --test modules/document/adapters/pi/tests/*.test.mjs
.venv/bin/python -m pytest modules/spec/tests -q
```

코드 구조는 [docs/development.md](docs/development.md).
