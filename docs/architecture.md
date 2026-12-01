# 아키텍처

Agent, 프로젝트 하네스 폴더, agentmem, 로컬 저장소가 연결되는 구조다. **Agent**는 pi, pi-handoff 확장, 모델(openai-codex)을 하나로 본 것이다. 통합 플러그인이 하네스·문서·Spec 기능을 함께 제공한다. 지시 처리 흐름은 [pipeline.md](pipeline.md), 통합 사용법은 [integration.md](integration.md), 하네스 파일과 agentmem 조회는 [storage.md](storage.md).

## 1. 구성

```mermaid
flowchart TB
    U(["사용자"])
    AG["Agent<br/>pi + 통합 pi-handoff + codex<br/>하네스 · 문서 · Spec"]
    L[("로컬 저장소<br/>~/.pi/agent/<br/>pi-handoff/")]
    HD[("프로젝트 하네스<br/>.data/projects/&lt;p&gt;/<br/>harnesses · harness_state")]
    MEM["agentmem<br/>REST: search · episodes"]
    FILES[("프로젝트 파일<br/>코드 · spec/ · docs/handoff/")]

    U <-->|지시 · 선택 · 보고 diff| AG
    AG <-->|하네스 · 사용 횟수| L
    AG <-->|파일 읽기 · 올리기 · 실행 기록| HD
    AG -->|과거 에피소드| MEM
    AG <-->|조회 · 승인 후 Spec 반영 · 문서 저장| FILES
```

| 구성 요소 | 하는 일 |
|---|---|
| Agent | 하네스 선택·적용, TODO와 도구 실행, Spec 조회·인용 검증·사람 승인, 코드 근거 문서 작성·검사·저장. 문서 Python 엔진은 Agent의 로컬 하위 프로세스이며 별도 모델을 부르지 않는다 |
| 로컬 저장소 | Agent가 작성하거나 고친 하네스와 사용 횟수. 10회 사용되면 프로젝트 하네스로 한 번 올린다 |
| 프로젝트 하네스 | `run.py build`/`publish`가 쓴 하네스, 올린 하네스, 실행 기록. 확장이 파일로 직접 읽고 쓴다 |
| agentmem | 과거 에피소드(세션 수집·검색). 팀의 대화 기록 서버 하나를 같이 쓴다. 없어도 하네스는 동작한다 |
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
    PIPE --> ST["storage/<br/>harnesses · rag · local · catalog"]
```

| 폴더 | 하는 일 |
|---|---|
| `hooks/` | `input`(하네스 준비), `before_agent_start`(시스템 프롬프트), `tool_call`·`tool_result`·`turn_end`(진행), `agent_end`(종료) |
| `tools/` | 모델이 부르는 `handoff_harness`, `handoff_todo`, `handoff_episodes`, `handoff_details`, `handoff_ask` |
| `pipeline/` | 목록 합치기, 선택, 적용 검사, 종료 분류 |
| `run/` | handoff TODO, 시스템 프롬프트 문구 |
| `storage/` | 프로젝트 하네스 파일(`harnesses.ts`), 하네스+agentmem 클라이언트(`rag.ts`), 로컬 저장소, 두 목록 합치기 |
| `ui/` | 보고 diff, 개발 모드 패널 |
| `document/` | 내장 문서 엔진의 도구·명령 등록 |
| `spec/` | 관련 Spec 주입, Pi 세션 수집, 제안 검증·승인·적용 |
| `modules/document/` | 팀 문서 Python 엔진·스키마·T3 자료·테스트 |
| `modules/spec/` | 팀 Spec 스크립트·템플릿·Pi 로그 어댑터·테스트 |

## 3. 실행 준비와 오프라인 시드

```mermaid
flowchart LR
    RP["run.py"] -->|memory_status로 확인| MEM["agentmem"]
    RP -->|폴더 등록| REG[("pi-handoff.json")]
    RP -->|HANDOFF_* 환경 변수| AG["Agent"]

    J[["세션 JSONL"]] -->|agentmem update · watch| MEM
    MEM -->|run.py build| HO["handoff 저장소"]
    HO -->|run.py publish| HD[("프로젝트 하네스")]
```

오프라인 시드는 과거 세션으로 프로젝트 하네스를 미리 만드는 경로다. 없어도 Agent는 동작한다(맞는 하네스가 없으면 Agent가 작성한다).

## 4. 지시 하나의 호출 순서

### 시작

```mermaid
sequenceDiagram
    autonumber
    actor U as 사용자
    participant A as Agent
    participant H as 프로젝트 하네스
    participant M as agentmem
    participant L as 로컬

    U->>A: 지시
    A->>H: 목록 (파일)
    A->>L: 목록
    Note over A: 하네스 선택
    A->>H: 하네스 읽기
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
    participant H as 프로젝트 하네스
    participant M as agentmem

    loop 에이전트 루프
        alt 하네스 없음 (첫 호출)
            Note over A: 하네스 작성
            A->>U: 작성한 하네스 diff
        else 작업
            Note over A: 도구 실행 · 단계 기록
        else 진행
            Note over A: TODO 갱신
        else 과거 참고
            A->>M: /v1/search · /v1/episodes
        end
    end
```

### 종료

```mermaid
sequenceDiagram
    actor U as 사용자
    participant A as Agent
    participant H as 프로젝트 하네스
    participant M as agentmem
    participant L as 로컬

    A->>H: 실행 기록 추가
    opt 하네스가 바뀜
        A->>H: 지난 실행 기록
        A->>M: 근거 에피소드
        Note over A: 재분류
    end
    A->>L: 저장 · 사용 +1
    opt 사용 10회
        A->>H: 올리기 (harness_state/published)
    end
    A->>U: 종료 출력
```

하네스 쪽에는 서버가 없다. 예전 rag_db 하네스 MCP(`harness.list/get/publish/record_run/runs`)와 같은 규칙을 `storage/harnesses.ts`가 파일로 수행한다.

문서의 선택적 agentmem 이력(`DOCUMENT_AGENTMEM_URL`)과 Spec의 과거 결정(`SPEC_DB_*`)은 같은 agentmem을 가리킬 수 있지만 각자 설정한다. 하네스용 `HANDOFF_MEMORY_URL`을 자동으로 쓰지 않는다. 문서·Spec의 기본 실행에는 외부 이력 서버가 필요 없다.
