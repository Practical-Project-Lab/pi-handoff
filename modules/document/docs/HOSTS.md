# 공통 엔진과 호스트 연결

문서 수집·T3·기계 검사·결과 저장은 `document_agent` 한 곳에서 실행합니다. 호스트는 사용자 의도를 판단하고 도구가 준 SOURCE로 Markdown을 작성합니다. 호스트별 프롬프트나 검증기를 따로 만들지 않습니다.

## Claude Code

이번 실제 검증 범위에서는 사용자 요청으로 보류합니다. 아래는 같은 MCP 서버에 연결하는 설정 안내이며 실제 검증 완료를 뜻하지 않습니다.

1. Python 배포본을 프로젝트와 분리된 전용 가상환경에 설치합니다.
2. `claude mcp add --transport stdio document -- PYTHON -B -m document_agent serve --repo-root PROJECT --host claude-code`를 실행합니다.
3. `claude mcp get document`와 Claude Code의 `/mcp`에서 연결·도구를 확인합니다.
4. 실제 기능과 근거 파일을 지정해 문서를 요청하고, 준비 → 작성 → 완료·검사·저장까지 확인합니다.

수동 설정은 `.mcp.json`의 `mcpServers.document`에 command=설치한 Python, args=`["-B", "-m", "document_agent", "serve", "--repo-root", "PROJECT", "--host", "claude-code"]`를 사용합니다. 기존 설정 전체를 덮어쓰지 않습니다. 큰 도구 결과가 호스트에서 파일로 보관되면 내용을 끝까지 읽어야 하며 일부만으로 문서를 작성하지 않습니다. 원본을 호스트 문맥에 담을 수 없으면 범위를 줄여 다시 준비합니다.

