# 공통 배포본 0.3.0rc1 구현·검증 상태

기준일: 2026-11-19 (Asia/Seoul). **배포 후보이며 실제 호스트·모델 수용 완료로 표시하지 않습니다.** 사용자 추가 지시에 따라 Claude Code 실제 검증은 보류하고 Pi·Codex를 우선합니다. 이전 실험 기록은 로컬에만 보존합니다.

## 구현

| 구성 | 역할 |
|---|---|
| `collection.py`, `history/`, `prompts.py` | 실제 코드·Git·Spec/테스트·과거 자료 수집과 T3 준비 |
| `host.py` | 호스트에 독립적인 준비·완료·취소 세션, 소스 변경 재검사 |
| `mcp.py`, `host-tools.json` | Claude Code·Codex가 직접 호출하는 MCP stdio 도구 |
| `adapters/pi/` | 설치한 Python에서 도구·스키마를 읽는 Pi 연결부 |
| `pipeline.finish_generation` | 호스트 Markdown과 기존 Claude API가 공유하는 검사·저장 경로 |
| `history/agentmem.py` | 기존 읽기 연동 제약을 이식한 Python 어댑터, 서버 모델·DB 쓰기 호출 없음 |

Python·JavaScript에 문서 엔진을 중복 유지하지 않습니다. Pi의 JavaScript는 프로세스·도구 전달만 맡습니다. 기존 웹 Mock 앱·자체 라우터는 이 배포본에 없습니다. Mock HTTP·고정 Markdown·scripted provider는 테스트 전용입니다.

## 이번에 확인한 범위

- Python 검사 **94개: 93개 통과, 실패 0개, 링크 생성 권한 제한으로 1개 생략**. 실제 임시 Git·파일 수집, export, agentmem HTTP 응답 대역, 세 호스트의 같은 엔진 사용, MCP stdio 자식 프로세스, 원본 변경 거부·덮어쓰기 방지·오류 저장·만료를 포함합니다. 검사 중 네트워크를 차단했습니다.
- Node 연결 검사 **2/2 통과**. 실제 Python 서비스에서 스키마를 읽고 준비 → 완료 → 파일 저장까지 확인했습니다. Python 설치 오류와 중복 완료도 확인했습니다.
- 새 가상환경에 wheel을 설치한 뒤 원래 프로젝트 밖에서 isolated Python으로 prepare·HTTP 대역 generate·실제 MCP stdio를 확인했습니다. 출처·manifest hash와 패키지 설치 위치를 확인했습니다. HTTP 대역 및 고정 Markdown을 실제 모델 실행으로 집계하지 않았습니다.
- **실제 Pi 1.5.2**에서 배포본 Python을 호출해 `document_prepare` → `document_complete` → 공통 검사·저장까지 확인했습니다. 모델은 scripted fixture이며 실제 모델 호출 0회, Node 외부 통신 시도 0회였습니다. 첫 검사에서는 합성 대상 폴더가 상위 저장소 안에 있어 repo-root 검사가 거부했습니다. 합성 폴더를 독립 Git 저장소로 만들어 다시 확인했으며 제품의 경계 검사를 완화하지 않았습니다.
- 현재 **Codex 작업 세션**에서 설치본 MCP 서버를 직접 구동해 실제 ArtifactStore 소스를 수집하고, 현재 모델이 SOURCE로 작성한 772어절 문서를 complete 도구로 검사·저장했습니다. 기계 검사 통과와 manifest를 확인했습니다. 고정 Markdown 응답 대역이 아니며 별도 외부 모델 세션도 실행하지 않았습니다. Codex CLI·IDE의 서버 등록·자동 도구 선택 검증과는 구분합니다. 원문·검사 결과는 로컬 검증 폴더에만 보존합니다.
- 실제 코드 확인 중 추적되지 않는 파일의 빈 Git 출력을 출처로 만들 수 있음을 확인했습니다. 빈 자료는 근거로 만들지 않고 GIT_TARGET_HISTORY_EMPTY로 표시하도록 수정하고 임시 Git 회귀 검사를 추가했습니다.
- wheel/sdist의 소스 일치·필수 파일·비배포 자료·키 패턴·로컬 경로 패턴 검사를 수행합니다. 패턴 검사는 모든 비밀정보 탐지를 보장하지 않습니다. 최종 archive hash와 실행별 증거는 배포에서 제외한 로컬 검증 기록을 기준으로 합니다.

원본 Python MVP·JavaScript 구현·이전 커밋은 작업 전 백업으로 보존했습니다. 기존 159개 Python 실험 또는 127개 JavaScript 검사 수를 새 배포본 통과 수에 합산하지 않습니다.

## 남은 수용 조건

- Codex CLI·IDE의 실제 로그인 세션에서 자연어 요청 → 준비 → 실제 모델 작성 → 완료·출처 대조 확인. Codex의 등록 명령 형식은 설치된 CLI help와 공식 문서로 확인했으나 설정을 전역 변경하거나 새 모델 세션을 실행하지 않았습니다. Claude Code 실제 검증은 사용자 요청으로 이번 범위에서 제외했습니다.
- Pi 실제 모델과 팀 Pi 0.73.1의 종단 실행. Pi 1.5.2 scripted 검사는 도구 연동 증거이며 실제 의도 판단·문서 품질의 증거가 아닙니다.
- 운영 agentmem 서버와 읽기 연동. 어댑터는 구현·응답 대역 검사를 완료했지만 운영 서버에 접속하거나 DB를 수정하지 않았습니다.
- 실제 생성 문서의 정상 흐름·예외·핵심 위치·출처 의미 검토. 기존 0.2.x API 생성 한 건의 품질 미완료 기록을 이번 버전의 성공으로 재사용하지 않았습니다.

dev에는 실제 공통 구현과 설치·테스트·문서를 반영하고, 위 호환성·품질 검증의 남은 범위를 명시합니다. 노트북 시연 자료를 배포 구현으로 올리지 않으며 공개 패키지 레지스트리 게시도 별도 작업입니다. [배포 기준](DEPLOYMENT.md), [호스트 연결](HOSTS.md), [실제 문서 검토 기준](quality-checklist.md)을 따릅니다.
