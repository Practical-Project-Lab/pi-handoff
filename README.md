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

필요한 것: Docker(또는 colima), Python 3, 옆 디렉터리에 `rag_db` `dev` 브랜치 클론(`RAG_DB_SRC`로 변경 가능). 하네스 생성(`build`, `publish`)과 `--scenario gir`에는 `handoff` 클론(`HANDOFF_SRC`)과 `uv`가 더 필요하다.

**프로젝트마다 rag 서버가 따로 있다.** 에피소드 DB와 하네스가 모두 프로젝트별로 나뉜다. 프로젝트 이름은 작업 디렉터리 이름이고, `--project`로 바꿀 수 있다.

```sh
cd ~/ColabProjects/discordbot && python3 <pi-handoff>/run.py   # discordbot 프로젝트의 rag 서버로 pi 실행
python3 run.py --scenario gir                                   # gir 프로젝트 + GIR 모양 저장소. 지시 예: 울산 seed 245로 학습 돌리고 결과 보고해
python3 run.py ingest --project discordbot <claude-code·omp 세션.jsonl>...   # 프로젝트 rag 서버에 세션 넣기
python3 run.py build --project discordbot                      # 그 세션으로 하네스 생성 후 서버에 올리기 (Codex, 수 분)
python3 run.py publish --project gir --workspace <handoff 작업공간>          # 이미 만든 handoff 작업공간을 올리기
python3 run.py projects                                        # 프로젝트, 서버 상태, 하네스 수
python3 run.py stop [--project discordbot]                     # rag 서버 정지 (데이터는 .data/projects/에 남음)
python3 run.py --dev                                           # 개발 모드로 pi 실행 (아래 "모드")
python3 run.py --shell                                         # pi 대신 같은 설정의 컨테이너 bash
python3 run.py --rebuild --scenario gir --auto-approve -- --mode json -p "지시"   # 이미지 재빌드, UI 없이 한 번
```

- **로그인:** 처음 한 번 pi 안에서 `/login`으로 ChatGPT(Codex)에 로그인한다. OAuth 콜백은 `127.0.0.1:1455`로 전달되고, 로그인 정보는 `~/.pi`(`PI_HOME`)에 남는다.
- **기본 모델:** `--provider openai-codex --model gpt-6-luna`. pi 0.73에 내장된 ChatGPT 모델 목록이 오래돼서, 처음 실행할 때 `models.json`을 `~/.pi/agent/`에 넣는다.
- **컨테이너:** 네트워크 `pi-handoff` 위에서 돈다.
  - `pi-handoff-rag-<프로젝트>`: rag_db 이미지다. 항상 켜져 있다(`--restart unless-stopped`).
    - 데이터는 `.data/projects/<프로젝트>/rag/episodes.db`, 하네스는 `.data/projects/<프로젝트>/harnesses/`(읽기 전용)에 있다.
    - 이 머신에서는 docker가 고른 `127.0.0.1` 포트로 접근한다(`docker port`).
  - `pi-handoff`: 실행마다 새로 띄우는 pi다. 그 프로젝트의 서버(`http://pi-handoff-rag-<프로젝트>:8765/mcp`)를 쓴다.
    - 작업 디렉터리를 같은 절대 경로로 마운트한다. colima를 쓰면 작업 디렉터리가 홈 아래에 있어야 한다.
    - git, ripgrep, fd, jq, python3, uv가 들어 있다.
    - uv가 받은 Python과 패키지, 프로젝트 venv는 docker 볼륨(`pi-handoff-uv`, `pi-handoff-cache`)에 둔다. venv 경로는 `UV_PROJECT_ENVIRONMENT`로 지정해서 작업 디렉터리에 Linux용 `.venv`를 만들지 않는다.
- **`build`:** 프로젝트 서버의 전체 세션으로 `handoff build`를 돌린다. 작업공간은 `.data/projects/<프로젝트>/workspace`다. 승인된 하네스를 `handoff.harness/v1`으로 내보내 서버 하네스 디렉터리에 둔다.
- **`--scenario gir`:**
  - `gir` 프로젝트에 하네스가 없으면 GIR omp 세션을 넣고, infolab에서 만든 GIR 하네스를 올린다.
  - `handoff`의 fixture로 GIR 모양 저장소(`.data/projects/gir/repo`)를 새로 만든다. 이 저장소의 `train.py`는 받은 `CUDA_VISIBLE_DEVICES`와 seed를 결과 JSON에 남긴다.

## 플러그인 설정 (환경 변수)

| 변수 | 기본값 | 뜻 |
|---|---|---|
| `HANDOFF_SERVER_URL` | `http://localhost:8765/mcp` (`run.py`는 프로젝트 서버) | 프로젝트 rag 서버 MCP 주소 |
| `HANDOFF_PROJECT_REPO` | 없음 | 여러 프로젝트가 한 서버를 쓸 때만: repo_id로 범위 지정 |
| `HANDOFF_PROJECT_PATH` | 없음 | 여러 프로젝트가 한 서버를 쓸 때만: 경로로 범위 지정 |
| `HANDOFF_AUTO_APPROVE` | 없음 | `1`이면 UI 없는 모드에서 실행 불가 핵심 단계가 있어도 시작 |
| `HANDOFF_MODE` | `user` | `dev`면 개발 모드 |

