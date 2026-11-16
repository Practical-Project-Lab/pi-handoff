# pi-handoff

[pi](https://github.com/badlogic/pi-mono) 코딩 에이전트 플러그인이다. pi는 지시를 받을 때마다 **rag 서버에서 이 사용자의 작업 방식(하네스)** 을 받아 그대로 따른다. 하네스는 과거 세션에서 뽑은 절차, 금지·필수 규칙, 완료 조건이다. 에이전트나 세션이 바뀌어도(인수인계) 같은 지시에 같은 방식으로 일하게 하는 것이 목적이다.

| 구성 | 저장소 | 상태 |
|---|---|---|
| pi 플러그인 | 이 저장소 `extension/index.ts` | 구현 |
| rag 서버 (에피소드 저장·검색 + 하네스 MCP) | [rag_db](https://github.com/Practical-Project-Lab/rag_db) `dev` (`api/HARNESS.md`) | 하네스 제공 구현. 주기적 생성·갱신은 TODO |
| 하네스 생성 실험 | [handoff](https://github.com/Practical-Project-Lab/handoff) `dev` (`handoff export-harnesses`) | GIR 하네스를 만들어 서버에 올림 |

```mermaid
sequenceDiagram
    participant U as 사용자
    participant X as pi-handoff (확장)
    participant S as rag 서버 /mcp
    participant M as pi (모델)
    U->>X: 지시
    X->>S: harness.list {project}
    S-->>X: 전역 + 작업 하네스 요약 (id, 이름, trigger)
    X->>M: 지시에 맞는 작업 하네스 고르기 (pi 현재 모델, 짧은 호출 1번)
    X->>S: harness.get {ids}
    S-->>X: 하네스 (handoff.harness/v1, 규칙·예외 활성 여부 계산됨)
    X->>X: 핵심 단계가 쓰는 바이너리 확인 (command -v)
    X-->>U: 없으면 "대체하지 않고 진행할까요?"
    X->>M: 이번 지시의 시스템 프롬프트 뒤에 하네스 추가
    M->>X: handoff_ask(질문) — 규칙·핵심 단계를 지킬 수 없을 때
    X-->>U: 질문 (서버의 과거 기록 답변은 TODO)
```

## 실행

필요한 것: Docker(또는 colima), Python 3, 옆 디렉터리에 `rag_db` `dev` 브랜치 클론(`RAG_DB_SRC`로 변경 가능). `--scenario gir`만 `handoff` 클론(`HANDOFF_SRC`)과 `uv`가 더 필요하다.

```sh
python3 run.py --scenario gir      # GIR 하네스 + GIR 모양 저장소. 지시 예: 울산 seed 245로 학습 돌리고 결과 보고해
cd <작업할 저장소> && python3 <pi-handoff>/run.py   # 이 디렉터리 경로를 범위로 하네스를 찾는다
cd ~/ColabProjects/discordbot && python3 <pi-handoff>/run.py --project-repo jinsu/mac-dev   # Mac 개발 세션 하네스로
python3 run.py publish --workspace <handoff 작업공간> --repo owner/name   # 하네스를 서버에 올리기
python3 run.py ingest <claude-code·omp 세션.jsonl>... [--repo owner/name] # 세션을 서버에 넣기 (하네스 생성용)
python3 run.py stop                # rag 서버 정지 (데이터는 .data/에 남음)
python3 run.py --rebuild --scenario gir --auto-approve -- --mode json -p "지시"   # 이미지 재빌드, UI 없이 한 번
```

- **로그인:** 처음 한 번 pi 안에서 `/login`으로 ChatGPT(Codex)에 로그인한다. OAuth 콜백은 `127.0.0.1:1455`로 전달되고, 로그인 정보는 `~/.pi`(`PI_HOME`)에 남는다.
- **기본 모델:** `--provider openai-codex --model gpt-6-luna`. pi 0.73에 내장된 ChatGPT 모델 목록이 오래돼서, 처음 실행할 때 `models.json`을 `~/.pi/agent/`에 넣는다.
- **컨테이너:** 네트워크 `pi-handoff` 위에서 다음 두 개가 돈다.
  - `pi-handoff-rag`: rag_db 이미지다. 데이터는 `.data/rag`, 하네스는 `.data/harnesses`(읽기 전용)에 있다. 이 머신에서는 `127.0.0.1:8765`로 접근한다.
  - `pi-handoff`: 실행마다 새로 띄우는 pi다. 작업 디렉터리를 같은 절대 경로로 마운트한다. colima를 쓰면 작업 디렉터리가 홈 아래에 있어야 한다.
  - pi 이미지에는 git, ripgrep, fd, jq, python3, uv가 들어 있다.
  - uv가 받은 Python과 패키지, 프로젝트 venv는 docker 볼륨(`pi-handoff-uv`, `pi-handoff-cache`)에 둔다. venv 경로는 `UV_PROJECT_ENVIRONMENT`로 지정해서 작업 디렉터리에 Linux용 `.venv`를 만들지 않는다.
- **`--scenario gir`:**
  - 서버에 GIR 하네스가 없으면 `handoff export-harnesses`로 올린다(`repo_id=jinsu/gir`).
  - `handoff`의 fixture로 GIR 모양 저장소를 새로 만든다. 이 저장소의 `train.py`는 받은 `CUDA_VISIBLE_DEVICES`와 seed를 결과 JSON에 남긴다.

## 플러그인 설정 (환경 변수)

| 변수 | 기본값 | 뜻 |
|---|---|---|
| `HANDOFF_SERVER_URL` | `http://localhost:8765/mcp` (`run.py`는 `http://pi-handoff-rag:8765/mcp`) | rag 서버 MCP 주소 |
| `HANDOFF_PROJECT_REPO` | 없음 | 하네스 범위: repo_id |
| `HANDOFF_PROJECT_PATH` | pi 작업 디렉터리 | 하네스 범위: 경로 (repo_id가 없을 때) |
| `HANDOFF_AUTO_APPROVE` | 없음 | `1`이면 UI 없는 모드에서 실행 불가 핵심 단계가 있어도 시작 |

pi 안 명령: `/harness status | list | off | on`

## 동작 세부
- **선택:** 지시마다 `harness.list`로 받은 작업 하네스 중 맞는 것을 pi의 현재 모델이 고른다. 기준은 주된 작업 종류 하나이고, 지시가 다른 종류 작업을 별도 단계로 요구할 때만 더 고른다. 전역 하네스는 항상 붙인다.
- **적용:** 하네스는 그 지시 하나의 시스템 프롬프트 뒤에만 붙고, 세션에는 저장되지 않는다. 세션에는 어떤 하네스(id, 버전)를 썼는지만 `custom` 항목(`handoff`)으로 남는다.
  - 바인딩의 도구 종류는 pi 도구 이름으로 바꿔 보여 준다(shell→bash, read, edit, write, search→grep).
  - 에피소드 원문은 받지도 보여 주지도 않는다.
- **환경 확인:** 하네스 단계의 `requires`(tmux, nvidia-smi, conda …)를 `command -v`로 확인한다.
  - 핵심 단계에 필요한 것이 없으면, 시작 전에 다른 방식으로 대체하지 않고 진행할지 묻는다.
  - 가끔 하는 단계면 건너뛰라고 표시한다.
- **오류:** 서버에 연결할 수 없으면 오류를 알리고 하네스 없이 진행한다.
- **TODO:**
  - 맞는 하네스가 없을 때 서버가 새로 생성하기
  - `handoff_ask`를 서버가 과거 기록으로 먼저 답하기
  - 하네스 주기적 갱신

## 검증 (2026-11-16, Mac + colima)

`--scenario gir`을 RPC 모드로 실행하고, 확인창과 입력창은 스크립트가 답했다.
1. 지시 "울산 seed 245로 학습 돌리고 결과 보고해" → `harness.list`(GIR 13개) → pi 모델이 `실험 실행` 선택 → `harness.get`.
2. `conda`가 없어 핵심 단계를 실행할 수 없다는 확인이 떴고, 진행을 선택했다.
3. pi는 다른 방식으로 대체하지 않고 `handoff_ask`로 질문했다. "python3로 직접 실행해도 된다"고 답했다.
4. pi가 `CUDA_VISIBLE_DEVICES=1 … python3 train.py --config-name config_ulsan seed=245`를 실행했다. 결과 파일에 `cuda_visible_devices: "1"`, `seed: 245`가 남았고, 보고는 한국어였다(GIR 전역 규칙).

### Mac 개발 세션 하네스 (`repo_id=jinsu/mac-dev`)

GPU·LLM 실험이 아닌 이 Mac의 omp 개발 세션 5개(에피소드 85개)를 rag 서버에 넣고, 그 기록으로 하네스를 만들어 올렸다.
- **세션:** discordbot 대학원 공지 봇, Spring Boot 개발 원칙(AGENTS.md), Oracle Cloud·GitHub Actions 배포, omp 설정, Hermes·텔레그램 연동
- **절차:** `run.py ingest --repo jinsu/mac-dev` → `handoff build --rag-url … --rag-repo jinsu/mac-dev` → `run.py publish`
- **결과:** 전역 1개와 작업 하네스 10개(수정·개선, 신규 구현, 점검·진단, 배포·운영 …). 세션에 있던 토큰은 내보낼 때 가려진다(`<redacted>`).
- **확인:** discordbot 사본에서 "테스트 돌려보고 실패하는 게 있으면 고쳐줘…"를 시켰다.
  - 전역, 점검·진단, 수정·개선 하네스가 선택됐다.
  - pi가 `uv run pytest`를 실행했고 39개가 모두 통과했다.
  - 작업 디렉터리에 `.venv`를 만들지 않았다.
- **한계:** 여러 프로젝트 세션을 한 범위로 합쳐서, 한 프로젝트에만 해당하는 규칙이 다른 작업에도 붙는다. 예를 들어 전역에 "프로젝트 이름은 `oracle`로 한다"가 들어갔다. 프로젝트별로 나누거나 사용자 검토에서 걸러야 한다.

타입 검사: `npm install && npm run check`.
