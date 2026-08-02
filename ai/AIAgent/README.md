# PipeCheckkk AI Agent

PipeCheckkk 로봇의 실시간 인식, 자율주행 판단, Mission API, Raspberry Pi Edge 연동을 담당하는 AI Agent입니다.

이 디렉터리는 `ai/` 아래의 다른 팀 AI 모듈과 독립적으로 관리합니다.

- `ai/yolo_detection`: 결함 탐지 모델 학습
- `ai/3d_gsplat`: 3D Gaussian Splatting
- `ai/llm_report`: 탐사 보고서 생성
- `ai/AIAgent`: 실시간 로봇 주행 및 관제 Agent

## 구성

```text
AIAgent/
├── src/             FastAPI, Mission Agent, V1/V2/V3/V4 주행 정책
├── tests/           AI Agent 단위·통합 테스트
├── edge_runtime/    Pi 카메라·초음파·모터 안전 runtime source
├── configs/         perception·decision·runtime 설정
├── contracts/       telemetry schema
├── models/          모델 manifest와 다운로드 안내
├── scripts/         모델 다운로드·학습·서버 실행 script
├── NAVIGATION_V3.md V3 제어 정책
└── SETUP_GUIDE.md   설치·다운로드·실행·검증 안내
```

## 빠른 설치

```bash
cd /path/to/S15P11C102/ai
python3.11 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e 'AIAgent[dev,models]'
```

전체 실행 방법과 Raspberry Pi 연동은 [SETUP_GUIDE.md](./SETUP_GUIDE.md)를 참고하세요.

## Git 제외 항목

다음 로컬 runtime 파일은 Git에 올리지 않습니다.

- 모델 weight (`*.pt`, `*.pth`, `*.onnx`, `*.safetensors`, `weights/`)
- `.env`와 인증정보
- `.venv`, cache, bytecode
- 테스트·학습·빌드 산출물
- 카메라 캡처와 runtime 로그
