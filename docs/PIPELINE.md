# pi-handoff 작동 파이프라인

기준: `dev` 브랜치 `extension/index.ts`, `extension/todo.ts`, `extension/dev.ts` (2026-11-18)

지시 하나가 처리되는 흐름이다.

```mermaid
flowchart TD
    U(["사용자 지시"]) --> G{"handoff 켜짐?<br/>/명령 아님?<br/>확장이 보낸 입력 아님?"}
    G -- 아니오 --> PASS(["하네스 없이 pi 진행"])
    G -- 예 --> L

    subgraph PREP["준비: input 이벤트"]
        L["① harness.list (MCP)<br/>전역 + 작업 하네스 요약"] --> SEL["② pi 현재 모델로 작업 하네스 선택<br/>complete 1회 → ids, reason"]
        SEL --> GET["③ harness.get (MCP)<br/>전역 + 선택한 하네스 전체<br/>규칙·예외 활성 여부는 서버가 계산"]
        GET --> BIN["④ 단계 requires를 command -v로 확인"]
        BIN --> TODO["⑤ HarnessTodo 생성<br/>작업 하네스 procedure → 항목<br/>핵심/가끔, 과거 예, 없는 바이너리 표시"]
        TODO --> BLK{"핵심 단계에<br/>없는 바이너리?"}
        BLK -- 예 --> CF{"대체 없이 진행할지 확인<br/>UI 없으면 HANDOFF_AUTO_APPROVE"}
        CF -- 아니오 --> STOP(["시작 안 함"])
    end
    L -. "서버 오류" .-> ERR(["오류 알림 후 하네스 없이 진행"])
    BLK -- 아니오 --> SET
    CF -- 예 --> SET
    SET["current 설정<br/>TODO 위젯 표시<br/>세션에 custom handoff 기록"] --> BAS

    BAS["before_agent_start<br/>시스템 프롬프트 뒤에 추가:<br/>전역 규칙, 작업 하네스 규칙·완료 조건,<br/>handoff TODO, 막혔을 때 지침"] --> LLM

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

- **번호:** ①~⑤는 개발 모드 패널에 찍히는 단계 번호와 같다. 패널에는 추가로 ⑥ 시스템 프롬프트에 붙인 글자 수, ⑦ 실행 불가 핵심 단계 확인 결과가 찍힌다.
- **모델 호출:** 확장이 직접 모델을 부르는 곳은 ② 하네스 선택 한 번뿐이다. TODO 생성, 단계 분류, 리마인더 조건, 개발 모드 패널은 모두 코드가 처리한다.
- **시스템 프롬프트:** 지시를 처리하는 첫 실행을 시작할 때 만든다. 리마인더로 이어지는 턴은 같은 실행 안이라 새로 만들지 않고, 그때 열린 항목 목록은 리마인더 메시지와 `handoff_todo` 결과로 전달된다.
- **단계 분류:** handoff 하네스 생성기의 `abstraction.DEFAULT_STEPS`와 같은 규칙을 쓴다(`dev.ts` `classify`).
- **아직 없는 것:** 맞는 하네스가 없을 때 자동 생성, `handoff_ask`에 서버가 과거 기록으로 먼저 답하기, 하네스 주기적 갱신.
