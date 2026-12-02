# 배포 준비

## Linux VPS

본인과 교수님은 하나의 로그인 계정을 사용합니다. 두 사람 모두 같은 대화 목록에서 실행과 삭제를 할 수 있습니다. 계정과 브라우저별 세션은 SQLite에 저장됩니다. 프록시에서 요청 본문 크기와 SSE 동시 연결을 제한합니다.

1. 코드 배포 디렉터리를 `/opt/research-lab`으로 정하고 시스템 사용자 `research-lab`을 준비합니다.
2. VPS에 uv를 설치한 뒤 백엔드의 빈 가상환경을 구성합니다.

```bash
cd /opt/research-lab/backend
uv sync --locked --no-dev --python 3.12
```

3. `/etc/research-lab/backend.env`에 키를 기록하고 파일 접근을 제한합니다. `DATABASE_PATH=/var/lib/research-lab/workspace.sqlite3`, `ALLOWED_ORIGINS=https://research.example.com`, `GOOGLE_MODEL=gemini-3.5-flash-lite`를 실제 값으로 지정합니다. systemd 예제는 `AUTH_COOKIE_SECURE=true`를 설정합니다. `DATABASE_PATH`의 상위 경로는 서비스 사용자가 쓸 수 있어야 합니다. DB·ADK 세션·LangGraph 체크포인트 파일은 배포 경로와 분리하고, 백업은 서비스 정지 후 세 파일을 함께 복사하거나 SQLite 온라인 백업을 사용합니다. DB와 백업 파일은 웹에서 제공하는 디렉터리 바깥에 보관합니다.
4. `deploy/research-agent.service`의 경로와 사용자를 확인한 뒤 systemd에 등록합니다.

```bash
sudo install -m 644 /opt/research-lab/deploy/research-agent.service /etc/systemd/system/research-agent.service
sudo systemctl daemon-reload
sudo systemctl enable --now research-agent
sudo systemctl status research-agent --no-pager
curl -fsS http://127.0.0.1:8000/api/health
```

5. 백엔드 디렉터리에서 실제 서비스의 DB 경로를 지정해 공유 계정을 등록합니다. 원하는 아이디와 6–256자의 비밀번호를 대화형으로 입력합니다.

```bash
sudo -u research-lab env DATABASE_PATH=/var/lib/research-lab/workspace.sqlite3 .venv/bin/python -m app.auth_cli
```

systemd의 재시작은 서비스를 복구합니다. 앱은 저장된 대화·보고서·확인 대기를 복원하고 재시작 당시 진행 중인 조사는 중단으로 기록합니다. 응답 대기 중인 실행은 해당 패널에서 답변을 제출해 이어갈 수 있습니다.

## HTTPS와 SSE

같은 HTTPS 주소에서 빌드한 웹 화면과 `/api/`를 제공하는 구성이 가장 단순합니다. 이 경우 `VITE_API_BASE_URL`은 비워 둡니다. 외부에서 Uvicorn 포트에 직접 닿지 않도록 하고, 대화 SSE 경로의 응답 버퍼링과 캐시를 끕니다. Nginx 예제는 TLS가 적용된 서버 블록 내부에 넣습니다. `proxy_read_timeout`은 10초 하트비트보다 길게 둡니다. 다음 예제는 Nginx가 인터넷에 직접 연결된 경우의 클라이언트 주소 설정을 사용합니다.

```nginx
location /api/ {
    proxy_pass http://127.0.0.1:8000;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_buffering off;
    proxy_cache off;
    proxy_read_timeout 75s;
    gzip off;
    client_max_body_size 64k;
}
```

## Vercel

저장소를 준비하고 프론트엔드 프로젝트의 루트 디렉터리를 `frontend`로 지정합니다. Vite 프리셋을 사용하고 설치 명령 `npm ci`, 빌드 명령 `npm run build`, 출력 디렉터리 `dist`를 지정합니다. 백엔드 주소를 직접 연결할 때는 `research.example.com`과 `api.example.com`처럼 같은 사이트의 HTTPS 커스텀 도메인을 사용합니다. `VITE_API_BASE_URL`에는 API origin을, 백엔드 `ALLOWED_ORIGINS`에는 웹 origin을 넣습니다. 세션 쿠키는 `SameSite=Lax`를 사용하므로 일반 `vercel.app` 주소와 무관한 VPS 도메인을 조합할 경우 웹 주소를 기준으로 `/api` 프록시를 구성하고 SSE가 끊기지 않는지 확인합니다.

배포 후 브라우저에서 로그인, 비교 실행, SSE 수신, 확인 답변 제출, 새로고침 후 저장 결과, 로그아웃을 확인합니다. Google 및 Tavily 키는 백엔드 환경 파일에 둡니다.
