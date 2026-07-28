# FastAPI 연동 가이드

## 모드 전환

```env
VITE_API_ORIGIN=https://i15c102.p.ssafy.io
VITE_API_BASE_URL=/backend-api
VITE_WS_URL=wss://i15c102.p.ssafy.io
VITE_USE_MOCK=false
VITE_DEFAULT_DISTRICT_ID=1
VITE_DEFAULT_PRIORITY_SCORE_ID=1
```

로컬 `npm run dev`에서는 Vite가 `/backend-api/*` 요청을
`https://i15c102.p.ssafy.io/api/*`로 전달한다. 브라우저는 동일 출처인
`localhost:3000`에 요청하므로 배포 API에 로컬 Origin CORS 허용이 없어도
개발 중 데이터를 조회할 수 있다. 이 프록시는 production build에는 포함되지
않는다.

- `true`: 기존 목 보고서·결함·로봇 시뮬레이션 사용
- `false`: 확정된 FastAPI REST API 사용
- MongoDB URI와 비밀번호는 프런트에 넣지 않는다.
- 환경변수를 바꾸면 Vite를 재시작한다.

## 연결된 FastAPI 경로

```text
GET   /api/sessions
GET   /api/sessions/:id
POST  /api/sessions
PATCH /api/sessions/:id
POST  /api/sessions/:sessionId/captures
GET   /api/sessions/:sessionId/drive-logs
POST  /api/sessions/:sessionId/drive-logs
GET   /api/sessions/:sessionId/defects
PATCH /api/defects/:id
GET   /api/reports
POST  /api/sessions/:sessionId/reports
GET   /api/operators
GET   /api/robots
GET   /api/sessions/:sessionId/reconstructions
POST  /api/sessions/:sessionId/reconstructions
PATCH /api/reconstructions/:id
```

현재 배포 OpenAPI에 없는 로봇 실시간 상태와 이미지 바이너리 업로드·조회
API는 호출하지 않는다. 수동 캡처는 기존 로컬 PNG 저장 후 반환받은 경로를
`snapshot_path`로 결함 생성 API에 기록한다. 운영 배포에서는 백엔드가 접근
가능한 공용 미디어 저장소 또는 업로드 API가 추가되어야 한다.

API 모드의 앱 시작 순서:

1. 세션·보고서·운영자·로봇 목록 조회
2. 세션별 결함·주행 로그 조회
3. 실시간 점검 시작 시 세션 생성
4. Adapter를 통해 기존 UI 타입으로 변환

실시간 점검 시작 시 세션을 생성하고 서버 ID를 보관한다. 활성 세션 동안
3초마다 로봇 상태, 주행 로그, 결함을 조회한다. 종료 시 세션 상태를
`completed`로 변경한다.

보고서 화면은 `/reports`와 해당 세션의 결함·주행 로그를 조합한다. API에 없는
지역명은 `district_id`, 건강도와 등급은 결함 심각도를 기반으로 계산한다.

서버 DTO의 ID는 `number`, 필드명은 `snake_case`로 처리한다. 기존 UI의
문자열 ID와 camelCase 모델은 Adapter 경계에서만 변환한다.

## Postman 검증

환경변수:

```text
baseUrl  = https://i15c102.p.ssafy.io/api
sessionId =
defectId =
```

순서:

1. `GET {{baseUrl}}/sessions`
2. `GET {{baseUrl}}/operators`
3. `GET {{baseUrl}}/robots`
4. `POST {{baseUrl}}/sessions`
4. `GET {{baseUrl}}/sessions/{{sessionId}}`
5. `GET {{baseUrl}}/sessions`
6. `GET {{baseUrl}}/sessions/{{sessionId}}/drive-logs`
7. `GET {{baseUrl}}/sessions/{{sessionId}}/defects`
8. `PATCH {{baseUrl}}/defects/{{defectId}}`
9. `GET {{baseUrl}}/reports`
10. `PATCH {{baseUrl}}/sessions/{{sessionId}}`
10. Docker 재시작 후 다시 조회

세션 ID 저장:

```javascript
const body = pm.response.json();
if (typeof body.id === "number") {
  pm.environment.set("sessionId", String(body.id));
}
```

결함 ID 저장:

```javascript
const body = pm.response.json();
const rows = Array.isArray(body)
  ? body
  : body.content ?? body.items ?? body.results ?? [];
if (typeof rows[0]?.id === "number") {
  pm.environment.set("defectId", String(rows[0].id));
}
```

확인 사항:

- ID가 실제로 number인지
- 요청·응답이 snake_case인지
- enum 대소문자
- ISO 8601 날짜
- 배열 또는 `content/items/results`
- 스냅샷 Content-Type
- FastAPI `detail` 오류 형식

## FastAPI 자동 문서

```text
https://i15c102.p.ssafy.io/docs
https://i15c102.p.ssafy.io/redoc
https://i15c102.p.ssafy.io/openapi.json
```

실제 `/docs`가 ERD와 다르면 `/docs`와 Postman 응답을 우선하고
`src/types/api.ts`와 Adapter를 수정한다.

## CORS

현재 Vite 실행 포트는 `3000`이므로 FastAPI가 다음 Origin을 허용해야 한다.

```text
http://localhost:3000
```

Vite 기본 포트로 바꾸면 `http://localhost:5173`도 허용한다. Postman만
성공하고 브라우저가 실패하면 CORS를 먼저 확인한다.

## Docker

```powershell
docker compose up -d --build
docker compose ps
docker compose logs -f
```

MongoDB 데이터 유지 확인은 세션 생성·수정 후 컨테이너를 재시작하고 다시
조회하는 방식으로 한다. 데이터가 필요하면 `docker compose down -v`를
사용하지 않는다.

## 추가로 필요한 백엔드 명세

- WebSocket 실제 URL과 인증
- `type/event`, `data/payload` 중 실제 메시지 envelope
- 영상 프레임 Base64/Binary 여부
- 세션 생성 Pydantic 모델
- 세션 생성에 사용할 실제 district_id/robot_id 선택 API
- 로봇 속도·거리 필드
- 보고서 API
- 결함 상태·조치 유형 수정 API
- 캡처 업로드 및 미디어 URL 정책

명세 확정 전 `src/api/realtime.ts`에는 인터페이스만 유지한다.

## 현재 ERD에 없는 프론트 데이터

- 결함별 접근 전·포착·통과 타임라인
- 보고서 지역명·건강도·등급의 직접 저장값
- 캡처 업로드 API
- WebSocket 실시간 영상·제어 메시지

로봇과 운영자는 API 목록에서 선택한다. 구역과 우선순위 조회 API는 없어서
`VITE_DEFAULT_DISTRICT_ID`, `VITE_DEFAULT_PRIORITY_SCORE_ID` 설정값을
세션 생성에 사용한다.
