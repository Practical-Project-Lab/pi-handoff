# pi-handoff 작동 파이프라인

기준: `dev` 브랜치 `extension/index.ts`, `check.ts`, `todo.ts`, `dev.ts` (2026-11-18)

지시 하나가 처리되는 흐름이다.

```mermaid
flowchart TD
    U(["사용자 지시"]) --> G{"handoff 켜짐?<br/>/명령 아님?<br/>확장이 보낸 입력 아님?"}
    G -- 아니오 --> PASS(["하네스 없이 pi 진행"])
    G -- 예 --> L

    subgraph PREP["준비: input 이벤트"]
        L["① harness.list (MCP)<br/>전역 + 작업 하네스 요약"] --> SEL["② pi 현재 모델로 작업 하네스 선택<br/>complete 1회 → ids, reason"]
        SEL --> GET["③ harness.get (MCP)<br/>전역 + 선택한 하네스 전체<br/>규칙·예외 활성 여부는 서버가 계산"]
        GET --> ENV
        subgraph CHECK["④ 적용 검사 (check.ts)"]
            ENV["환경 (코드)<br/>단계별: pi 도구 종류,<br/>기록된 명령의 프로그램 + requires → command -v,<br/>기록된 경로 존재"] --> ENVR{"도구·프로그램 없음?"}
            ENVR -- "가끔 단계" --> EX1["제외 (환경)"]
            ENVR -- "핵심 단계" --> FLAG["남김 ⚠<br/>대체 금지, handoff_ask"]
            ENV --> INS["지시 (pi 모델 1회)<br/>상황이 다른 규칙,<br/>지시가 금지·불필요한 단계 → 제외"]
        end
        INS --> OUT["⑤ 출력 (코드)<br/>불러온 하네스 / 적용 검사 결과 / 수정된 하네스<br/>UI: 알림, UI 없음: stderr"]
        OUT --> TASK{"작업 하네스 있음?"}
        TASK -- 예 --> AP{"HANDOFF_AUTO_APPROVE?"}
        AP -- 아니오 --> UI{"UI 있음?"}
        UI -- 예 --> SELQ{"선택창"}
        UI -- 아니오 --> STOP(["시작 안 함"])
        SELQ -- "시작하지 않음" --> STOP
        SELQ -- "하네스 없이 진행" --> PASS
    end
    L -. "서버 오류" .-> ERR(["오류 알림 후 하네스 없이 진행"])
    TASK -- "아니오: 전역 규칙만" --> SET
    AP -- 예 --> SET
    SELQ -- "수정된 하네스로 진행" --> SET
    SET["⑥ 수정된 하네스 → handoff TODO<br/>제외된 단계는 건너뜀으로 시작<br/>TODO 위젯, 세션에 custom handoff 기록<br/>(제외 규칙·단계, 기록대로 못 하는 단계)"] --> BAS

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
- **모델 호출:** 확장이 직접 모델을 부르는 곳은 ② 하네스 선택과 ④ 적용 검사의 지시 판정, 두 번이다. 환경 검사, 출력, TODO 생성, 단계 분류, 리마인더 조건, 개발 모드 패널은 모두 코드가 처리한다.
- **수정된 하네스:** 이번 지시에만 쓰인다. 서버의 하네스는 바뀌지 않는다.
- **시스템 프롬프트:** 지시를 처리하는 첫 실행을 시작할 때 만든다. 리마인더로 이어지는 턴은 같은 실행 안이라 새로 만들지 않고, 그때 열린 항목 목록은 리마인더 메시지와 `handoff_todo` 결과로 전달된다.
- **단계 분류:** handoff 하네스 생성기의 `abstraction.DEFAULT_STEPS`와 같은 규칙을 쓴다(`dev.ts` `classify`).
- **아직 없는 것:** 맞는 하네스가 없을 때 자동 생성, `handoff_ask`에 서버가 과거 기록으로 먼저 답하기, 하네스 주기적 갱신.
