# pi-handoff 작동 파이프라인

기준: `dev` 브랜치 `extension/index.ts`, `catalog.ts`, `generate.ts`, `check.ts`, `todo.ts`, `dev.ts` (2026-11-18)

지시 하나가 처리되는 흐름이다.

```mermaid
flowchart TD
    U(["사용자 지시"]) --> G{"handoff 켜짐?<br/>/명령 아님?<br/>확장이 보낸 입력 아님?"}
    G -- 아니오 --> PASS(["하네스 없이 pi 진행"])
    G -- 예 --> L

    subgraph PREP["준비: input 이벤트"]
        L["① 목록 (catalog.ts)<br/>rag 서버 harness.list<br/>.extend(로컬 저장소 목록)<br/>같은 id는 로컬 하나만"] --> SEL["② pi 현재 모델로 작업 하네스 선택<br/>complete 1회 → ids, reason"]
        SEL --> GET["③ 하네스 받기<br/>rag 쪽: harness.get (지워진 id는 missing)<br/>로컬 쪽: 파일"]
        GET --> HAS{"작업 하네스 있음?"}
        HAS -- 아니오 --> GEN
        subgraph GENERATE["②′ 생성 (generate.ts)"]
            GEN["rag /v1/search<br/>비슷한 과거 에피소드 15개<br/>→ 도구 호출을 단계 순서로 (코드)"] --> DESIGN["pi 모델 1회: 같은 종류 에피소드,<br/>이름·trigger·단계 순서·규칙(원문 인용, 상황)"]
            DESIGN --> ASM["조립 (코드): 카탈로그 단계만, 지지도·핵심 계산,<br/>옮겨 쓸 수 있는 바인딩, 근거 없는 규칙 제외"]
        end
        HAS -- 예 --> ENV
        ASM --> ENV
        subgraph CHECK["④ 적용 검사 (check.ts)"]
            ENV["환경 (코드)<br/>단계별: pi 도구 종류,<br/>기록된 명령의 프로그램 + requires → command -v,<br/>기록된 경로 존재"] --> ENVR{"도구·프로그램 없음?"}
            ENVR -- "가끔 단계" --> EX1["제외 (환경)"]
            ENVR -- "핵심 단계" --> FLAG["남김 ⚠<br/>대체 금지, handoff_ask"]
            ENV --> INS["지시 (pi 모델 1회)<br/>상황이 다른 규칙, 지시가 금지·불필요한 단계 → 제외<br/>같은 상황인데 지시가 반대로 명시한 규칙 → 충돌"]
            INS --> CONF{"충돌 규칙"}
            CONF -- "UI 있음" --> ASKR["규칙마다 선택:<br/>이번 지시 / 규칙"]
            CONF -- "UI 없음" --> NEWEST["최신 지시를 따름"]
        end
        ASKR --> OUT
        NEWEST --> OUT
        INS --> OUT["⑤ 출력 (코드)<br/>불러온·생성한 하네스(출처, 사용 횟수) / 적용 검사 결과 / 수정된 하네스<br/>UI: 알림, UI 없음: stderr"]
        OUT --> TASK{"작업 하네스 있음?"}
        TASK -- 예 --> AP{"HANDOFF_AUTO_APPROVE?"}
        AP -- 아니오 --> UI{"UI 있음?"}
        UI -- 예 --> SELQ{"선택창"}
        UI -- 아니오 --> STOP(["시작 안 함"])
        SELQ -- "시작하지 않음" --> STOP
        SELQ -- "하네스 없이 진행" --> PASS
    end
    L -. "rag 서버 오류" .-> LOCALONLY["로컬 목록만으로 계속"]
    TASK -- "아니오: 전역 규칙만" --> SET
    AP -- 예 --> USE
    SELQ -- "수정된 하네스로 진행" --> USE
    USE["⑤′ 로컬 저장소 (store.ts)<br/>생성한 하네스 저장<br/>로컬·생성 하네스 사용 +1"] --> PUB{"사용 10회 &<br/>아직 안 올림?"}
    PUB -- 예 --> PUBLISH["harness.publish (한 번)<br/>서버가 나중에 지워도 다시 안 올림"] --> SET
    PUB -- 아니오 --> SET
    SET["⑥ 수정된 하네스 → handoff TODO<br/>제외된 단계는 건너뜀으로 시작<br/>TODO 위젯, 세션에 custom handoff 기록<br/>(출처, 제외 규칙·단계, 기록대로 못 하는 단계)"] --> BAS

    BAS["⑦ before_agent_start<br/>시스템 프롬프트 뒤에 추가:<br/>전역 규칙, 작업 하네스 규칙(제외 빼고)·완료 조건,<br/>handoff TODO, 막혔을 때 지침"] --> LLM

    subgraph LOOP["pi 에이전트 루프"]
        LLM["pi 모델 응답"] --> TC{"도구 호출?"}
        TC -- "작업 도구<br/>bash, read, edit ..." --> OBS["tool_call: classify<br/>단계 분류 → 해당 TODO 항목 runs++<br/>없으면 '절차 밖'"]
        OBS --> RES["tool_result"]
        RES --> NUD{"TODO 갱신 없이 12회<br/>그리고 열린 항목?<br/>갱신당 최대 2번"}
        NUD -- 예 --> NADD["도구 결과 뒤에<br/>갱신 리마인더 덧붙임"] --> LLM
        NUD -- 아니오 --> LLM
        TC -- handoff_todo --> UPD["start / done / skip+이유 / add / view<br/>위젯 갱신, 카운터 초기화"] --> LLM
        TC -- handoff_ask --> ASK["사용자에게 질문<br/>UI 없으면 멈추고 질문을 남김"] --> LLM
        TC -- "없음: 마지막 응답" --> TE{"turn_end: 열린 TODO?<br/>질문으로 끝남 아님?<br/>지시당 최대 2번"}
        TE -- 예 --> FU["follow-up 리마인더<br/>열린 항목 목록<br/>같은 실행 계속"] --> LLM
    end

    TE -- 아니오 --> END["agent_end<br/>세션에 custom handoff-todo 기록<br/>status, reason, runs"]
    END --> DONE(["최종 답변"])

    DEV[["개발 모드 패널<br/>①~⑦ 단계와 소요 시간,<br/>도구 → 단계, TODO 갱신, 리마인더,<br/>종료 요약"]]
    PREP -.-> DEV
    LOOP -.-> DEV
    END -.-> DEV
```

