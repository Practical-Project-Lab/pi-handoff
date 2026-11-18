# pi-handoff

[pi](https://github.com/badlogic/pi-mono) 코딩 에이전트 플러그인이다. pi는 지시를 받을 때마다 **이 사용자의 작업 방식(하네스)** 을 골라 그대로 따른다. 하네스는 그 작업 종류를 어떤 단계로, 어떤 순서로 하는지(절차)와 사용자가 정한 금지·필수 규칙, 완료 조건이다. 에이전트나 세션이 바뀌어도(인수인계) 같은 지시에 같은 방식으로 일하게 하는 것이 목적이다.

| 구성 | 저장소 | 상태 |
|---|---|---|
| pi 플러그인: 하네스 선택·작성·적용, 로컬 하네스 저장소, 작업 후 재분류 | 이 저장소 `extension/` | 구현 |
| rag 서버: 에피소드 저장·검색, 하네스 MCP | [rag_db](https://github.com/Practical-Project-Lab/rag_db) `dev` (`api/HARNESS.md`) | `harness.list`·`harness.get`·`/v1/search`·`/v1/episodes/{id}` 구현. `harness.publish`·`harness.record_run`·`harness.runs`와 요약의 `category`는 입출력 정의만 있고 미구현(목 서버로 검증) |
| 하네스 생성 실험 | [handoff](https://github.com/Practical-Project-Lab/handoff) `dev` (`handoff export-harnesses`) | 세션 기록으로 만든 하네스를 서버에 넣는 실험용 |

```mermaid
sequenceDiagram
    participant U as 사용자
    participant X as pi-handoff (확장)
    participant L as 로컬 하네스 저장소
    participant S as rag 서버
    participant M as pi (모델)
    U->>X: 지시
    X->>S: harness.list {project}
    X->>L: 로컬 목록
    X->>X: rag 목록.extend(로컬 목록)
    X->>M: 지시에 맞는 작업 하네스 고르기 (pi 현재 모델 1번)
    X->>S: harness.get {ids} (rag 쪽) / 로컬 파일 (로컬 쪽)
    opt 맞는 하네스가 없음
        X->>M: 시스템 프롬프트에 작성 지침 + 기존 하네스(참고)
        M->>X: handoff_harness create (첫 도구 호출, 카테고리 포함) — 그 전 다른 도구는 막힘
        X-->>U: 작성한 하네스 출력, 진행 확인
    end
    X->>X: 적용 검사 · 환경 (코드): pi 도구 종류, 기록된 명령의 프로그램 command -v, 기록된 경로
    X->>M: 적용 검사 · 지시 (pi 모델 1번): 맞지 않는 규칙·단계, 지시와 충돌하는 규칙
    X-->>U: 충돌하는 규칙마다 규칙/지시 중 선택
    X-->>U: 불러온 하네스 / 적용 검사 결과 / 수정된 하네스 출력 (기계적)
    U->>X: 진행 확인 (HANDOFF_AUTO_APPROVE면 생략)
    X->>X: 하네스 절차 → handoff TODO (화면에 진행 상태 표시)
    X->>M: 이번 지시의 시스템 프롬프트 뒤에 규칙 + TODO 추가
    M->>X: handoff_todo(start / done+detail / skip+이유 / add), handoff_harness revise — 진행하면서
    X->>X: 도구 호출마다 단계로 분류해 TODO 항목에 기록 (명령·파일 포함)
    X->>M: 열린 항목이 남은 채 끝내려 하면 리마인더 (최대 2번)
    M->>X: handoff_ask(질문) — 규칙·핵심 단계를 지킬 수 없을 때
    Note over X,S: 작업 종료
    X->>S: harness.record_run (이번 디테일)
    alt 단계 제목·규칙 그대로
        X->>L: 분류한 대로 (작성한 하네스는 그 카테고리에 저장)
    else 작업 중 바뀜
        X->>S: 같은 카테고리 하네스의 에피소드(/v1/episodes)·디테일(harness.runs)
        X->>M: 재분류 (pi 모델 1번): 영구 변경 / 이 상황만 / 다른 카테고리
        X->>L: 새 버전 / 같은 카테고리에 하나 더 / 새 카테고리
    end
    X->>L: 로컬 하네스 사용 +1
    X->>S: 사용 10회째면 harness.publish (한 번)
```

전체 처리 흐름(분기, 리마인더, 개발 모드 표시 포함): [docs/PIPELINE.md](docs/PIPELINE.md)


## 하네스: 카테고리, 제목, 규칙, 디테일

- **구조:** 카테고리(작업 종류, rag 에피소드 카테고리와 별개) 하나에 하네스가 여러 개 있을 수 있다(상황별). 하네스는 **단계 제목의 순서와 규칙**으로 유지된다. 각 단계에서 이번에 실제로 한 일(고친 파일, 실행한 명령, 결과)은 실행마다 달라서 하네스가 아니라 **디테일**로 rag 서버에 남는다(`harness.record_run`). 모델은 필요하면 `handoff_details`로 지난 디테일을 본다.
  - 예: 카테고리 "딥러닝 실험"의 하네스 "딥러닝 코드 수정 및 실험" = 프로젝트 폴더 확인 및 수정할 부분 확정 → 코드 수정 → 실험 → 결과 보고서 작성 + 규칙(GPU 0번 금지 …). "코드 수정"에서 어떤 파일을 고쳤는지는 디테일이다.
  - 형식은 `handoff.harness/v1`에 `category`(하네스)와 `kind`(단계: 그 제목이 어떤 단계 종류인지, `steps.ts` 카탈로그)를 더한 것이다. `category`가 없는 기존 하네스는 이름이 곧 카테고리다.
- **목록 (`extension/catalog.ts`):** 지시마다 rag 서버의 `harness.list` 결과에 로컬 저장소의 목록을 이어 붙인다(`list.extend`). 같은 id가 양쪽에 있으면(이미 올렸거나 새 버전을 둔 로컬 하네스) 로컬 것 하나만 남긴다. 서버가 목록을 준 뒤 지운 하네스는 `missing`으로 와서 빠진다. 서버에 연결할 수 없으면 로컬 목록만 쓴다. pi 모델은 카테고리로 묶인 목록에서 지시의 상황에 맞는 하네스를 고른다.
- **작성 (`extension/author.ts`):** 고른 하네스가 없으면 omp의 todo처럼 **pi가 직접** 하네스를 쓴다.
  - 시스템 프롬프트에 작성 지침, 단계 종류, 기존 카테고리와 기존 하네스(최대 20개, 단계 제목·규칙)를 넣는다.
  - pi의 첫 도구 호출이 `handoff_harness`(op `create`)여야 한다. 그 전에는 코드가 다른 도구 호출을 막는다(`handoff_episodes`, `handoff_details`, `handoff_ask`는 허용). 절차가 필요 없는 지시면 op `none`과 이유. 작성하지 않고 끝내려 하면 리마인더를 보낸다.
  - 이때 카테고리도 정한다: 기존 카테고리 이름, 또는 `new_category: true`와 새 이름. 코드가 확인한다(없는 기존 카테고리, 이미 있는 새 카테고리는 오류로 돌려보냄). 규칙은 적용 상황(`condition`)이 있어야 남는다.
  - 과거 에피소드는 필수가 아니다. pi가 필요하면 `handoff_episodes`(rag `/v1/search`, `/v1/episodes/{id}`)로 본다.
  - 작성한 하네스를 출력하고 진행 확인(설정에 따라 자동/선택)을 거친 뒤 TODO가 된다.
- **작업 중:** `handoff_todo done`에 그 단계의 detail을 적는다. 도구 호출은 단계 종류로 분류돼 해당 항목에 명령·파일이 쌓인다. 단계를 더하려면 `handoff_todo add`, 단계나 규칙 자체를 바꾸려면 `handoff_harness revise`. 이번에 어떤 단계를 건너뛴 것(`skip`)은 디테일이고 하네스 변경이 아니다.
- **작업 종료 (`extension/lifecycle.ts`):**
  - 쓴 작업 하네스마다 디테일을 `harness.record_run`으로 rag 서버에 보낸다.
  - 단계 제목·규칙이 그대로면 처음 분류한 대로 둔다. pi가 이번에 작성한 하네스는 그 카테고리로 로컬에 저장한다.
  - 작업 중에 바뀌었으면 다시 분류한다. 같은 카테고리 하네스들의 근거 에피소드(`/v1/episodes/{id}`)와 지난 디테일(`harness.runs`)을 보고 pi 모델이 정한다.
    - `update`: 그 카테고리 기존 하네스에 계속 적용될 영구 변경 → 같은 id의 다음 버전을 로컬에 저장(rag 하네스여도 로컬 새 버전이 목록에서 이긴다)
    - `variant`: 이번 같은 상황에서만 필요한 변경 → 같은 카테고리에 하네스를 하나 더
    - `new_category`: 이 카테고리의 일이 아님 → 새 카테고리에 저장 (이미 있는 이름이면 `variant`로)
  - 결과는 기계적으로 출력된다("handoff 작업 종료").
- **로컬 저장소 (`extension/store.ts`):** `~/.pi/agent/pi-handoff/projects/<프로젝트>/harnesses/<id>.json`(`handoff.harness/v1` 그대로)과 `usage.json`(사용 횟수, 올린 시각).
- **rag 서버에 올리기:** 로컬 하네스를 쓴 작업이 끝날 때마다 사용 횟수를 1 올린다. 10회가 되면 `harness.publish`로 한 번 올린다. 서버는 올라온 하네스를 언제든 지울 수 있다. 지운 뒤에는 다시 올리지 않고(지우는 건 서버의 결정) 로컬 사본을 계속 쓴다. 올리다 실패하면 다음 사용 때 다시 시도한다.
- **규칙과 지시의 충돌:** 적용 검사에서 규칙이 생긴 상황과 같은데 이번 지시가 그 규칙과 반대로 하라고 명시한 규칙은 "충돌"로 따로 잡는다. UI가 있으면 규칙마다 "이번 지시를 따른다 / 규칙을 따른다"를 묻고(창을 닫으면 규칙 유지), UI가 없으면 최신 지시를 따른다. 결정은 출력에 남는다.

테스트(목 rag 서버, 모델 호출 없음): `npm test`

## 실행

필요한 것: Node(npm), Python 3, Docker(또는 colima, rag 서버용), 옆 디렉터리에 `rag_db` `dev` 브랜치 클론(`RAG_DB_SRC`로 변경 가능). 하네스 생성(`build`, `publish`)과 `--scenario gir`에는 `handoff` 클론(`HANDOFF_SRC`)과 `uv`가 더 필요하다.

pi는 이 머신에 직접 설치해서 돌리고, Docker에는 프로젝트별 rag 서버만 띄운다. **프로젝트마다 rag 서버가 따로 있다.** 에피소드 DB와 하네스가 모두 프로젝트별로 나뉜다. 프로젝트 이름은 작업 디렉터리 이름이고, `--project`로 바꿀 수 있다.

```sh
python3 run.py install                                         # 처음 한 번: pi 0.73.1 설치(npm -g) + 이 확장을 pi에 연결
cd ~/ColabProjects/discordbot && python3 <pi-handoff>/run.py   # discordbot 프로젝트의 rag 서버로 pi 실행
cd ~/ColabProjects/discordbot && pi                            # 위를 한 번 한 폴더에서는 그냥 pi도 같은 서버를 쓴다
python3 run.py --scenario gir                                   # gir 프로젝트 + GIR 모양 저장소. 지시 예: 울산 seed 245로 학습 돌리고 결과 보고해
python3 run.py ingest --project discordbot <claude-code·omp 세션.jsonl>...   # 프로젝트 rag 서버에 세션 넣기
python3 run.py build --project discordbot                      # 그 세션으로 하네스 생성 후 서버에 올리기 (Codex, 수 분)
python3 run.py publish --project gir --workspace <handoff 작업공간>          # 이미 만든 handoff 작업공간을 올리기
python3 run.py projects                                        # 프로젝트, 서버 상태, 하네스 수, 주소, 연결된 폴더
python3 run.py stop [--project discordbot]                     # rag 서버 정지 (데이터는 .data/projects/에 남음)
python3 run.py --dev                                           # 개발 모드로 pi 실행 (아래 "모드")
python3 run.py --rebuild --scenario gir --auto-approve -- --mode json -p "지시"   # rag 서버 이미지 재빌드, UI 없이 한 번
```

- **pi:** `run.py install`이 `@mariozechner/pi-coding-agent@0.73.1`을 `npm install -g`로 설치하고, `~/.pi/agent/extensions/pi-handoff`를 이 저장소의 `extension/`에 심볼릭 링크로 연결한다. 그래서 어느 폴더에서 `pi`를 켜도 확장이 로드되고, 확장 코드를 고치면 다음 pi 실행에 바로 반영된다. pi 설정 위치는 pi 규칙대로 `PI_CODING_AGENT_DIR`(기본 `~/.pi/agent`)이다.
- **로그인:** 처음 한 번 pi 안에서 `/login`으로 ChatGPT(Codex)에 로그인한다. 로그인 정보는 `~/.pi/agent/auth.json`에 남는다.
- **기본 모델:** `run.py`는 `--provider openai-codex --model gpt-6-luna`로 켠다. pi 0.73에 내장된 ChatGPT 모델 목록이 오래돼서 `install`이 `models.json`을 `~/.pi/agent/`에 넣는다.
- **어느 서버를 쓰나:** `run.py`는 `HANDOFF_SERVER_URL`을 그 프로젝트 서버로 넣어 pi를 켜고, 그 폴더를 `~/.pi/agent/pi-handoff.json`에 기록한다. 그냥 `pi`를 켜면 확장이 이 기록에서 현재 폴더(또는 그 상위 폴더)의 서버를 찾는다. 기록에 없는 폴더에서는 하네스 없이 진행하고 그렇다고 알린다.
- **rag 서버 컨테이너** `pi-handoff-rag-<프로젝트>`: rag_db 이미지다. 항상 켜져 있다(`--restart unless-stopped`).
  - 데이터는 `.data/projects/<프로젝트>/rag/episodes.db`, 하네스는 `.data/projects/<프로젝트>/harnesses/`(읽기 전용)에 있다.
  - 이 머신에서는 프로젝트마다 고정된 `127.0.0.1` 포트(`.data/projects/<프로젝트>/port`)로 접근한다. 그래서 기록된 주소가 재시작 뒤에도 유효하다.
- **`build`:** 프로젝트 서버의 전체 세션으로 `handoff build`를 돌린다. 작업공간은 `.data/projects/<프로젝트>/workspace`다. 승인된 하네스를 `handoff.harness/v1`으로 내보내 서버 하네스 디렉터리에 둔다.
- **`--scenario gir`:**
  - `gir` 프로젝트에 하네스가 없으면 GIR omp 세션을 넣고, infolab에서 만든 GIR 하네스를 올린다.
  - `handoff`의 fixture로 GIR 모양 저장소(`.data/projects/gir/repo`)를 새로 만든다. 이 저장소의 `train.py`는 받은 `CUDA_VISIBLE_DEVICES`와 seed를 결과 JSON에 남긴다.

## 플러그인 설정 (환경 변수)

| 변수 | 기본값 | 뜻 |
|---|---|---|
| `HANDOFF_SERVER_URL` | 없음 (`run.py`가 프로젝트 서버로 넣음) | 프로젝트 rag 서버 MCP 주소. 없으면 `~/.pi/agent/pi-handoff.json`에서 현재 폴더의 서버를 찾는다 |
| `HANDOFF_PROJECT` | 없음 (`run.py`가 넣음, 없으면 등록된 폴더의 프로젝트) | 프로젝트 이름. 로컬 하네스 위치 `~/.pi/agent/pi-handoff/projects/<프로젝트>/harnesses/` |
| `HANDOFF_PROJECT_REPO` | 없음 | 여러 프로젝트가 한 서버를 쓸 때만: repo_id로 범위 지정 |
| `HANDOFF_PROJECT_PATH` | 없음 | 여러 프로젝트가 한 서버를 쓸 때만: 경로로 범위 지정 |
| `HANDOFF_AUTO_APPROVE` | 없음 | `1`이면 적용 검사를 거친 하네스를 묻지 않고 적용. 없으면 사용자에게 묻고, UI가 없으면(`pi -p`) 작업 하네스가 있을 때 시작하지 않는다 |
| `HANDOFF_MODE` | `user` | `dev`면 개발 모드 |

pi 안 명령: `/harness status | list | show | approve auto | approve ask | dev on | dev off | off | on`

## 적용 검사

`harness.get` 다음, TODO와 시스템 프롬프트를 만들기 전에 받은 하네스를 이번 지시에 그대로 적용할 수 있는지 확인한다(`extension/check.ts`). 결과는 이번 지시에만 쓰는 "수정된 하네스"이고, 서버의 하네스는 바뀌지 않는다.

1. **환경 (코드, 모델 없음):** 작업 하네스의 단계마다 다음을 확인한다.
   - 도구 종류: 기록된 바인딩의 도구가 pi에 있는가 (shell, read, edit, write, search, ask_user). 예: delegate(하위 에이전트)는 pi에 없다.
   - 프로그램: 기록된 명령이 실행하는 모든 프로그램과 서버의 `requires`를 `command -v`로 확인한다. 명령은 따옴표를 고려해 `;` `|` `&&` `$(` 단위로 나누고 heredoc 본문은 뺀다. 예: `launchctl …`(macOS 전용)은 Linux 컨테이너에 없다.
   - 경로: 기록된 파일(read, edit)이나 폴더(write)가 지금 작업 폴더에 있는가.

   도구나 프로그램이 없으면 가끔 하는 단계는 제외하고, 핵심 단계는 남겨서 대체하지 말고 `handoff_ask`로 물으라고 표시한다. 경로가 없는 것은 참고로만 적는다.
2. **지시 (pi 현재 모델 1번):** 규칙이 생긴 상황과 이번 지시의 상황이 다른 규칙, 이번 지시가 금지했거나 명백히 필요 없는 단계를 제외한다. 확실하지 않으면 제외하지 않는다. 호출이 실패하면 아무것도 제외하지 않고 실패를 표시한다.
3. **출력과 진행 (코드):** 불러온 하네스, 적용 검사 결과(제외 이유 포함), 수정된 하네스를 출력한다. UI에서는 알림, UI가 없으면 stderr의 `[handoff]` 줄이다. 그다음 작업 하네스가 있으면 진행 여부를 정한다.
   - `HANDOFF_AUTO_APPROVE=1` (`run.py --auto-approve`, `/harness approve auto`): 그대로 진행
   - 아니면 선택창: 수정된 하네스로 진행 / 하네스 없이 진행 / 시작하지 않음. UI가 없으면 시작하지 않는다.

제외된 단계는 TODO에 건너뜀(이유: `적용 검사 …`)으로 들어가고, 제외된 규칙은 시스템 프롬프트에 넣지 않는다. 세션의 `handoff` 항목에 제외한 규칙·단계와 기록대로 못 하는 핵심 단계가 남는다.

예 (discordbot, "테스트 돌려서 결과만 알려줘. 코드는 고치지 마", Linux 컨테이너에서 돌리던 때. Mac에서는 `launchctl ✓`):
```
── 적용 검사
  환경: 프로그램 date ✓, launchctl ✗, id ✓, grep ✓, head ✓, cut ✓, tail ✓
  S1 하위 에이전트 위임: pi에 delegate 도구 없음 → 제외
  S2 [핵심] 결과 확인: launchctl 없음 → 핵심 단계라 남기고 대체하지 않음 (handoff_ask)
  지시: 규칙 3개, 단계 0개 제외
  R2 필수: 재시도 간격의 기본값을 평균 20분으로 설정하고, … → 제외: 이번 지시는 재시도 요청 간격을 설정하라는 내용이 아니다.
── 수정된 하네스 (이번 지시에 적용)
[전역] 전역 v1
  R1 필수: 할당 받으면 인평방에 보내지 말고 사용자에게 DM으로 보낸다.
[작업] 동작 검증·모니터링 v1
  S2 [핵심] 결과 확인 ⚠ launchctl 없음
  R3 금지: 전공에 컴퓨터/인공지능/ai라는 단어가 없으면 트래킹하지 않는다.
  R5 필수: 알림에는 이름, 파트, 인원만 보낸다.
```
이어서 "수정된 하네스로 진행"을 고르면, pi는 launchctl 대신 다른 방식을 쓰기 전에 `handoff_ask`로 물었다.

## handoff TODO

omp의 `todo`, Codex의 `update_plan`, Claude Code의 `TodoWrite`처럼 진행 순서를 목록으로 보여 주고 갱신한다(`extension/todo.ts`). 차이는 **목록을 모델이 쓰지 않는다**는 점이다. 고른 작업 하네스의 절차(`procedure`)를 확장이 그대로 목록으로 만든다.

- **만들기:** 작업 하네스의 단계마다 항목 하나(id는 적용 검사의 S 번호, pi가 작성한 하네스는 이어지는 번호). 단계 제목, 능력, 핵심/가끔, 과거 지지도, 과거 명령 예, 기록대로 못 하는 이유가 들어간다. 적용 검사에서 제외된 단계는 건너뜀으로 시작한다. 전역 하네스는 규칙만 있어 항목이 없다.
- **모델에게:** 시스템 프롬프트에 규칙·완료 조건과 함께 id 붙은 목록으로 들어간다. pi는 `handoff_todo`로 갱신한다.
  - `start`: 시작한 단계
  - `done`: 끝난 단계. `detail`에 이번에 그 단계에서 실제로 한 일(작업 종료 후 rag 서버의 디테일로 남음)
  - `skip`: 이번 지시에 해당하지 않는 단계. 이유가 필수다
  - `add`: 목록에 없는데 이번 지시에 필요한 단계
  - `view`: 현재 목록
- **기계적 기록:** pi의 도구 호출마다 절차 단계로 분류해(`steps.ts` `classify`, handoff `abstraction.DEFAULT_STEPS`와 같은 규칙) 해당 항목에 횟수를 더한다. 모델이 done이라고 한 단계가 실제로 실행됐는지 볼 수 있다. 어느 항목에도 없는 단계는 "절차 밖"으로 센다.
- **리마인더:** omp와 같은 방식이다.
  - 작업 중: `handoff_todo` 갱신 없이 도구 호출이 12번 쌓이고 열린 항목이 있으면, 그 도구 결과 뒤에 갱신하라는 알림을 붙인다. 갱신 한 번당 최대 2번.
  - 끝내기 전: 마지막 응답(도구 호출 없음)에서 열린 항목이 남아 있으면 follow-up 메시지로 같은 실행을 이어 간다. 지시 하나에 최대 2번. 응답이 질문으로 끝나면(사용자 답을 기다림) 보내지 않는다. `pi -p`에서도 동작한다.
- **세션 기록:** 실행이 끝날 때마다 항목 상태(`status`, `reason`, `runs`)를 `custom` 항목 `handoff-todo`로 남긴다.

## 모드

| | 사용자 모드 (기본) | 개발 모드 (`run.py --dev`, `HANDOFF_MODE=dev`, `/harness dev on`) |
|---|---|---|
| 하네스 적용, handoff TODO | 같음 | 같음 |
| 화면 | 상태줄에 하네스 이름, 편집기 위에 handoff TODO 목록 | 편집기 위 패널에 단계별 기록, 도구 호출별 단계 분류, TODO(단계별 도구 호출 수 포함), 종료 요약 (UI가 없으면 stderr에 `[handoff-dev]` 줄) |

개발 모드에서 보여 주는 내용은 모두 확장 코드가 기계적으로 만든다. 모델에게 보고를 시키지 않고, 모델의 컨텍스트에도 들어가지 않는다.
- **지시마다 단계:**
  - ① `harness.list` 결과 수
  - ② 선택된 하네스와 선택 이유 (선택 자체는 pi 모델 호출 1번)
  - ③ `harness.get`: 버전, 단계 수, 활성 규칙 수
  - ④ 적용 검사: 환경(프로그램별 ✓/✗, 기록대로 못 하는 단계), 지시(제외한 규칙·단계 수)
  - ②′ 맞는 하네스가 없을 때: pi가 작성할 차례, 참고 하네스 수. pi가 작성하면 카테고리(기존/새)와 진행 확인
  - ⑤ 진행 확인: 자동 / 사용자 선택 / UI 없음, 결과
  - ⑥ handoff TODO 항목 수와 건너뜀 수
  - ⑦ 시스템 프롬프트에 붙인 글자 수 (`/harness show`로 전문 확인)
  - ⑧ 작업 종료: 디테일 저장, 분류 유지 / 재분류 결과, 사용 횟수, 올리기
  - 각 단계의 소요 시간, 리마인더 발송, 작성 전에 막은 도구 호출
- **실행 중:** 도구 호출과 분류된 단계, `handoff_todo` 갱신
- **끝날 때:** 도구 호출 수, 끝나지 않은 핵심 단계, 건너뛴 단계와 이유, done인데 그 단계 도구 호출이 없는 항목, detail 없이 done한 항목, 하네스 밖 단계

예 (`--scenario gir`, "울산 seed 245로 학습 돌리고 결과 보고해", `--auto-approve`, `-p` 모드 stderr, conda·GPU 없는 환경):
```
[handoff-dev] ② 선택 (gpt-6-luna): 실험 실행 — 울산 데이터로 seed 245 학습을 실행하는 실험 요청이다. … · 3480ms
[handoff-dev] ③ harness.get: 전역 v1 (단계 0, 규칙 1/1), 실험 실행 v4 (단계 8, 규칙 2/2) · 13ms
[handoff-dev] ④ 적용 검사 · 환경: 프로그램 nvidia-smi ✗, conda ✗, grep ✓, tail ✓, jq ✓, git ✓ / 기록대로 못 하는 단계 S3 GPU 확인, S4 학습 실행, S5 테스트 실행 · 11ms
[handoff-dev] ④ 적용 검사 · 지시 (gpt-6-luna): 규칙 0개, 단계 3개 제외 · 7028ms
[handoff-dev] ⑤ 진행 확인: 수정된 하네스로 진행 · 자동 (HANDOFF_AUTO_APPROVE)
[handoff-dev] ⑥ TODO: 8개 (건너뜀 5) → handoff TODO
[handoff-dev] ⑦ 적용: 시스템 프롬프트에 2,623자 추가 (/harness show)
[handoff-dev] 핵심 단계 미완료: 4. 학습 실행, 7. 결과 확인
```

`run.py` 없이 켤 때는 `HANDOFF_MODE=dev pi`.

## 동작 세부
- **선택:** 지시마다 `harness.list`로 받은 작업 하네스 중 맞는 것을 pi의 현재 모델이 고른다. 기준은 주된 작업 종류 하나이고, 지시가 다른 종류 작업을 별도 단계로 요구할 때만 더 고른다. 전역 하네스는 항상 붙인다.
- **적용:** 규칙·완료 조건과 handoff TODO는 그 지시 하나의 시스템 프롬프트 뒤에만 붙고, 세션에는 저장되지 않는다. 세션에는 어떤 하네스(id, 버전)를 썼는지(`handoff`)와 TODO 상태(`handoff-todo`)만 `custom` 항목으로 남는다.
  - 바인딩의 도구 종류는 pi 도구 이름으로 바꿔 보여 준다(shell→bash, read, edit, write, search→grep).
  - 에피소드 원문은 받지도 보여 주지도 않는다.
- **적용 검사:** 위 "적용 검사" 절. 환경(도구·프로그램·경로)과 지시(규칙·단계)를 확인하고 수정된 하네스를 출력한 뒤 진행 여부를 정한다.
- **오류:** 서버에 연결할 수 없으면 오류를 알리고 하네스 없이 진행한다.
- **TODO:**
  - 맞는 하네스가 없을 때 서버가 새로 생성하기
  - `handoff_ask`를 서버가 과거 기록으로 먼저 답하기
  - 하네스 주기적 갱신

## 검증 (2026-11-16, Mac + colima, pi는 당시 Docker 컨테이너)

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