설정 형식은 [Claude Code MCP 공식 안내](https://code.claude.com/docs/en/mcp)를 참고합니다. 서버는 프로젝트 경로에 접근할 수 있는 같은 머신에서 실행해야 합니다.

## Codex CLI·IDE

`codex mcp add document -- PYTHON -B -m document_agent serve --repo-root PROJECT --host codex`로 같은 서버를 등록합니다. 직접 TOML 설정을 사용할 때는 아래 항목을 기존 설정에 합칩니다.

```toml
[mcp_servers.document]
command = "PYTHON"
args = ["-B", "-m", "document_agent", "serve", "--repo-root", "PROJECT", "--host", "codex"]
startup_timeout_sec = 20
tool_timeout_sec = 120
```

PYTHON·PROJECT를 절대경로로 바꿉니다. 서버 등록과 실제 도구 실행은 별도 확인 항목입니다. CLI·IDE의 도구 승인·작업공간 접근 정책을 그대로 따릅니다. 이 패키지는 전역 Codex 설정이나 승인을 자동 변경하지 않습니다. [Codex 공식 MCP 안내](https://developers.openai.com/codex/mcp/).

## Pi

Python 배포본을 설치한 뒤 `DOCUMENT_AGENT_PYTHON`을 해당 Python 실행 파일의 절대경로로 지정합니다. 대상 프로젝트에서 `pi -e <이 저장소>/adapters/pi/extension.mjs`로 로드합니다. macOS/Linux는 `export DOCUMENT_AGENT_PYTHON=/absolute/path/to/python`을 사용합니다.

연결부는 시작 시 Python의 `tools/list`를 읽고 도구를 등록합니다. 입력을 가로채는 자체 라우터나 별도 문서 작성기는 없습니다. 기존 시스템 지침 뒤에 문서 도구 사용 지침만 붙입니다. 대상 프로젝트가 바뀌면 별도 Python 세션을 사용합니다. 취소하면 해당 Python 프로세스를 종료하므로 다음 문서는 다시 준비해야 합니다. 종료 시 Python도 정리합니다.

이 코드의 도구 스키마는 JSON Schema이며, 현재 개발 호스트는 Pi 1.5.2입니다. 팀 Pi 0.73.1의 실제 확장 로드·모델 도구 호출은 별도 수용 확인이 필요합니다. 패키지가 설치되지 않았으면 명시적으로 오류를 내며 이전 JavaScript 작성기로 돌아가지 않습니다.

## agentmem

호스트가 실행하는 서버 프로세스에 다음 세 값을 함께 전달합니다.

```text
DOCUMENT_AGENTMEM_URL=http://127.0.0.1:8765/mcp
DOCUMENT_MEMORY_SCOPE=team/orders
DOCUMENT_REPO_ID=team/orders
```

서버 주소는 실제 운영·개발 환경에 맞춰 지정합니다. 예시 주소가 연결됐다고 가정하지 않습니다. Claude의 MCP env 설정, Codex의 `[mcp_servers.document.env]`, Pi를 시작하는 셸 환경 등 해당 호스트의 방법으로 전달합니다. 인증정보를 URL에 넣거나 URL query로 전달하지 않습니다. 이 버전은 별도 HTTP 인증 헤더 설정을 제공하지 않습니다.

`DOCUMENT_MEMORY_SCOPE`는 agentmem의 프로젝트 이름입니다(`memory_status`의 `projects`, 보통 `owner/repo` 형태의 저장소 ID). 연결할 때 먼저 `memory_status`로 확인하고, agentmem에 없는 이름이면 사용할 수 있는 이름을 담아 `AGENTMEM_SCOPE_UNKNOWN`으로 멈춥니다. 다른 이름으로 조용히 "이력 없음"이 되지 않습니다.

명시한 repo_id → scope만 사용하고 다른 프로젝트의 검색 결과·에피소드를 거부합니다. `memory_file`의 결정은 agentmem이 그 scope를 별도 프로젝트 저장소로 둘 때(`layout = "per_project"`) 그 저장소의 결정으로 받아들입니다(`scope_basis=agentmem_project_store`). 그렇지 않은 서버(단일 저장소, `memory_status` 없음)에서는 이전처럼 scope가 확인된 에피소드의 결정 ID·본문과 맞는 항목만 사용하고 `AGENTMEM_SCOPE_NOT_ISOLATED`를 남깁니다.

에피소드 응답이 응답 상한(`history_bytes`)을 넘으면 문서 준비를 멈추지 않고 L2(코드 변경) → L3(도구 기록) 순으로 빼고 다시 받습니다. 뺀 부분은 `AGENTMEM_L2_TOO_LARGE`·`AGENTMEM_L3_TOO_LARGE`, 요약까지 넘으면 `AGENTMEM_EPISODE_TOO_LARGE`, L3 다음 페이지가 넘으면 `AGENTMEM_L3_PAGE_TOO_LARGE`로 남깁니다. 서버가 제공하는 요약·이유는 저장된 설명이며 원문 독립 검증이나 현재 설계 의도 증명이 아닙니다. 상세 L3는 페이지당 50개·에피소드당 최대 20페이지, 검색은 최대 5개, 파일 결정은 최대 20개입니다. 상한·잘림·누락은 결과에 남깁니다.

독립 CLI 요청도 `history={"mode":"agentmem","endpoint":"...","scope":"..."}`와 repo_id를 사용할 수 있습니다. export를 명시하면 해당 export 경로를 사용합니다. 연결 오류를 Mock으로 대체하지 않습니다. 실제 운영 서버와의 종단 검증 결과는 구현 상태 문서에서 별도로 확인하세요.

## 프로토콜과 신뢰 범위

서버는 [MCP stdio](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)의 줄 단위 UTF-8 JSON-RPC를 사용합니다. stdout에는 프로토콜 메시지만 씁니다. initialization·ping·tools/list·tools/call을 지원하고 sampling·서버 모델 호출·HTTP 공개 서버는 제공하지 않습니다.

호스트가 도구에 전달하는 모델 ID는 자체 보고값입니다. 서버는 모델 정체·호스트 모델 요청 수·비용을 독립 확인하지 않습니다. `server_model_requests=0`, `host_model_requests=null`, `model_identity_verified=false`로 기록합니다. 기계 검사 통과는 의미적 사실성·현재 테스트 성공을 증명하지 않습니다.
