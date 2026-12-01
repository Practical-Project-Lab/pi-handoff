# 아키텍처

Agent, 프로젝트 rag 서버, 로컬 저장소가 연결되는 구조다. **Agent**는 pi, pi-handoff 확장, 모델(openai-codex)을 하나로 본 것이다. 통합 플러그인이 하네스·문서·Spec 기능을 함께 제공한다. 지시 처리 흐름은 [pipeline.md](pipeline.md), 통합 사용법은 [integration.md](integration.md), 서버 구현 상태는 [rag-server.md](rag-server.md).

## 1. 구성

```mermaid
flowchart TB
    U(["사용자"])
    AG["Agent<br/>pi + 통합 pi-handoff + codex<br/>하네스 · 문서 · Spec"]
    L[("로컬 저장소<br/>~/.pi/agent/<br/>pi-handoff/")]
    RAG["rag 서버<br/>Docker · 프로젝트별<br/>MCP: harness.*<br/>REST: search · episodes"]
    DB[("episodes.db")]
    HD[("서버 쪽 하네스")]
    FILES[("프로젝트 파일<br/>코드 · spec/ · docs/handoff/")]

    U <-->|지시 · 선택 · 보고 diff| AG
    AG <-->|하네스 · 사용 횟수| L
    AG <-->|MCP · REST| RAG
    AG <-->|조회 · 승인 후 Spec 반영 · 문서 저장| FILES
    RAG --- DB
    RAG --- HD
```

| 구성 요소 | 하는 일 |
|---|---|
| Agent | 하네스 선택·적용, TODO와 도구 실행, Spec 조회·인용 검증·사람 승인, 코드 근거 문서 작성·검사·저장. 문서 Python 엔진은 Agent의 로컬 하위 프로세스이며 별도 모델을 부르지 않는다 |
| 로컬 저장소 | Agent가 작성하거나 고친 하네스와 사용 횟수. 10회 사용되면 rag 서버에 한 번 올린다 |
| rag 서버 | 프로젝트의 에피소드 DB와 서버 쪽 하네스. MCP로 하네스, REST로 에피소드를 준다 |
| 프로젝트 파일 | 팀 요구와 증거 기반 상태는 `spec/`, 문서·근거·검토 결과는 `docs/handoff/`, Spec 작업 재료는 `.spec_work/` |

## 2. Agent 안의 pi-handoff 코드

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
| `tools/` | 모델이 부르는 `handoff_harness`, `handoff_todo`, `handoff_episodes`, `handoff_details`, `handoff_ask` |
| `pipeline/` | 목록 합치기, 선택, 적용 검사, 종료 분류 |
| `run/` | handoff TODO, 시스템 프롬프트 문구 |
| `storage/` | rag 클라이언트, 로컬 저장소, 두 목록 합치기 |
| `ui/` | 보고 diff, 개발 모드 패널 |
| `document/` | 내장 문서 엔진의 도구·명령 등록 |
| `spec/` | 관련 Spec 주입, Pi 세션 수집, 제안 검증·승인·적용 |
| `modules/document/` | 팀 문서 Python 엔진·스키마·T3 자료·테스트 |
| `modules/spec/` | 팀 Spec 스크립트·템플릿·Pi 로그 어댑터·테스트 |

## 3. 실행 준비와 오프라인 시드

```mermaid
flowchart LR
    RP["run.py"] -->|컨테이너 실행| RAG["rag 서버"]
    RP -->|폴더 등록| REG[("pi-handoff.json")]
    RP -->|HANDOFF_* 환경 변수| AG["Agent"]

    J[["세션 JSONL"]] -->|run.py ingest| DB[("episodes.db")]
    DB -->|run.py build| HO["handoff 저장소"]
    HO -->|run.py publish| HD[("서버 쪽 하네스")]
```

오프라인 시드는 과거 세션으로 서버 쪽 하네스를 미리 만드는 경로다. 없어도 Agent는 동작한다(맞는 하네스가 없으면 Agent가 작성한다).

## 4. 지시 하나의 호출 순서

### 시작

```mermaid
sequenceDiagram
    autonumber
    actor U as 사용자
    participant A as Agent
    participant R as rag 서버
    participant L as 로컬

    U->>A: 지시
    A->>R: harness.list
    A->>L: 목록
    Note over A: 하네스 선택
    A->>R: harness.get
    Note over A: 적용 검사
    A->>U: 보고 diff
    U->>A: 진행
    Note over A: 규칙 · TODO로 시작
```

### 작업 중

```mermaid
sequenceDiagram
    actor U as 사용자
    participant A as Agent
    participant R as rag 서버

    loop 에이전트 루프
        alt 하네스 없음 (첫 호출)
            Note over A: 하네스 작성
            A->>U: 작성한 하네스 diff
        else 작업
            Note over A: 도구 실행 · 단계 기록
        else 진행
            Note over A: TODO 갱신
        else 과거 참고
            A->>R: /v1/search · /v1/episodes
        end
    end
```

### 종료

```mermaid
sequenceDiagram
    actor U as 사용자
    participant A as Agent
    participant R as rag 서버
    participant L as 로컬

    A->>R: harness.record_run
    opt 하네스가 바뀜
        A->>R: harness.runs
        Note over A: 재분류
    end
    A->>L: 저장 · 사용 +1
    opt 사용 10회
        A->>R: harness.publish
    end
    A->>U: 종료 출력
```

`harness.publish`, `harness.record_run`, `harness.runs`는 rag_db dev(PR #18 이후)에 구현돼 있다. 그 이전 rag_db 서버에서는 실패를 출력하고 계속한다.

문서의 선택적 agentmem 이력 API와 Spec의 SQLite 결정 조회는 하네스 RAG API와 다른 계약이다. 자동으로 같은 URL·DB에 연결하지 않는다. 문서·Spec의 기본 실행에는 외부 이력 서버가 필요 없다.
