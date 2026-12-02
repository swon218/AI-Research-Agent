# Research Lab

Google ADK와 LangGraph의 조사 과정과 결과를 한 화면에서 비교하는 한국어 리서치 워크스페이스입니다. 비교 모드에서는 시작 질문을 한 번 입력하고, 두 패널에서 확인 답변과 조사 결과를 각각 확인할 수 있습니다.

## Windows에서 실행

Node.js 22.12 이상 또는 20.19 이상, npm, uv가 필요합니다.

### 처음 설치

```powershell
Set-Location -LiteralPath 'D:\AI Research Agent'
$env:UV_CACHE_DIR = Join-Path $PWD '.uv-cache'
$env:UV_PYTHON_INSTALL_DIR = Join-Path $PWD '.uv-python'
if (-not (Test-Path -LiteralPath 'backend/.env')) { Copy-Item -LiteralPath 'backend/.env.example' -Destination 'backend/.env' }
uv sync --project backend --locked --python 3.12
npm.cmd --prefix frontend ci
```

### 로그인 계정 등록

본인과 교수님이 함께 사용할 계정 하나를 터미널에서 등록합니다. 원하는 아이디를 입력하고 6–256자의 비밀번호를 두 번 입력합니다. 아이디에는 영문자, 숫자, 마침표, 밑줄, 하이픈을 쓸 수 있습니다. 입력하는 비밀번호는 화면에 표시되지 않습니다.

```powershell
Set-Location -LiteralPath 'D:\AI Research Agent\backend'
.\.venv\Scripts\python.exe -m app.auth_cli
Set-Location ..
```

두 사람이 같은 아이디와 비밀번호로 동시에 로그인해 같은 대화와 보고서를 볼 수 있습니다. 로그아웃은 해당 브라우저의 세션만 종료합니다. 계정 등록 명령을 다시 실행하면 아이디와 비밀번호가 갱신되고 모든 로그인 세션이 해제됩니다.

이전 버전에서 `owner` 계정을 등록했다면 기존 아이디와 비밀번호를 그대로 사용합니다. 업데이트한 백엔드를 시작하면 별도로 등록했던 `professor` 계정과 해당 로그인 세션이 정리됩니다.

### 웹과 백엔드 함께 실행

프로젝트 루트의 PowerShell에서 실행합니다.

```powershell
npm.cmd start
```

- 프론트엔드 [127.0.0.1:5173](http://127.0.0.1:5173)
- 백엔드 상태 [127.0.0.1:8000/api/health](http://127.0.0.1:8000/api/health)
- 종료하려면 `Ctrl+C`를 누릅니다. Windows에서 배치 작업 종료를 묻는 메시지가 나오면 `Y`를 입력합니다.

`backend/.env`에서 `GOOGLE_API_KEY`와 `TAVILY_API_KEY`를 설정합니다. `GOOGLE_MODEL`의 기본값은 `gemini-3.5-flash-lite`입니다. `DATABASE_PATH`, `ALLOWED_ORIGINS`, `RUN_TIMEOUT_SECONDS`, `AUTH_COOKIE_SECURE`는 선택 설정입니다. 로그인하면 키가 비어 있어도 사이트와 두 Graph를 확인할 수 있습니다. 로그인 후 상태의 `ready`는 키 설정 유무를 나타냅니다. 유효성은 실행할 때 확인합니다.

환경 변수를 바꾼 뒤 서버를 재시작합니다. 함께 실행하는 명령은 Vite의 `/api` 프록시를 사용하며 백엔드를 로컬 8000번 포트에 연결합니다. 운영 환경의 HTTPS와 인증 설정은 [배포 준비](docs/deployment.md)를 참고합니다.

## 검증

```powershell
Set-Location -LiteralPath 'D:\AI Research Agent\backend'
.\.venv\Scripts\python.exe -m pytest -q
Set-Location -LiteralPath 'D:\AI Research Agent\frontend'
npm.cmd run build
```

테스트는 실제 ADK와 LangGraph 실행기, 임시 SQLite 파일, 공통 Gemini 응답 fixture, Tavily HTTP fixture를 사용합니다. [시연 시나리오](docs/demo-scenario.md)에 외부 호출 없는 브라우저 시연과 별도의 실제 API 확인 절차가 있습니다.

## 교재와 구현 범위

교재 예제의 플래너 → 리서처 → 작가 역할, 확인 질문과 조사 브리프 필드, 검색 방식, 보고서 형식을 참고했습니다. 교재 원본은 별도 실습 프로젝트에 있습니다. 비교 사이트에서 실행하는 코드는 `backend/adk_agent/agent.py`와 `backend/langgraph_agent/agent.py`에 있습니다.

교재 공개 저장소는 확인 시점에 라이선스 메타데이터가 비어 있었고 `/license` 조회는 404였습니다. 비교 사이트는 교재의 역할과 필드 계약을 참고해 별도로 작성한 프롬프트, Tavily 어댑터, 상태 분기, API, Graph, 웹 UI로 구성됩니다. [교재 예제 저장소](https://github.com/lhseokool/agentic-ai-code)

## 문서

- [실행 구조와 API](docs/architecture.md)
- [비교 기준과 지표](docs/comparison.md)
- [시연 시나리오](docs/demo-scenario.md)
- [Vercel과 Linux VPS 배포 준비](docs/deployment.md)
