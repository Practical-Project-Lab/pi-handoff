# pi-handoff 작동 파이프라인

기준: `dev` 브랜치 `extension/index.ts`, `catalog.ts`, `author.ts`, `lifecycle.ts`, `check.ts`, `todo.ts`, `dev.ts` (2026-11-18)

지시 하나가 처리되는 흐름이다.

```mermaid
flowchart TD
    U(["사용자 지시"]) --> G{"handoff 켜짐?<br/>/명령 아님?<br/>확장이 보낸 입력 아님?"}
    G -- 아니오 --> PASS(["하네스 없이 pi 진행"])
    G -- 예 --> L

    subgraph PREP["준비: input 이벤트"]
        L["① 목록 (catalog.ts)<br/>rag 서버 harness.list<br/>.extend(로컬 저장소 목록)<br/>같은 id는 로컬 하나만"] --> SEL["② pi 현재 모델로 작업 하네스 선택<br/>카테고리로 묶인 목록 · complete 1회"]
        SEL --> GET["③ 하네스 받기<br/>rag 쪽: harness.get (지워진 id는 missing)<br/>로컬 쪽: 파일"]
        GET --> HAS{"작업 하네스 있음?"}
        HAS -- 아니오 --> AW["②′ 작성 대기<br/>기존 하네스 최대 20개를 참고로 받아 둠"]
        HAS -- 예 --> ENV
        AW --> ENV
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
        INS --> OUT["⑤ 출력 (코드)<br/>불러온 하네스(카테고리, 출처, 사용 횟수) / 적용 검사 결과 / 수정된 하네스<br/>UI: 알림, UI 없음: stderr"]
        OUT --> TASK{"작업 하네스 있음?"}
        TASK -- 예 --> AP{"HANDOFF_AUTO_APPROVE?"}
        AP -- 아니오 --> UI{"UI 있음?"}
        UI -- 예 --> SELQ{"선택창"}
        UI -- 아니오 --> STOP(["시작 안 함"])
        SELQ -- "시작하지 않음" --> STOP
        SELQ -- "하네스 없이 진행" --> PASS
    end
    L -. "rag 서버 오류" .-> LOCALONLY["로컬 목록만으로 계속"]
    TASK -- "아니오: 작성 대기" --> SET
    AP -- 예 --> SET
    SELQ -- "이 하네스로 진행" --> SET
    SET["⑥ 하네스 → handoff TODO<br/>제외된 단계는 건너뜀으로 시작<br/>TODO 위젯, 세션에 custom handoff 기록"] --> BAS

    BAS["⑦ before_agent_start<br/>시스템 프롬프트 뒤에 추가:<br/>전역 규칙, 작업 하네스 규칙(제외 빼고)·완료 조건,<br/>handoff TODO (또는 작성 지침 + 단계 종류 + 기존 하네스),<br/>막혔을 때 지침"] --> LLM

    subgraph LOOP["pi 에이전트 루프"]
        LLM["pi 모델 응답"] --> TC{"도구 호출?"}
        TC -- "작성 대기 중 다른 도구" --> BLOCK["tool_call에서 막음<br/>먼저 handoff_harness"] --> LLM
        TC -- "handoff_harness create" --> AUTH["author.ts: 카테고리(기존/새) 확인,<br/>단계 제목·kind·규칙(condition 필수)<br/>→ 출력, 진행 확인 → TODO"] --> LLM
        TC -- "handoff_harness revise" --> REV["단계 제목·규칙·이름 바꿈<br/>(TODO 진행 상태는 같은 제목끼리 유지)"] --> LLM
        TC -- "작업 도구<br/>bash, read, edit ..." --> OBS["tool_call: classify<br/>단계 종류 → 해당 TODO 항목 runs++, 명령·파일 기록<br/>없으면 '절차 밖'"]
        OBS --> RES["tool_result"]
        RES --> NUD{"TODO 갱신 없이 12회<br/>그리고 열린 항목?<br/>갱신당 최대 2번"}
        NUD -- 예 --> NADD["도구 결과 뒤에<br/>갱신 리마인더 덧붙임"] --> LLM
        NUD -- 아니오 --> LLM
        TC -- handoff_todo --> UPD["start / done+detail / skip+이유 / add(after) / view<br/>위젯 갱신, 카운터 초기화"] --> LLM
        TC -- "handoff_episodes / handoff_details" --> LOOK["rag: 과거 에피소드 / 하네스 실행 디테일 조회 (선택)"] --> LLM
        TC -- handoff_ask --> ASK["사용자에게 질문<br/>UI 없으면 멈추고 질문을 남김"] --> LLM
        TC -- "없음: 마지막 응답" --> TE{"turn_end: 작성 안 함 또는 열린 TODO?<br/>질문으로 끝남 아님?<br/>지시당 최대 2번"}
        TE -- 예 --> FU["follow-up 리마인더<br/>같은 실행 계속"] --> LLM
    end

    TE -- 아니오 --> END["⑧ agent_end (lifecycle.ts)<br/>하네스마다 디테일 → harness.record_run"]
    END --> MOD{"단계 제목·규칙·이름이<br/>작업 중 바뀜?<br/>(skip은 디테일)"}
    MOD -- 아니오 --> KEEP["분류 유지<br/>pi가 작성한 하네스는 그 카테고리로 로컬 저장"]
    MOD -- 예 --> RECL["재분류 (pi 모델 1회)<br/>같은 카테고리 하네스의 에피소드(/v1/episodes)·디테일(harness.runs) 참고"]
    RECL -- "영구 변경" --> UPDV["update: 같은 id 다음 버전 (로컬)"]
    RECL -- "이 상황만" --> VAR["variant: 같은 카테고리에 하나 더"]
    RECL -- "다른 작업" --> NEWC["new_category: 새 카테고리"]
    KEEP --> USE
    UPDV --> USE
    VAR --> USE
    NEWC --> USE
    USE["로컬 하네스 사용 +1"] --> PUB{"사용 10회 &<br/>아직 안 올림?"}
    PUB -- 예 --> PUBLISH["harness.publish (한 번)<br/>서버가 지워도 다시 안 올림"] --> DONE
    PUB -- 아니오 --> DONE(["최종 답변 + '작업 종료' 출력"])

    DEV[["개발 모드 패널<br/>①~⑧ 단계와 소요 시간,<br/>도구 → 단계, TODO 갱신, 리마인더,<br/>종료 요약"]]
    PREP -.-> DEV
    LOOP -.-> DEV
    END -.-> DEV
```

