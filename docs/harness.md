# 하네스

## 구성

| 요소 | 내용 | 실행마다 |
|---|---|---|
| 카테고리 | 작업 종류. 한 카테고리에 상황별 하네스가 여러 개 있을 수 있다 | 유지 |
| 이름, 적용 조건(trigger) | 어떤 지시에 쓰는 하네스인지 | 유지 |
| 단계 제목의 순서 | 이 작업 종류를 하는 절차 | 유지 |
| 규칙 | 금지·필수 규칙과 적용 상황 | 유지 |
| 완료 조건 | 끝났다고 볼 조건 | 유지 |
| 디테일 | 각 단계에서 이번에 실제로 한 일(고친 파일, 실행한 명령, 결과) | 매번 다름, 프로젝트 실행 기록에 남김 |

예: 카테고리 "딥러닝 실험"의 하네스 "딥러닝 코드 수정 및 실험"

```
1. 프로젝트 폴더 확인 및 수정할 부분 확정   (kind: 코드 읽기)
2. 코드 수정                               (kind: 코드 수정)
3. 실험                                    (kind: 학습 실행)
4. 결과 보고서 작성                         (kind: 문서 갱신)
규칙: 금지 — GPU 0번은 쓰지 않는다 (적용: 학습할 때)
```

"코드 수정"에서 어떤 파일을 고쳤는지는 디테일이다.

## 형식

`handoff.harness/v1`(handoff `export-harnesses`가 쓰는 형식. 읽을 때와 올릴 때의 검사는 `extension/storage/harnesses.ts`)에 두 필드를 더한다.

| 필드 | 위치 | 내용 |
|---|---|---|
| `category` | 하네스 | 카테고리 이름. 없으면 `name`이 카테고리 |
| `kind` | `procedure[]` | 단계 제목이 어떤 단계 종류인지 (아래 목록). TODO 항목과 도구 호출 분류를 잇는다 |

주요 필드:

| 필드 | 내용 |
|---|---|
| `id`, `name`, `scope`, `version`, `status` | `scope`는 `task` 또는 `global`. 에이전트가 만든 하네스의 id는 `a-<8자리>` |
| `trigger` | 적용 조건 |
| `procedure[]` | `step`(제목), `capability`, `core`, `support`, `kind?`, `binding?`(기록된 명령·경로), `requires?` |
| `rules[]` | `id`, `kind`(`prohibition`/`requirement`), `rule`, `condition`, `evidence`, `exceptions`, `superseded_by` |
| `done_when[]` | 완료 조건 |
| `evidence[]` | 근거 에피소드 id |
| `source`, `recorded_with` | 에이전트가 만든 하네스는 `local`, `pi` |

## 단계 종류

도구 호출을 분류하는 카탈로그다(`extension/harness/steps.ts`, handoff `abstraction.DEFAULT_STEPS`와 같은 규칙). 위에서부터 처음 맞는 것이 그 호출의 단계다.

| 종류 | 분류되는 호출 |
|---|---|
| 커밋 | `git commit` |
| 원격 반영 | `git push`, `gh pr/repo` |
| GPU 확인 | `nvidia-smi`, `gpustat` |
| 학습 실행 | `CUDA_VISIBLE_DEVICES=`, `torchrun`, `python … train/run_/experiment` |
| 테스트 실행 | `pytest`, `-m unittest`, `validate*.py` |
| 의존성 설치 | `pip install`, `uv add`, `conda install/create` |
| 결과 확인 | `output/`, `results/`, `logs/`, `.log`, `metrics`, `.json`을 다루는 명령 |
| 문서 갱신 | `.md`, `docs/` 편집 |
| 코드 수정 | 그 밖의 편집·쓰기 |
| 코드 읽기 | 읽기, 검색, `cat`·`rg`·`ls` 같은 명령 |
| 외부 보고 | MCP 등 외부 서비스 도구 |
| 하위 에이전트 위임 | 하위 에이전트 도구 |
| 웹 검색 | 웹 검색, URL 읽기 |

omp, claude-code, codex, pi의 도구 이름을 모두 읽는다.

## 하네스가 바뀌는 경우

작업 중 아래가 바뀌면 작업 종료 후 재분류된다([features.md](features.md#6-작업-종료-처리)).
- 이름 (`handoff_harness revise`의 `name`)
- 단계 제목의 추가·삭제·순서 (`handoff_todo add`, `handoff_harness revise`의 `steps`)
- 규칙 (`handoff_harness revise`의 `rules`)

건너뛴 단계, detail, 적용 검사로 뺀 항목은 바뀐 것으로 보지 않는다.

## 로컬 저장소

```
~/.pi/agent/pi-handoff/projects/<프로젝트>/harnesses/
  <id>.json      handoff.harness/v1 그대로
  usage.json     {<id>: {uses, published?: {at, version}}}
```

`PI_CODING_AGENT_DIR`가 있으면 `~/.pi/agent` 대신 그 위치를 쓴다.
