# 개발

## 코드 구조

```
extension/
  index.ts              진입점: 훅, 도구, 명령 등록
  session.ts            상태(설정, 지금 지시의 Applied)와 출력·진행 확인
  project.ts            프로젝트, 하네스 폴더, agentmem 주소, 로컬 저장소 위치
  model.ts              pi 현재 모델 호출 (JSON 응답)
  harness/
    format.ts           하네스 형식 타입, 카테고리, 구조 비교
    steps.ts            단계 종류 카탈로그, 도구 호출 분류
    author.ts           handoff_harness create/revise 입력 → 하네스, 파생 하네스
  storage/
    harnesses.ts        프로젝트 하네스 파일: 목록, 읽기, 올리기, 실행 기록
    rag.ts              하네스 파일 + agentmem(REST) 클라이언트
    local.ts            로컬 하네스 저장소, 사용 횟수
    catalog.ts          목록 합치기, 하네스 받기, 사용 기록과 업로드
  pipeline/
    prepare.ts          지시 → 목록, 선택, 받기, 적용 검사
    select.ts           하네스 선택 (모델)
    check.ts            적용 검사: 환경(코드), 지시(모델)
    finalize.ts         작업 종료: 디테일, 분류 유지 / 재분류(모델), 저장
  run/
    todo.ts             handoff TODO
    prompt.ts           시스템 프롬프트에 붙는 내용
  hooks/
    instruction.ts      input, before_agent_start
    progress.ts         tool_call(차단·분류), tool_result·turn_end(리마인더)
    end.ts              agent_end
  tools/                handoff_harness, handoff_todo, handoff_episodes·details, handoff_ask
  commands/harness.ts   /harness
  document/             내장 문서 엔진 연결 (document_* 도구, /doc)
  spec/                 Spec 조회·세션 수집·검증·승인·상태
  ui/
    report.ts           하네스 보고서 출력
    dev.ts              개발 모드 패널
tests/
  storage.test.ts       목록 합치기, 받기, 업로드
  author.test.ts        하네스 작성 검증
  finalize.test.ts      디테일 기록, 분류 유지, 재분류, 사용 횟수
  project-store.test.ts 하네스 파일 규칙, agentmem 요청
  project.test.ts       프로젝트 찾기 (등록 폴더, 환경 변수)
  support/mock-project.ts  임시 하네스 폴더 + 목 agentmem
config/models.json      pi 모델 목록
run.py                  설치·실행 도구
modules/
  document/             팀 document Python 엔진·Pi 어댑터·자료·테스트
  spec/                 팀 Spec 스크립트·스킬·템플릿·테스트
```

## 테스트

```sh
python3 run.py install --dev
npm run check
npm test
DOCUMENT_TEST_PYTHON="$PWD/.venv/bin/python" node --test modules/document/adapters/pi/tests/*.test.mjs
.venv/bin/python -m pytest modules/spec/tests -q
```

- 테스트는 임시 폴더에 프로젝트 하네스를 두고(`tests/support/mock-project.ts`), 과거 에피소드는 목 agentmem(`/v1/search`, `/v1/episodes/{id}`)을 실제 HTTP로 부른다. `down`이면 하네스 폴더를 읽을 수 없게 하고 agentmem은 503을 돌려준다.
- 모델 호출이 필요한 판단(재분류)은 테스트에서 고정된 답으로 대신한다.
- 확장 코드를 고치면 다음 `pi` 실행에 반영된다(`extension/`이 심볼릭 링크로 연결돼 있다).
- Python 엔진과 통합 승인 테스트는 실제 Python 프로세스를 사용한다. 모델을 대역으로 쓰는 단위 테스트와 실제 Pi·모델 실행 검증은 구분한다.
- 반입 원본과 변경점은 [integration.md](integration.md)에 기록한다. 런타임은 `../document`·`../Spec`에 의존하지 않는다.

## 개발 모드 출력

`HANDOFF_MODE=dev pi -p "…"`처럼 UI가 없으면 stderr에 나온다. 맞는 하네스가 없어 pi가 작성한 예:

```
[handoff-dev] ① 목록: 프로젝트 0개 (전역 0) + 로컬 0개 → 0개 · 11ms
[handoff-dev] ② 선택 (gpt-6-luna): 없음 — 작업 하네스 없음 · 0ms
[handoff-dev] ②′ 맞는 하네스 없음 → pi가 handoff_harness로 작성 (참고 하네스 0개, 카테고리 0개)
[handoff] [작업] 프로젝트 테스트 실행 및 결과 보고 · 카테고리 검증 (새)
[handoff]   1. [핵심] 프로젝트와 테스트 명령 확인 (코드 읽기)
[handoff]   2. [핵심] 테스트 실행 (테스트 실행)
[handoff]   3. [핵심] 테스트 결과 확인 및 보고 (결과 확인)
[handoff-dev] ⑤ 작성한 하네스 … 진행 확인: go · 자동 (HANDOFF_AUTO_APPROVE)
[handoff-dev] 도구 bash → 테스트 실행
[handoff-dev] TODO done 2 — `.venv/bin/python -m pytest` 실행 결과 39개 테스트 모두 통과
[handoff-dev] ⑧ 프로젝트 테스트 실행 및 결과 보고: 단계·규칙 그대로 → 카테고리 "검증"에 새로 저장
[handoff-dev] ⑧ 로컬 하네스 프로젝트 테스트 실행 및 결과 보고: 사용 1회
```

작업 중 단계가 추가된 예(재분류):

```
[handoff-dev] 하네스 revise 프로젝트 테스트 실행 및 결과 보고: 단계
[handoff-dev] ⑧ 프로젝트 테스트 실행 및 결과 보고: 단계·규칙이 바뀜 → 프로젝트 테스트 실행 및 결과 보고 v2로 갱신 — 사용자가 앞으로 테스트 작업마다 경고 원인 파일 분석을 요구했으므로 기존 하네스에 영구 반영한다.
```

| 번호 | 단계 |
|---|---|
| ① | 목록 (프로젝트 수, 로컬 수) |
| ② / ②′ | 선택 결과와 이유 / 작성 대기 |
| ③ | 받은 하네스 (버전, 단계 수, 활성 규칙 수, 지워진 id) |
| ④ | 적용 검사: 환경, 지시 |
| ⑤ | 진행 확인 |
| ⑥ | TODO 항목 수 |
| ⑦ | 시스템 프롬프트에 붙인 글자 수 |
| ⑧ | 작업 종료: 디테일, 분류, 사용 횟수 |