## 참고

- **번호:** ①~⑧은 개발 모드 패널에 찍히는 단계 번호와 같다.
- **모델 호출:** 확장이 직접 모델을 부르는 곳은 ② 하네스 선택, ④ 적용 검사의 지시 판정, ⑧ 재분류(작업 중 하네스가 바뀌었을 때만)다. 하네스 작성은 pi 자신이 작업 첫 도구 호출로 한다. 목록 합치기, 작성 결과 확인, 환경 검사, 출력, 도구 차단, 디테일 기록, 사용 횟수와 올리기, TODO, 단계 분류, 리마인더 조건, 개발 모드 패널은 모두 코드가 처리한다.
- **하네스와 디테일:** 하네스는 이름·단계 제목의 순서·규칙이다. 각 단계에서 이번에 한 일(detail, 명령·파일)은 실행마다 rag 서버의 디테일로만 남는다. 적용 검사로 이번 지시에서 뺀 단계·규칙과 작업 중 skip은 하네스를 바꾸지 않는다.
- **시스템 프롬프트:** 지시를 처리하는 첫 실행을 시작할 때 만든다. 리마인더로 이어지는 턴은 같은 실행 안이라 새로 만들지 않고, 그때의 목록은 리마인더 메시지와 `handoff_todo`·`handoff_harness` 결과로 전달된다.
- **단계 분류:** handoff 하네스 생성기의 `abstraction.DEFAULT_STEPS`와 같은 규칙을 쓴다(`steps.ts`). 단계 제목이 자유로워도 `kind`로 분류 결과와 이어진다.
- **아직 없는 것:** `handoff_ask`에 서버가 과거 기록으로 먼저 답하기, rag 서버의 `harness.publish`·`harness.record_run`·`harness.runs`와 요약 `category` 구현(입출력 정의와 목 서버 테스트만 있음).
