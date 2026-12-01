# rag 서버

확장이 쓰는 rag 서버 엔드포인트다. 서버 명세는 rag_db `api/HARNESS.md`, `api/PROTOCOL.md`. 클라이언트는 `extension/storage/rag.ts`.

MCP는 `POST /mcp`, stateless JSON-RPC, 프로토콜 `2026-07-28`(요청마다 `params._meta["io.modelcontextprotocol/protocolVersion"]`).

| 엔드포인트 | 쓰는 곳 | rag_db |
|---|---|---|
| MCP `harness.list {project?}` → `{harnesses: [요약]}` | 하네스 선택, `/harness list` | 구현 |
| MCP `harness.get {ids}` → `{harnesses, missing}` | 하네스 받기 | 구현 |
| REST `POST /v1/search` | `handoff_episodes`(query) | 구현 |
| REST `GET /v1/episodes/{id}` | `handoff_episodes`(id), 재분류 때 근거 에피소드 | 구현 |
| MCP `harness.publish {harness, uses}` → `{id, version, stored, reason?}` | 로컬 하네스 10회 사용 시 | 구현 (PR #18) |
| MCP `harness.record_run {run}` → `{id}` | 작업 종료 때 디테일 | 구현 (PR #18) |
| MCP `harness.runs {harness_id, limit?}` → `{runs}` | `handoff_details`, 재분류 | 구현 (PR #18) |
| `harness.list` 요약의 `category` | 카테고리별 선택 | 구현 (PR #18) |

PR #18 이전의 rag_db 서버에는 이 세 도구가 없어 호출이 실패하고, 확장은 그 결과를 출력한 뒤 계속한다. 테스트는 같은 계약의 `tests/support/mock-rag.ts`(목 서버)로 한다. 올린 하네스와 실행 기록은 서버의 `/data/harness_state`에 남는다.

## `harness.record_run`의 `run`

```json
{
  "harness_id": "a-ef359477", "harness_version": 1, "category": "검증",
  "instruction": "테스트 돌려서 결과만 알려줘", "at": "2026-11-18T07:00:00Z",
  "project": {"path": "/Users/me/proj"}, "modified": false,
  "steps": [
    {"title": "테스트 실행", "kind": "테스트 실행", "status": "done",
     "detail": "`uv run pytest`: 39개 통과, 경고 1건", "calls": ["uv run pytest -q"]}
  ]
}
```

## 서버가 하네스를 지울 때

서버는 올라온 하네스를 언제든 지울 수 있다. 확장은:
- 목록을 받은 뒤 지워진 하네스를 `missing`으로 받아 건너뛴다.
- 한 번 올린 로컬 하네스는 서버에서 지워져도 다시 올리지 않고 로컬 사본을 계속 쓴다.
