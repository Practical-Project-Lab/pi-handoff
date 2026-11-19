# pi-handoff

[pi](https://github.com/badlogic/pi-mono) 코딩 에이전트 확장이다. 지시마다 그 작업 종류의 **하네스**(이 사용자가 그 일을 하는 단계 순서와 규칙)를 골라 pi가 그대로 따르게 한다. 맞는 하네스가 없으면 pi가 하네스를 작성하고, 작업이 끝나면 저장·분류한다.

## 기능

| 기능 | 내용 |
|---|---|
| 하네스 선택 | rag 서버 목록 + 로컬 목록에서 지시에 맞는 하네스를 고른다 |
| 하네스 작성 | 맞는 하네스가 없으면 pi가 첫 도구 호출로 하네스(카테고리, 단계 제목, 규칙)를 작성한다 |
| 적용 검사 | 하네스를 이 환경과 이 지시에 그대로 적용할 수 있는지 확인하고, 수정된 하네스를 출력한다 |
| handoff TODO | 하네스 절차를 진행 목록으로 보여 주고, 단계마다 한 일(디테일)과 도구 호출을 기록한다 |
| 작업 종료 처리 | 디테일을 rag 서버에 남기고, 작업 중 바뀐 하네스를 다시 분류해 로컬에 저장한다 |
| 로컬 저장·업로드 | 에이전트가 만든 하네스는 로컬에 두고, 10회 사용되면 rag 서버에 올린다 |
| 개발 모드 | 모든 단계와 도구 호출 분류를 기계적으로 표시한다 |

자세한 설명은 [docs/](docs/README.md). 구성 요소가 연결되는 구조는 [docs/architecture.md](docs/architecture.md).

## 필요한 것

- Node.js와 npm (pi 설치)
- Python 3 (`run.py`)
- Docker 또는 colima (프로젝트별 rag 서버)
- 옆 디렉터리에 [rag_db](https://github.com/Practical-Project-Lab/rag_db) `dev` 브랜치 (`RAG_DB_SRC`로 위치 변경)
- 하네스 일괄 생성(`build`, `publish`)과 `--scenario gir`에만: 옆 디렉터리의 [handoff](https://github.com/Practical-Project-Lab/handoff) `dev`와 `uv` (`HANDOFF_SRC`로 위치 변경)

## 설치

```sh
git clone https://github.com/Practical-Project-Lab/pi-handoff.git
cd pi-handoff
python3 run.py install
```

`install`이 하는 일:
- pi 0.73.1을 `npm install -g @mariozechner/pi-coding-agent@0.73.1`로 설치한다.
- `~/.pi/agent/extensions/pi-handoff`를 이 저장소의 `extension/`에 연결한다. 어느 폴더에서 `pi`를 켜도 확장이 로드된다.
- `config/models.json`을 `~/.pi/agent/models.json`으로 복사한다(없을 때만).

처음 한 번 pi 안에서 `/login`으로 로그인한다.

## 사용

```sh
cd <프로젝트 폴더>
python3 <pi-handoff>/run.py
```

- 그 폴더 이름의 프로젝트 rag 서버를 띄우고 pi를 연다. 프로젝트 이름은 `--project`로 바꾼다.
- 한 번 실행한 폴더(와 그 하위 폴더)에서는 그냥 `pi`만 켜도 같은 프로젝트로 동작한다.

| 명령 | 하는 일 |
|---|---|
| `python3 run.py` | 현재 폴더의 프로젝트로 pi 실행 |
| `python3 run.py --dev` | 개발 모드로 실행 |
| `python3 run.py --auto-approve -- -p "지시"` | 확인 없이 한 번 실행 (`--` 뒤는 pi 인자) |
| `python3 run.py --scenario gir` | GIR 시험 프로젝트와 GIR 모양 저장소로 실행 |
| `python3 run.py ingest --project P <세션.jsonl>...` | claude-code·omp 세션을 P의 rag 서버에 넣기 |
| `python3 run.py build --project P` | P의 세션으로 handoff가 하네스를 만들어 서버에 올리기 |
| `python3 run.py publish --project P --workspace <dir>` | 이미 만든 handoff 작업공간의 하네스를 서버에 올리기 |
| `python3 run.py projects` | 프로젝트, 서버 상태, 하네스 수, 주소, 연결된 폴더 |
| `python3 run.py stop [--project P]` | rag 서버 정지 (데이터는 남음) |
| `python3 run.py --rebuild` | rag 서버 이미지 다시 빌드 |

pi 안에서: `/harness status | list | show | approve auto | approve ask | dev on | dev off | off | on`

## 개발

```sh
npm install
npm run check   # 타입 검사
npm test        # 목 rag 서버로 하는 테스트 (모델 호출 없음)
```

코드 구조는 [docs/development.md](docs/development.md).
