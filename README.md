# PIPE CHECKKK

AIoT 기반 하수관로 점검 우선순위 산정 및 자율 점검 시스템

## 프로젝트 구성

- frontend: React 19 + Vite
- backend: FastAPI
- database: MongoDB 7
- AI Agent: Python 3.11
- AI Detection: YOLO11
- Infra: Docker Compose + Jenkins + Nginx
- Edge: Raspberry Pi 5

## 디렉터리

frontend/    관제 웹
backend/     Cloud API 및 우선순위 엔진
ai/          AI Agent / YOLO / 3DGS
embedded/    로봇 제어 및 Odometry
hardware/    로봇 3D 모델
infra/       Docker / Jenkins / Nginx
exec/        포팅 매뉴얼 및 시연 관련 산출물

## Cloud 서비스 빌드

1. 환경변수 생성

cp infra/docker/.env.example infra/docker/.env

2. infra/docker/.env 값 설정

3. Docker Build & Run

GIT_COMMIT=$(git rev-parse --short HEAD) \
docker compose \
-f infra/docker/docker-compose.prod.yml \
up -d --build

## Frontend 개별 빌드

cd frontend
npm ci
npm run lint
npm test
npm run build

## Backend 개별 실행

cd backend/cloud_api

python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env

uvicorn app.main:app --host 0.0.0.0 --port 8001

## AI Agent

자세한 설치 방법:

ai/AIAgent/SETUP_GUIDE.md