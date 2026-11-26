# 독립 CLI

Python 패키지를 설치한 환경에서 `document-agent` 또는 `python -m document_agent`로 실행합니다. Pi·Codex의 호스트 모델 경로는 [HOSTS.md](HOSTS.md)를 따릅니다.

## 자료 준비

```sh
document-agent prepare --repo-root PROJECT --question "주문 생성 흐름과 예외" --file src/order.py
```

이 명령은 실제 자료·SOURCE·T3 입력을 새 출력 폴더에 저장하며 모델을 호출하지 않습니다. 대상 파일을 생략하면 키워드 기반 탐색을 하고 모호하면 후보 확인을 요청합니다. `--snapshot-mode commit --revision HEAD`는 커밋된 코드 기준, 기본 working_tree는 현재 파일 기준입니다. `--output-dir`로 새 출력 위치를 지정할 수 있습니다.

Spec·테스트·이력을 함께 지정하려면 `--request REQUEST.json`을 사용합니다. 요청 파일의 repo_root·history.path·output_dir는 요청 파일 기준 상대경로이며 target.files·sources.path는 대상 저장소 기준입니다. `--request`와 직접 입력 옵션을 함께 사용하지 않습니다. [요청 예제](../examples/request.json), [이력 예제](../examples/request-history.json).

## 원격 Git 코드 수집

로컬에 없는 프로젝트는 Git URL과 브랜치·태그·커밋을 지정합니다. 파일을 생략하면 가져온 커밋 안에서 기능명·질문의 키워드와 식별자로 대상을 탐색하며, 비슷한 후보가 있으면 확인을 요청합니다.

```sh
document-agent prepare --git-url https://github.com/OWNER/REPO.git --revision main --question "결제 취소 흐름과 예외" --output-dir outputs/remote-01
document-agent prepare --request examples/request-remote.json
```

`prepare`는 모델을 호출하지 않습니다. 이 명령은 실제 원격 Git에 접속합니다. 오프라인 Mock 검사는 별도로 수행합니다.

JSON에서는 `repo_root` 대신 `remote: {"url": "...", "ref": "main"}`를 지정하고 `snapshot.mode=commit`을 사용합니다. ref를 생략하면 원격 HEAD를 가져옵니다. HTTPS·SSH URL을 지원하며 비공개 저장소는 호스트의 Git 자격 증명·SSH 인증이 필요합니다. URL에 비밀번호·토큰을 넣지 않습니다.

요청별 별도 Git 객체 저장소에 깊이 5로 fetch하고, 실제 커밋 SHA를 확정한 뒤 모든 코드·추가 소스를 같은 커밋의 blob으로 읽습니다. 저장소 checkout·submodule·대상 코드 실행은 하지 않습니다. 원격 연결 실패를 로컬 코드로 대체하지 않습니다. 저장소 URL·요청 ref·확정 SHA·파일 hash와 GitHub blob 링크를 근거에 저장합니다. 얕은 이력이므로 전체 변경 이력을 수집한 결과는 아닙니다.

직접 입력 CLI의 임시 Git 저장소는 명령 종료 시 정리합니다. 영구 JSON 요청의 객체 저장소는 요청 파일 옆 `.document-agent/git/`에 남으며 재실행할 때 다시 fetch합니다. 결과 파일의 코드 원문은 별도로 보존합니다.

호스트 서비스도 같은 수집기를 사용합니다.

```sh
document-agent serve --repo-root LOCAL_OUTPUT_PROJECT --git-url https://github.com/OWNER/REPO.git --revision main --host codex
```

이때 `--repo-root`는 결과를 저장할 로컬 작업 폴더이며 코드 입력은 원격 저장소입니다. Pi 연결부를 포함한 `serve` 프로세스에서는 `DOCUMENT_GIT_URL`, `DOCUMENT_GIT_REF`로 같은 설정을 전달할 수 있습니다. MCP 도구 인자로 임의 원격 URL을 지정하지 않고 서비스 시작 설정을 사용합니다.

## 명시적 Claude API 생성

```sh
document-agent generate --request REQUEST.json --model MODEL
```

현재 프로세스의 `ANTHROPIC_API_KEY`를 사용합니다. `.env`를 자동으로 읽지 않으며 키를 요청 파일에 넣지 않습니다. `--max-tokens`, `--timeout`, `--context-tokens`로 예산을 지정합니다. 모델 접근 권한과 실제 문맥 용량을 확인해야 하며, 알 수 없는 모델의 문맥 예산은 명시해야 합니다.

기본 모델은 기존 API 작성기의 claude-haiku-5-5, 출력 상한 4096토큰, timeout 120초입니다. 호출은 한 번이며 자동 재시도하지 않습니다. 호스트 경로는 이 API를 요구하지 않습니다. Claude Code 실제 검증은 이번 범위에서 보류했습니다.

## 결과

새 출력 디렉터리에 원문 근거·T3 입력·문서·기계 검사·검토 양식·manifest를 기록합니다. 기존 결과를 덮어쓰지 않습니다. 종료 0은 해당 단계의 기계 처리·저장 완료, 2는 문서가 있으나 검사 실패 또는 불완전 생성, 1은 입력·호출·저장 실패입니다. prepare의 종료 0은 문서 생성 완료를 뜻하지 않습니다.

행·목차 검사는 문장의 의미적 사실성을 증명하지 않습니다. 현재 대상 테스트를 실행하지 않으며 과거 성공을 현재 성공으로 승격하지 않습니다. 저장 결과와 미확인 사항은 [구현 상태](IMPLEMENTATION_STATUS.md)를 참고하세요.
