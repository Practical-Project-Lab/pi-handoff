# 도구와 명령

## pi가 쓰는 도구

| 도구 | 언제 | 입력 |
|---|---|---|
| `handoff_harness` | `create`: 맞는 하네스가 없을 때 첫 도구 호출. `revise`: 쓰는 하네스의 이름·단계 제목·규칙을 바꿀 때. `none`: 절차가 필요 없는 지시 | `op`, `category`, `new_category`, `name`, `trigger`, `steps[{title, capability?, kind?, core?}]`, `rules[{kind, rule, condition}]`, `done_when`, `harness_id`(revise), `reason`(none) |
| `handoff_todo` | 단계를 시작·완료·건너뛰거나 추가할 때 | `op`(`start`/`done`/`skip`/`add`/`view`), `ids`, `detail`(done), `reason`(skip), `text`·`after`·`kind`(add) |
| `handoff_episodes` | 과거 에피소드를 보고 싶을 때 (선택) | `query`(검색) 또는 `id`(하나) |
| `handoff_details` | 하네스의 지난 실행 디테일을 보고 싶을 때 (선택) | `harness_id`, `limit` |
| `handoff_ask` | 규칙이나 핵심 단계를 이 환경에서 지킬 수 없을 때, 하네스로 판단할 수 없을 때 | `question` |

하네스 작성 전에는 위 도구 중 `handoff_harness`, `handoff_episodes`, `handoff_details`, `handoff_ask`만 실행된다.

## `/harness` 명령

| 명령 | 하는 일 |
|---|---|
| `/harness status` | 이번 지시에 적용 중인 하네스, 기록대로 못 하는 핵심 단계, TODO, 모드, 서버 |
| `/harness list` | 이 프로젝트의 하네스 목록 (카테고리, 출처, 로컬 사용 횟수) |
| `/harness show` | 적용 검사 보고서와 시스템 프롬프트에 붙인 내용 전문 |
| `/harness approve auto` · `approve ask` | 진행 확인을 자동으로 / 묻기로 |
| `/harness dev on` · `dev off` | 개발 모드 켜기 / 끄기 (다음 지시부터) |
| `/harness off` · `on` | 이 확장 끄기 / 켜기 |
