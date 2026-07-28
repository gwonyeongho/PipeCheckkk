# 스마트 하수관로 관리 시스템

React 19, TypeScript, Vite 기반 프런트엔드입니다.

## 로컬 실행

```powershell
npm.cmd install
npm.cmd run dev
```

API 연동 설정은 [.env.example](./.env.example)을 참고합니다.

Mock 모드:

```env
VITE_USE_MOCK=true
```

FastAPI 모드:

```env
VITE_API_BASE_URL=/backend-api
VITE_WS_URL=wss://i15c102.p.ssafy.io
VITE_USE_MOCK=false
```

상세한 FastAPI, Postman, Docker 검증 절차는
[FASTAPI_INTEGRATION.md](./FASTAPI_INTEGRATION.md)를 참고하세요.
