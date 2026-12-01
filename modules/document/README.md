# Document Agent

현재 코드·Spec·테스트 소스·Git·과거 개발 기록으로 한국어 Markdown 인수인계 문서를 작성합니다. **Pi, Claude Code, Codex가 하나의 Python 엔진을 사용합니다.** 환경마다 문서 생성·검증 로직을 다시 구현하지 않습니다.

현재 버전은 **0.3.0rc1 배포 후보**입니다. 이번 수용 범위는 Pi·Codex이며 Claude Code의 실제 검증은 사용자 요청으로 보류합니다. Claude Code는 동일한 MCP 설정 경로만 안내합니다. 설치·프로토콜·저장 검증과 실제 호스트·모델 품질 검증을 구분합니다. [구현·검증 상태](docs/IMPLEMENTATION_STATUS.md)에 남은 수용 조건을 공개합니다.

```text
Claude Code ── MCP stdio ──┐
Codex CLI·IDE ─ MCP stdio ─┼→ 공통 Python 엔진: 실제 자료 수집 → T3 → 출처 검사 → 저장
Pi ── 얇은 JS 연결부 ──────┘                 ↑ 각 호스트 모델이 문서 작성
```

Python 3.11 이상이 필요합니다. Python 런타임 추가 패키지는 없습니다. Git 이력을 사용할 때는 Git, Pi를 사용할 때만 해당 Pi와 Node 환경이 필요합니다. 엔진은 모델이나 코딩 에이전트를 새로 실행하지 않습니다.

## 설치

이 저장소 루트에서 전용 가상환경에 설치합니다.

```sh
python -m venv .venv
# Windows
.venv/Scripts/python -m pip install .
# macOS/Linux
.venv/bin/python -m pip install .
```

설치한 Python의 **절대경로**로 호스트를 연결합니다. 현재 디렉터리나 전역 Python 설정에 의존하지 않습니다. GitHub 소스·wheel/sdist에서 설치할 수 있으며 PyPI 공개 배포는 수행하지 않았습니다.

## 세 환경에서 사용

Claude Code와 Codex에는 같은 MCP 서버를 등록합니다. 아래 PYTHON과 PROJECT는 설치한 Python·문서화할 프로젝트의 절대경로로 바꿉니다. 등록 명령은 사용자가 선택한 호스트 설정에 서버를 추가합니다.

```sh
claude mcp add --transport stdio document -- PYTHON -B -m document_agent serve --repo-root PROJECT --host claude-code
codex mcp add document -- PYTHON -B -m document_agent serve --repo-root PROJECT --host codex
```

Pi는 이 저장소의 얇은 연결부를 로드합니다. Python 패키지는 위에서 설치한 동일한 패키지를 사용합니다.

```powershell
$env:DOCUMENT_AGENT_PYTHON = 'C:/work/document/.venv/Scripts/python.exe'
# 문서화할 프로젝트 디렉터리에서 실행
pi -e C:/work/document/adapters/pi/extension.mjs
```

Pi에서는 `/doc create_order 주문 생성 흐름`처럼 실행할 수 있습니다. `/doc`은 바로 근거 수집을 시작하고 Pi 모델에 작성 작업을 넘깁니다. 대상이 모호하면 기능명이나 파일명을 더 구체적으로 입력하세요.

자연어로도 요청할 수 있습니다.

```text
src/order.py의 주문 생성 흐름과 예외를 다음 담당자가 이해할 수 있게 문서로 남겨줘.
테스트 소스와 spec/order.md도 근거로 사용하고, 현재 테스트 실행 여부와 과거 기록을 구분해 줘.
```

도구 흐름은 `document_prepare` → 현재 호스트 모델의 작성 → `document_complete`입니다. Python이 실제 소스와 T3 입력을 준비하고 같은 Python 코드가 검사·저장합니다. 준비만으로 문서가 생성된 것은 아닙니다. 취소할 때는 `document_discard`를 사용합니다. [환경별 설정·제약](docs/HOSTS.md)을 참고하세요.

## 근거와 결과

파일은 프로젝트 상대경로로 최대 5개를 지정합니다. 파일을 생략하면 기존 키워드 탐색기로 후보를 찾으며 모호하면 확인을 요청합니다. Spec·테스트·API·규칙은 `sources`로 지정합니다. 자동 수집을 수행했다고 가정하지 않습니다. 기본 snapshot은 수정 중인 현재 파일(`working_tree`)이며 커밋 기준도 선택할 수 있습니다.

로컬에 없는 프로젝트는 `prepare --git-url URL --revision BRANCH_OR_COMMIT` 또는 JSON의 `remote`로 가져옵니다. 원격 브랜치를 커밋 SHA로 고정하고 그 커밋의 파일을 수집합니다. 호스트 서비스는 `serve --git-url URL --revision REF` 또는 `DOCUMENT_GIT_URL`·`DOCUMENT_GIT_REF`를 사용합니다. [원격 Git 수집과 예제](docs/CLI.md), [고정 커밋 요청](examples/request-remote.json)을 참고하세요.

