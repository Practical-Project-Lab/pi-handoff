# 프로젝트 하네스와 과거 에피소드

확장은 서버를 따로 띄우지 않는다. 프로젝트의 하네스는 파일로 읽고 쓰고, 과거 에피소드는 [agentmem](https://github.com/Practical-Project-Lab/agentmem)에서 받는다. 코드는 `extension/storage/harnesses.ts`(하네스 파일)와 `extension/storage/rag.ts`(둘을 묶은 클라이언트, agentmem REST)에 있다.

## 하네스 파일

| 위치 | 내용 | 누가 쓰나 |
|---|---|---|
| `.data/projects/<프로젝트>/harnesses/**/*.json` | 프로젝트 하네스 (`handoff.harness/v1`) | `run.py build`, `run.py publish` (handoff `export-harnesses`) |
| `.data/projects/<프로젝트>/harness_state/published/<id>.json` | 10회 사용되어 올린 로컬 하네스 | 확장 |
| `.data/projects/<프로젝트>/harness_state/runs/<하네스 id>.jsonl` | 실행마다 한 줄: 지시와 단계별 디테일 | 확장 (작업 종료 때) |
| `~/.pi/agent/pi-handoff/projects/<프로젝트>/harnesses/` | 에이전트가 작성·수정한 로컬 하네스와 사용 횟수 | 확장 |

- `format`이 `handoff.harness/v1`이고 `status`가 `approved`인 파일만 쓴다. JSON이 깨졌거나 필수 필드(`id`, `name`, `scope`, `version`, `trigger`, `procedure`, `rules` …)가 맞지 않는 파일은 경고를 남기고 그 파일만 건너뛴다.
- `harnesses/` 안에서 같은 `id`가 여러 파일에 있으면 경로 순서상 나중 파일이 쓰인다. 올린 하네스는 버전이 더 높을 때만 `harnesses/`의 것을 대신한다.
- 규칙의 `active`(대체되지 않음), 예외의 `active`(끝나지 않았고 `until`이 지나지 않음)는 하네스를 읽을 때 계산한다.
- 하네스 `id`와 실행 기록의 `harness_id`는 파일 이름이 되므로 영문·숫자·`.`·`_`·`-`만 받는다(최대 128자).

이전에는 rag_db 서버가 프로젝트마다 Docker로 떠서 같은 일을 MCP(`harness.list/get/publish/record_run/runs`)로 했다. 입출력과 판정 규칙은 그대로 옮겼다.

## 하네스를 지울 때

`harnesses/`나 `harness_state/published/`의 파일은 사람이 언제든 지울 수 있다. 확장은:
- 목록을 받은 뒤 지워진 하네스를 `missing`으로 받아 건너뛴다.
- 한 번 올린 로컬 하네스는 프로젝트에서 지워져도 다시 올리지 않고 로컬 사본을 계속 쓴다.

## 실행 기록 한 줄

```json
{
  "harness_id": "a-ef359477", "harness_version": 1, "category": "검증",
  "instruction": "테스트 돌려서 결과만 알려줘", "at": "2026-11-18T07:00:00Z",
  "project": {"path": "/Users/me/proj"}, "modified": false,
  "steps": [
    {"title": "테스트 실행", "kind": "테스트 실행", "status": "done",
     "detail": "`uv run pytest`: 39개 통과, 경고 1건", "calls": ["uv run pytest -q"]}
  ],
  "id": "run-3111deb710a0", "received_at": "2026-11-18T07:00:01Z"
}
```

`id`와 `received_at`은 기록할 때 붙는다. `handoff_details`와 재분류는 최근 기록부터 읽는다.

## agentmem (과거 에피소드)

| 요청 | 쓰는 곳 |
|---|---|
| `POST /v1/search {query, limit, detail: [L1, L3], l3_limit: 60, category_mode: ignore, scope, filters: {repo_id: scope}}` | `handoff_episodes`(query) |
| `GET /v1/episodes/{id}?detail=L1,L3&l3_limit=60` | `handoff_episodes`(id), 재분류 때 근거 에피소드 |

- 주소와 프로젝트(scope)는 `run.py`가 정한다(`--memory-url`, `--memory-scope`, [configuration.md](configuration.md)). scope가 없으면 agentmem을 쓰지 않는다.
- 검색 결과와 id 조회 결과는 `project.repo_id`가 scope와 같은 것만 쓴다. id 조회에서 다른 프로젝트의 에피소드가 오면 없는 에피소드로, 요청과 다른 id가 오면 오류로 본다.
- agentmem이 없으면 하네스 기능은 그대로 쓰고, 과거 에피소드 조회만 "agentmem이 연결되지 않음"으로 실패한다.
- 세션 수집은 agentmem이 한다(`agentmem update`/`watch`, pi 세션은 agentmem의 pi 확장). pi-handoff는 세션을 넣지 않는다.
- 하네스 생성(`run.py build`)도 handoff가 같은 agentmem API(`GET /v1/episodes`, `/v1/sessions/{id}`, `/v1/search`)로 과거 기록을 읽는다.
