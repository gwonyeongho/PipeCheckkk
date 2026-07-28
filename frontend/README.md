# Web

PipeCheckkk 관제 대시보드입니다.

## 담당 기능

- Raspberry Pi 카메라 실시간 영상
- 카메라 연결 상태와 지연 표시
- 점검 구간 설정
- Agent·시스템 로그
- 향후 telemetry 및 제어 API 연동

## 실행

```bash
cd /home/ssafy/PipeCheckkk/web
npm install
npm run dev
```

## 검증

```bash
npm run lint
npm test
npm run build
```

카메라 URL은 `.env.example`을 참고합니다.
