# 아키텍처

pi(에이전트), pi-handoff 확장, 프로젝트 rag 서버, 로컬 저장소가 연결되는 구조다. 지시 하나의 단계별 흐름은 [pipeline.md](pipeline.md), 엔드포인트 구현 상태는 [rag-server.md](rag-server.md).

## 1. 구성

```mermaid
flowchart TB
    U(["사용자"])
    AG["pi 에이전트 (Mac)<br/>TUI · 에이전트 루프 · 기본 도구"]
    EXT["pi-handoff 확장<br/>pi 프로세스 안에서 실행"]
    M["모델<br/>openai-codex"]
    L[("로컬 저장소<br/>~/.pi/agent/pi-handoff/")]
    RAG["rag 서버 (Docker, 프로젝트마다 하나)<br/>MCP /mcp: harness.*<br/>REST /v1: search · episodes"]
    DB[("episodes.db")]
    HD[("서버 쪽 하네스")]

    U <-->|지시 · 선택| AG
    AG <-->|대화 · 도구 호출| M
    AG <-->|이벤트 · handoff_* 도구| EXT
    EXT -->|선택 · 검사 · 재분류| M
    EXT <-->|하네스 · 사용 횟수| L
    EXT <-->|MCP · REST| RAG
    RAG --- DB
    RAG --- HD
```

| 구성 요소 | 하는 일 |
|---|---|
| pi 에이전트 | 지시를 받아 모델과 대화하고 도구를 실행한다. 확장에 이벤트를 보낸다 |
| pi-handoff 확장 | 하네스를 골라 적용하고, 작업을 TODO로 따라가고, 끝나면 기록·분류한다 |
| 모델 | pi의 현재 모델. 확장도 선택, 지시 검사, 재분류에 같은 모델을 쓴다 |
| 로컬 저장소 | pi가 작성하거나 고친 하네스와 사용 횟수. 10회 사용되면 rag 서버에 한 번 올린다 |
| rag 서버 | 프로젝트의 에피소드 DB와 서버 쪽 하네스. MCP로 하네스, REST로 에피소드를 준다 |

## 2. 확장 내부

```mermaid
flowchart LR
    EV["pi 이벤트"] --> HOOKS["hooks/<br/>instruction · progress · end"]
    HOOKS --> UI["ui/<br/>report diff · dev 패널"]
    HOOKS --> RUN["run/<br/>todo · prompt"]
    HOOKS --> PIPE["pipeline/<br/>prepare · select · check · finalize"]
    CALL["handoff_* 호출"] --> TOOLS["tools/<br/>harness · todo · lookup · ask"]
    TOOLS --> PIPE
    PIPE --> ST["storage/<br/>rag · local · catalog"]
```

| 폴더 | 하는 일 |
|---|---|
| `hooks/` | `input`(하네스 준비), `before_agent_start`(시스템 프롬프트), `tool_call`·`tool_result`·`turn_end`(진행), `agent_end`(종료) |
| `tools/` | pi가 부르는 `handoff_harness`, `handoff_todo`, `handoff_episodes`, `handoff_details`, `handoff_ask` |
| `pipeline/` | 목록 합치기, 선택, 적용 검사, 종료 분류 |
| `run/` | handoff TODO, 시스템 프롬프트 문구 |
| `storage/` | rag 클라이언트, 로컬 저장소, 두 목록 합치기 |
| `ui/` | 보고 diff, 개발 모드 패널 |

## 3. 실행 준비와 오프라인 시드

```mermaid
flowchart LR
    RP["run.py"] -->|컨테이너 실행| RAG["rag 서버"]
    RP -->|폴더 등록| REG[("pi-handoff.json")]
    RP -->|HANDOFF_* 환경 변수| PI["pi"]

    J[["세션 JSONL"]] -->|run.py ingest| DB[("episodes.db")]
    DB -->|run.py build| HO["handoff 저장소"]
    HO -->|run.py publish| HD[("서버 쪽 하네스")]
```

오프라인 시드는 과거 세션으로 서버 쪽 하네스를 미리 만드는 경로다. 없어도 확장은 동작한다(맞는 하네스가 없으면 pi가 작성한다).

## 4. 지시 하나의 호출 순서

### 시작

```mermaid
sequenceDiagram
    autonumber
    actor U as 사용자
    participant P as pi
    participant E as 확장
    participant M as 모델
    participant R as rag 서버
    participant L as 로컬

    U->>P: 지시
    P->>E: input
    E->>R: harness.list
    E->>L: 목록
    E->>M: 하네스 선택
    E->>R: harness.get
    E->>M: 지시 검사
    E->>U: 보고 diff
    U->>E: 진행
    P->>E: before_agent_start
    E-->>P: 규칙 · TODO
```

### 작업 중

```mermaid
sequenceDiagram
    participant P as pi
    participant E as 확장
    participant M as 모델
    participant R as rag 서버

    loop 에이전트 루프
        P->>M: 대화
        M-->>P: 도구 호출
        alt 하네스 없음
            P->>E: handoff_harness create
        else 작업 도구
            P->>E: tool_call 기록
        else 진행
            P->>E: handoff_todo
        else 과거 참고
            P->>E: handoff_episodes
            E->>R: /v1/search
        end
    end
```

### 종료

```mermaid
sequenceDiagram
    actor U as 사용자
    participant E as 확장
    participant M as 모델
    participant R as rag 서버
    participant L as 로컬

    E->>R: harness.record_run
    opt 하네스가 바뀜
        E->>R: harness.runs
        E->>M: 재분류
    end
    E->>L: 저장 · 사용 +1
    opt 사용 10회
        E->>R: harness.publish
    end
    E->>U: 종료 출력
```

`harness.publish`, `harness.record_run`, `harness.runs`는 rag_db에 정의만 있고 서버에는 아직 없다. 실제 서버에서는 실패를 출력하고 계속한다.
