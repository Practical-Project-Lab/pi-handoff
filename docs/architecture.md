# 아키텍처

pi(에이전트), pi-handoff 확장, 프로젝트 rag 서버, 로컬 저장소가 연결되는 구조다. 지시 하나의 단계별 흐름은 [pipeline.md](pipeline.md), 엔드포인트 구현 상태는 [rag-server.md](rag-server.md).

## 구성

```mermaid
flowchart LR
    USER(["사용자"])

    subgraph HOST["Mac (pi 네이티브 실행)"]
        subgraph PI["pi 프로세스"]
            TUI["TUI / -p 출력<br/>알림 · 선택창 · TODO 위젯"]
            AGENT["pi 에이전트 루프<br/>bash · read · edit · write ..."]
            subgraph EXT["pi-handoff 확장 (extension/)"]
                HOOKS["hooks/<br/>input · before_agent_start ·<br/>tool_call · tool_result ·<br/>turn_end · agent_end"]
                TOOLS["tools/<br/>handoff_harness · handoff_todo ·<br/>handoff_episodes · handoff_details ·<br/>handoff_ask"]
                PIPE["pipeline/<br/>prepare · select · check · finalize"]
                STORE["storage/<br/>rag.ts · local.ts · catalog.ts"]
            end
        end
        LOCAL[("로컬 저장소<br/>~/.pi/agent/pi-handoff/projects/&lt;p&gt;/<br/>harnesses/*.json · usage.json")]
        REG[("~/.pi/agent/pi-handoff.json<br/>폴더 → 프로젝트 · rag 주소")]
        RUNPY["run.py<br/>install · 실행 · ingest · build · publish"]
    end

    subgraph LLM["모델 제공자 (openai-codex)"]
        MODEL["pi 현재 모델<br/>예: gpt-6-luna"]
    end

    subgraph DOCKER["Docker (colima) · 프로젝트마다 하나"]
        subgraph RAG["rag 서버 pi-handoff-rag-&lt;p&gt; (rag_db)"]
            MCP["MCP POST /mcp<br/>harness.list · harness.get ·<br/>harness.publish · harness.record_run · harness.runs"]
            REST["REST<br/>POST /v1/search ·<br/>GET /v1/episodes/{id}"]
            EPDB[("episodes.db<br/>세션 에피소드")]
            HDIR[("서버 쪽 하네스<br/>.data/projects/&lt;p&gt;/harnesses/")]
        end
    end

    subgraph OFF["오프라인 시드 (선택)"]
        JSONL[["claude-code · omp<br/>세션 JSONL"]]
        HANDOFF["handoff 저장소<br/>handoff build · export-harnesses"]
    end

    USER -- "지시 · 선택" --> TUI
    TUI <--> AGENT
    AGENT <-- "응답 · 도구 호출" --> MODEL
    AGENT <-- "이벤트" --> HOOKS
    AGENT -- "handoff_* 호출" --> TOOLS
    HOOKS --> PIPE
    TOOLS --> PIPE
    PIPE -- "선택 · 지시 검사 · 재분류<br/>(complete 호출)" --> MODEL
    PIPE --> STORE
    HOOKS -- "보고 diff · TODO" --> TUI
    STORE <-- "읽기 · 저장 · 사용 횟수" --> LOCAL
    STORE -- "프로젝트 찾기" --> REG
    STORE <-- "JSON-RPC" --> MCP
    STORE <-- "HTTP" --> REST
    MCP --- HDIR
    MCP --- EPDB
    REST --- EPDB

    RUNPY -- "컨테이너 실행 · 폴더 등록" --> RAG
    RUNPY --> REG
    RUNPY -- "pi 실행 (HANDOFF_* 환경 변수)" --> PI
    JSONL -- "run.py ingest" --> EPDB
    EPDB -- "run.py build" --> HANDOFF
    HANDOFF -- "run.py publish" --> HDIR
```

- **rag 서버:** 프로젝트마다 컨테이너 하나다. 에피소드 DB와 서버 쪽 하네스가 프로젝트별로 나뉜다.
- **로컬 저장소:** pi가 작성하거나 고친 하네스가 먼저 들어간다. 사용 10회가 되면 `harness.publish`로 rag 서버에 한 번 올린다.
- **모델:** 확장이 따로 모델을 두지 않는다. pi의 현재 모델을 선택, 지시 검사, 재분류에 그대로 쓴다.
- **오프라인 시드:** 과거 세션으로 서버 쪽 하네스를 미리 만드는 경로다. 없어도 확장은 동작한다(pi가 하네스를 작성한다).

## 지시 하나의 호출 순서

```mermaid
sequenceDiagram
    autonumber
    actor U as 사용자
    participant P as pi 에이전트
    participant E as pi-handoff 확장
    participant M as 모델
    participant R as rag 서버
    participant L as 로컬 저장소

    U->>P: 지시
    P->>E: input 이벤트
    E->>R: harness.list
    E->>L: 로컬 하네스 목록
    E->>M: 작업 하네스 선택 (카테고리별 목록)
    E->>R: harness.get (선택된 rag 하네스)
    E->>M: 지시 검사 (제외 · 충돌)
    E->>U: 보고 diff · 진행 확인
    U->>E: 진행
    P->>E: before_agent_start
    E-->>P: 시스템 프롬프트에 규칙 · TODO (또는 작성 지침)

    loop 에이전트 루프
        P->>M: 대화 + 도구
        M-->>P: 도구 호출
        alt 맞는 하네스 없음 (첫 호출)
            P->>E: handoff_harness create
            E->>U: 작성한 하네스 diff · 진행 확인
        else 작업 도구
            P->>E: tool_call (단계 분류, 명령 · 파일 기록)
        else 진행 갱신
            P->>E: handoff_todo start · done · skip · add
        else 과거 참고 (선택)
            P->>E: handoff_episodes · handoff_details
            E->>R: /v1/search · /v1/episodes · harness.runs
        end
    end

    P->>E: agent_end
    E->>R: harness.record_run (단계별 디테일)
    opt 작업 중 이름 · 단계 제목 · 규칙이 바뀜
        E->>R: 같은 카테고리 에피소드 · harness.runs
        E->>M: 재분류 (update · variant · new_category)
    end
    E->>L: 저장 · 사용 횟수 +1
    opt 사용 10회, 아직 안 올림
        E->>R: harness.publish
    end
    E->>U: 작업 종료 출력 (바뀐 하네스 diff)
```

`harness.publish`, `harness.record_run`, `harness.runs`는 rag_db에 정의만 있고 서버에는 아직 없다. 실제 서버에서는 실패를 출력하고 계속한다.