과거 기록은 다음 중 하나로 받습니다.

- `none`: 과거 기록을 조회하지 않았음을 명시합니다.
- `export`: 저장소 ID와 원문 좌표가 있는 로컬 JSON을 검증해 읽습니다.
- `agentmem`: 명시한 DB scope에서 `memory_search`, `memory_episode`, `memory_file`만 호출합니다. 서버 LLM·DB 쓰기 도구는 호출하지 않습니다. 연결 오류를 합성 자료로 대체하지 않습니다.

agentmem 서버를 사용할 때는 호스트의 서버 프로세스 환경에 `DOCUMENT_AGENTMEM_URL`, `DOCUMENT_MEMORY_SCOPE`, `DOCUMENT_REPO_ID`를 함께 설정합니다. 주소·scope·저장소 ID를 자동 추정하지 않습니다. 환경 설정 상세와 합성 export 예제는 [환경 안내](docs/HOSTS.md), [예제](examples/history.synthetic.json)에 있습니다. `.env`를 자동으로 읽지 않습니다.

호스트 경로의 결과는 기본 `PROJECT/docs/handoff/handoff-<고유ID>/`에 저장합니다. 새 결과만 만들며 기존 문서를 덮어쓰지 않습니다.

| 결과 | 내용 |
|---|---|
| `document.md` | 호스트가 작성한 Markdown |
| `evidence-packet.json`, `source-view.json` | 수집한 소스·시점·hash·모델 입력 SOURCE |
| `messages.json`, `prompt-metadata.json` | 실제 T3 입력과 프롬프트 이력 |
| `records/` | 인용 가능한 과거 기록과 Git 자료 |
| `validation.json`, `quality-review.json` | 목차·출처 검사와 사람 검토 항목 |
| `result.json`, `generation-settings.json` | 호스트·처리 상태·한계. 확인하지 않은 모델 ID·비용을 추정하지 않음 |
| `manifest.json` | 저장 완료 및 파일 hash 목록 |

`saved`는 수집·기계 검사·저장 완료를 뜻합니다. **문장 전체의 사실성·인용 관련성은 자동 검증하지 않으므로 항상 사람 검토가 필요합니다.** 대상 코드를 실행하거나 대상 테스트를 실행하지 않습니다. 현재 테스트 통과를 과거 기록에서 추론하지 않습니다.

출처는 실제 경로와 행을 인용합니다: `src/order.py:L10-L20`, 과거 자료는 출력 디렉터리의 `records/H001.txt:L1-L4`. 준비 후 원본이 바뀌면 저장을 거부합니다. 서버 재시작·취소·1시간 경과 후에는 다시 준비합니다. 동시에 준비 가능한 문서는 서버당 8개입니다.

개별 코드 파일 200KB, 로컬 입력 합계 400KB, 과거 기록 400KB·100항목, 프롬프트 150,000자 상한입니다. 필수 코드를 임의로 잘라 보내지 않습니다. 호스트 자체의 문맥·도구 응답 한도가 더 작으면 파일 범위를 줄여야 합니다. 전체 저장소 의미 검색·호출 그래프 분석은 제공하지 않습니다.

## 독립 CLI

API 없이 실제 자료 수집과 T3 준비를 확인할 수 있습니다.

```sh
document-agent prepare --repo-root PROJECT --question "주문 생성 흐름과 예외" --file src/order.py
```

독립 실행용 `generate`는 명시적으로 Claude API를 호출하는 별도 작성기입니다. 호스트 연동은 이 API나 별도 키를 요구하지 않습니다. [CLI/API 참고](docs/CLI.md)를 참고하세요.

팀원에게 보여줄 노트북 시연의 실행 절차·전용 자료는 로컬에만 준비합니다. 이 저장소에는 실제 공통 엔진·Pi 연결부·설치 문서와 유지보수에 필요한 테스트를 둡니다.

## 개발·배포 검사

```sh
python -B tools/run_checks.py --output verification/unit-new
node --test adapters/pi/tests/*.test.mjs
python -m pip wheel --no-deps --wheel-dir dist .
```

Pi 연결 테스트는 Node와 이 배포본이 설치된 Python이 필요합니다. `DOCUMENT_TEST_PYTHON`으로 설치한 Python 실행 파일을 지정할 수 있습니다. HTTP 응답 대역·고정 Markdown은 **테스트 안에서만** 사용합니다. 실제 호스트나 실제 모델 품질 검증으로 집계하지 않습니다. CI는 설치 가능한 소스와 Python·Pi 연결 검사를 실행합니다.

배포에는 소스·얇은 연결부·테스트·합성 fixture·설치 문서를 포함합니다. 키·개인 설정·실제 대화·DB·데이터셋·생성 문서·실행 로그·런타임·가상환경은 포함하지 않습니다. 원본 작업과 이전 이력은 로컬에 보존합니다. [배포 원칙과 이관](docs/DEPLOYMENT.md).