pi 안 명령: `/harness status | list | show | dev on | dev off | off | on`

## 모드

| | 사용자 모드 (기본) | 개발 모드 (`run.py --dev`, `HANDOFF_MODE=dev`, `/harness dev on`) |
|---|---|---|
| 하네스 적용 | 같음 | 같음 |
| 화면 | 상태줄에 적용된 하네스 이름만 | 편집기 위 패널에 단계별 기록과 절차 체크리스트 (UI가 없으면 stderr에 `[handoff-dev]` 줄) |

개발 모드에서 보여 주는 내용은 모두 확장 코드가 기계적으로 만든다. 모델에게 보고를 시키지 않고, 모델의 컨텍스트에도 들어가지 않는다.
- **지시마다 단계:**
  - ① `harness.list` 결과 수
  - ② 선택된 하네스와 선택 이유 (선택 자체는 pi 모델 호출 1번)
  - ③ `harness.get`: 버전, 단계 수, 활성 규칙 수
  - ④ 바이너리 확인 결과
  - ⑤ 시스템 프롬프트에 붙인 글자 수 (`/harness show`로 전문 확인)
  - ⑥ 실행 불가 핵심 단계에서 진행·중단 여부
  - 각 단계의 소요 시간
- **실행 중:** pi의 도구 호출마다 절차 단계로 분류해 하네스 절차를 ✓로 체크하고, 절차에 없는 단계는 따로 센다. 분류 규칙은 handoff가 하네스를 만들 때 쓰는 카탈로그(`abstraction.DEFAULT_STEPS`)와 같다(`extension/dev.ts`).
- **끝날 때:** 도구 호출 수, 수행하지 않은 핵심 단계, 하네스 밖 단계

예 (discordbot, "테스트 돌리고 결과만 알려줘. 코드는 고치지 마", `-p` 모드 stderr):
```
[handoff-dev] ① harness.list: 8개 (전역 1, 작업 7) · 15ms
[handoff-dev] ② 선택 (gpt-6-luna): 동작 검증·모니터링 — 코드를 수정하지 않고 테스트를 실행해 결과를 확인해 달라는 요청입니다. · 3293ms
[handoff-dev] ③ harness.get: 전역 v1 (단계 0, 규칙 2/2), 동작 검증·모니터링 v1 (단계 2, 규칙 4/4) · 10ms
[handoff-dev] ④ 환경 확인: 필요한 바이너리 없음 · 0ms
[handoff-dev] ⑤ 적용: 시스템 프롬프트에 1,450자 추가 (/harness show)
[handoff-dev] 도구 bash → 테스트 실행
[handoff-dev] 핵심 단계 미수행: 결과 확인
[handoff-dev] 하네스 밖 단계: 코드 읽기 ×3, 테스트 실행 ×1
```

docker로 직접 띄울 때는 `-e HANDOFF_MODE=dev`를 더한다.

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

### Mac 개발 세션 하네스 (프로젝트별)

GPU·LLM 실험이 아닌 이 Mac의 omp 개발 세션을 프로젝트별 rag 서버에 넣고, 프로젝트마다 따로 하네스를 만들었다(`run.py ingest` → `run.py build`).

| 프로젝트 | 세션 | 에피소드 | 하네스 |
|---|---|---:|---|
| `discordbot` | 대학원·인턴 공지 디스코드 봇 (Oracle 재시도 알림 포함) | 49 | 전역 + 7개 (기능 구현·변경, 오류 해결, 동작 검증·모니터링, 인프라·배포 …) |
| `spl` | Spring Boot 개발 원칙(AGENTS.md), Oracle Cloud·GitHub Actions 배포 | 20 | 전역 + 4개 (문서·설정 수정, 배포·릴리스 자동화 …) |
| `test` | omp 설정, Hermes·텔레그램 연동 | 16 | 전역 + 2개 |

- **프로젝트 분리:** 각 프로젝트의 규칙은 그 프로젝트 서버에만 있다. 예를 들어 Spring 원칙은 `spl`에만, 알림 형식 규칙은 `discordbot`에만 있다.
- **에피소드 부족:** `spl`과 `test`는 에피소드가 적어, 작업 종류가 1~2개뿐인 묶음은 하네스가 되지 못했다(최소 3개).
- **토큰 가리기:** 세션에 있던 토큰은 내보낼 때 가려진다(`<redacted>`).
- **확인:** discordbot 사본(`.data/discordbot-try`)에서 `--project discordbot`으로 "알림 메시지에 어떤 항목이 들어가는지 확인하고 테스트 돌려서 결과 알려줘. 코드는 고치지 마"를 시켰다.
  - discordbot 서버에서 전역과 `동작 검증·모니터링` 하네스가 선택됐다.
  - pi가 코드를 읽고 `uv run pytest`를 실행했다. 39개가 통과했고, 파일은 바뀌지 않았다.

타입 검사: `npm install && npm run check`.