## 참고

- **번호:** ①~⑦은 개발 모드 패널에 찍히는 단계 번호와 같다.
- **모델 호출:** 확장이 직접 모델을 부르는 곳은 ② 하네스 선택, ②′ 생성(맞는 하네스가 없을 때만), ④ 적용 검사의 지시 판정이다. 목록 합치기, 생성 결과 조립·검증, 환경 검사, 출력, 사용 횟수와 올리기, TODO 생성, 단계 분류, 리마인더 조건, 개발 모드 패널은 모두 코드가 처리한다.
- **수정된 하네스:** 이번 지시에만 쓰인다. 서버와 로컬 저장소의 하네스는 바뀌지 않는다(생성한 하네스는 생성된 그대로 저장).
- **시스템 프롬프트:** 지시를 처리하는 첫 실행을 시작할 때 만든다. 리마인더로 이어지는 턴은 같은 실행 안이라 새로 만들지 않고, 그때 열린 항목 목록은 리마인더 메시지와 `handoff_todo` 결과로 전달된다.
- **단계 분류:** handoff 하네스 생성기의 `abstraction.DEFAULT_STEPS`와 같은 규칙을 쓴다(`steps.ts`). 생성할 때 과거 에피소드의 도구 호출에도 같은 분류를 쓴다.
- **아직 없는 것:** `handoff_ask`에 서버가 과거 기록으로 먼저 답하기, rag 서버의 `harness.publish` 구현(입출력 정의와 목 서버 테스트만 있음).
