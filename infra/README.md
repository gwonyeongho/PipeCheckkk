# 배포 구조 (Docker · Jenkins)

## 전체 아키텍처

```text
외부 Nginx (EC2, SSL 종료 — infra/nginx/i15c102.conf.example)
├─ /        → 127.0.0.1:3000  (frontend 컨테이너: React 19 + Vite, nginx:alpine)
├─ /api/    → 127.0.0.1:8001  (cloud-api 컨테이너: FastAPI, uvicorn :8000)
└─ /media/  → 127.0.0.1:8001  (cloud-api 컨테이너, 결함 이미지)

cloud-api ── depends_on(healthy) ──> mongodb (내부 네트워크, 포트 미노출)
```

`/media/` 라우트는 반드시 있어야 한다. 결함 이미지 URL은 `/api/media/...`가 아니라
`/media/defects/...`다 (FastAPI가 `/api` 밖에 `StaticFiles`로 마운트, 프론트의
`resolveMediaUrl`도 `${origin}/media/...`를 생성). 이 라우트가 빠지면 API는
정상인데 결함 사진만 전부 404가 나서 배포 직후엔 잘 드러나지 않는다.

## 폴더 구조

```text
frontend/
├─ Dockerfile        # multi-stage: node:20-alpine 빌드 → nginx:alpine 서빙
├─ .dockerignore
├─ nginx.conf         # 정적 파일 + SPA 폴백 + client_max_body_size 12m
└─ (기존 프론트 코드)

backend/cloud_api/
├─ Dockerfile         # 기존 유지
└─ (기존 FastAPI 코드)

infra/
├─ docker/docker-compose.prod.yml
├─ jenkins/Jenkinsfile
└─ nginx/i15c102.conf.example
```

Dockerfile은 각 소스 폴더 옆에 둔다. `infra/`로 옮기면 빌드 컨텍스트를 저장소
루트로 잡아야 하고, 그러면 `ai/3d_gsplat` 등 무관한 대용량 디렉터리까지 빌드
컨텍스트로 전송된다.

## Docker Compose 서비스 (`infra/docker/docker-compose.prod.yml`)

| 서비스 | 빌드 컨텍스트 | 포트 | 비고 |
|---|---|---|---|
| `frontend` | `../../frontend` | `127.0.0.1:3000:80` | 정적 서빙 |
| `cloud-api` | `../../backend/cloud_api` | `127.0.0.1:8001:8000` | `env_file: ../../backend/cloud_api/.env` |
| `mongodb` | (이미지 `mongo:7.0`) | 미노출 | `depends_on` healthy 대기 |

볼륨은 두 개뿐이다: `mongodb_data:/data/db`, `media_data:/app/media`(결함 이미지).
보고서 PDF는 요청 시 메모리에서 렌더 후 바로 반환되고, LLM 요약은 MongoDB의
`reports` 문서에 저장되므로 별도 볼륨이 필요 없다.

### 서버 실행 명령

```bash
docker-compose -f infra/docker/docker-compose.prod.yml up -d --build --remove-orphans
```

## Jenkins

### Script Path 변경 (수동 작업 필요)

`backend/Jenkinsfile` → `infra/jenkins/Jenkinsfile`

Jenkins Job 설정(Pipeline → Definition → Script Path)에서 **직접 경로를 바꿔야
한다.** 파일만 옮기고 Job 설정을 그대로 두면 파이프라인이 옛 경로를 찾다가 실패한다.

### 파이프라인 단계

1. Checkout
2. Frontend Verify — `npm ci` → `npm run lint` → `npm run test` (브라우저 불필요, 소스 문자열 검증 방식)
3. Backend Sanity Check — venv 생성 + 의존성 설치 + `python -m compileall app` + import 검사
4. (develop 브랜치) Jenkins Credentials로 `backend/cloud_api/.env` 생성 후 Compose 빌드/기동, Health Check

### 필요한 Jenkins Credentials

| ID | 종류 | 용도 |
|---|---|---|
| `cloud-api-env-file` | Secret file | `backend/cloud_api/.env` 전체 내용 (`.env.example`의 키를 실제 값으로 채운 파일) |

### Health Check

```text
http://127.0.0.1:3000/                 → 200
http://127.0.0.1:8001/api/health       → 200
```

## `.env` 준비 (로컬/서버 공통)

```bash
cp backend/cloud_api/.env.example backend/cloud_api/.env
# .env에 MONGODB_URL, MONGODB_DB_NAME, LLM_API_KEY 등 실제 값 입력
```

## 배포 후 확인

```bash
curl -i http://127.0.0.1:3000/
curl -i http://127.0.0.1:8001/api/health
docker-compose -f infra/docker/docker-compose.prod.yml ps
```

## 롤백

현재 구조는 이미지 태깅을 하지 않는다. `up -d --build`가 같은 태그(`latest`)를
덮어쓰므로, 이전 이미지로 되돌리는 방식의 롤백은 불가능하다. 롤백이 필요하면
`git revert`로 문제된 커밋을 되돌린 뒤 파이프라인을 다시 돌려 재배포한다.

## 향후 개선 항목

* **MongoDB 자격증명 외부화** — 현재 `sewer_user` / `sewer_password`가
  `docker-compose.prod.yml`에 평문으로 커밋되어 있다. 내부망이고 MongoDB 포트가
  노출되지 않아 실질 위험은 낮지만, 바꾸려면 `MONGODB_URL` 문자열 안의 비밀번호도
  함께 수정해야 하므로 이번 작업 범위에서는 그대로 두었다.
* **이미지 태깅 기반 롤백** — 커밋 SHA 등으로 이미지를 태깅하면 `git revert` 없이
  이전 이미지로 즉시 롤백할 수 있다.

## 미검증 항목

* **EC2의 docker compose 버전** — 기존 Jenkinsfile은 `docker-compose`(v1, 하이픈)
  바이너리 존재만 확인한다. 새 Jenkinsfile도 이 방식을 그대로 유지했다. EC2에
  v1이 설치되어 있는지, 아니면 `docker compose`(v2, 플러그인)만 있는지 직접
  확인이 필요하다. v2만 있다면 Jenkinsfile의 `docker-compose` 호출부를
  `docker compose`로 바꿔야 한다.
* **`docker compose ... build` 실제 빌드 결과** — 로컬 환경에 Docker 데몬이
  없어 실제 이미지 빌드는 실행하지 못했다. `docker compose config`로 설정
  파일의 문법적 유효성만 확인했다.
