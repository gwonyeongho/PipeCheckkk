# 스마트 하수관로 관리 시스템

React 19, TypeScript, Vite 기반 PipeCheckkk 관제 대시보드입니다.

## 주요 기능

- Raspberry Pi 카메라 및 YOLO 실시간 영상
- AI Agent 연결 상태, 미션, 주행·센서 정보 표시
- FastAPI 세션·결함·보고서 조회
- 점검 로봇 및 승인 운영자 선택
- 결함 검토와 점검 보고서 관리

## 로컬 실행

```bash
npm install
npm run dev
```

기본 개발 서버 주소는 `http://localhost:3000`입니다.

환경 설정은 [.env.example](./.env.example)을 참고하여 `.env`에 작성합니다.

## Backend 모드

```env
VITE_API_BASE_URL=/backend-api
VITE_USE_MOCK=false
```

Mock 데이터로 실행하려면 다음과 같이 설정합니다.

```env
VITE_USE_MOCK=true
```

FastAPI, Postman, Docker 검증 절차는
[FASTAPI_INTEGRATION.md](./FASTAPI_INTEGRATION.md)를 참고하세요.

## 카메라 및 Agent

```env
VITE_CAMERA_STREAM_URL=http://192.168.100.246:8081/stream.mjpg
VITE_CAMERA_HEALTH_URL=http://192.168.100.246:8081/health
VITE_AGENT_API_URL=http://127.0.0.1:8000
VITE_AGENT_WS_URL=ws://127.0.0.1:8000/ws/events
VITE_YOLO_STREAM_URL=http://127.0.0.1:8000/api/vision/yolo-stream.mjpg
```

## 검증

```bash
npm run lint
npm test
npm run build
```
