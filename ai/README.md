# AI

노트북에서 실행하는 PipeCheckkk 통합 AI Agent와 자율주행 서버 영역입니다.

## 현재 구현된 첫 마일스톤

```text
ai/
├── src/pipecheckkk_ai/
│   ├── models.py   # Mission snapshot·Agent event 계약
│   ├── agent.py    # Mission 상태와 telemetry 기반 회피·막힘 판단
│   └── api.py      # FastAPI REST·WebSocket
├── tests/
├── contracts/
└── pyproject.toml
```

지원 상태:

```text
IDLE → PREPARING → RUNNING
RUNNING → STOPPING → COMPLETED
RUNNING → BLOCKED → STOPPING → FAILED_BLOCKED
COMPLETED/FAILED_BLOCKED → IDLE
```

현재는 `simulation-no-motor` 모드입니다. 합성 telemetry로 `CONTINUE`, `SLOW_DOWN`, `AVOID_LEFT`, `AVOID_RIGHT`, `ABORT_MISSION` 판단을 검증할 수 있지만 실제 모터·초음파·배터리·영상 perception은 아직 연결하지 않았습니다. 웹은 없는 값을 생성하지 않고 `미연동`으로 표시합니다. 결함 탐지는 현재 범위에서 제외합니다.

## Python 가상환경

```bash
cd /home/ssafy/PipeCheckkk/ai
source .venv/bin/activate
python --version
```

## 설치

```bash
cd /home/ssafy/PipeCheckkk/ai
.venv/bin/python -m pip install -e '.[dev]'
```

## 서버 실행

Raspberry Pi에 연결하지 않는 로컬 개발 모드:

```bash
cd /home/ssafy/S15P11C102/ai
./scripts/run_local_no_pi.sh
```

이 모드는 Edge URL과 Token을 제거하고 카메라 snapshot URL을 localhost의 닫힌
포트로 설정하므로 모터 명령이나 Pi 카메라 요청을 전송하지 않습니다. 실제 Edge
연결은 `.env.example`을 참고해 두 환경변수를 명시적으로 함께 설정한 별도 실행
환경에서만 활성화합니다.

직접 실행하려면:

```bash
cd /home/ssafy/S15P11C102/ai
.venv/bin/python -m uvicorn pipecheckkk_ai.api:app --host 0.0.0.0 --port 8000
```

주요 endpoint:

```text
GET  /health
GET  /api/mission
GET  /api/navigation
PUT  /api/navigation
GET  /api/logs
POST /api/mission/start
POST /api/mission/telemetry
POST /api/mission/complete
POST /api/mission/blocked
POST /api/mission/reset
WS   /ws/events
```

## V1/V2 주행 전환

Dashboard의 `주행 버전 선택`에서 임무 시작 전에 전환할 수 있습니다.

```text
V1 = LocalFreeSpacePlanner 규칙 기반
V2 = pipecheckkk_ai_v2 PyTorch Neural Policy
```

V2는 9방향 free-space, 막힘 확률, 인식 신뢰도, 이전 steering을 입력받아
steering, throttle과 좌·우 회피 점수를 예측합니다. 장애물 위험이 0.60 이상이면
`FOLLOW`는 사용하지 않고 반드시 `AVOID_LEFT` 또는 `AVOID_RIGHT`를 선택합니다.
장애물 통과 action은 V2 학습 label과 runtime action space에 없습니다.
초음파가 로봇 전면 접촉 기준인 6cm 이하를 측정하면 vision 위험도와 무관하게
전진 출력을 0으로 만들어 통과를 막으며, `safeForControl=false` 또는 신뢰도 낮은
neural prediction에도 주행하지 않습니다. 접촉 전 vision 장애물은 좌·우로 회피합니다.

V2 weight 재학습:

```bash
cd /home/ssafy/S15P11C102/ai
.venv/bin/python scripts/train_navigation_v2.py
```

생성되는 `models/navigation-v2/navigation_policy.pt`는 로컬 파일이며 Git에 포함하지 않습니다.

합성 telemetry 예시:

```json
{
  "cameraConnected": true,
  "frameAgeS": 0.1,
  "ultrasonicDistanceM": 0.14,
  "pathBlockedProbability": 0.96,
  "leftFreeScore": 0.12,
  "rightFreeScore": 0.19,
  "recoveryAttempts": 3
}
```

전방 장애물이 가깝고 좌우 free-space score가 모두 안전 기준보다 작으면 Agent가 `ABORT_MISSION`을 반환하고 Mission State를 `FAILED_BLOCKED`로 종료합니다. Edge 연결이 없는 로컬 모드에서는 계산 결과만 제공하며 실제 모터 명령을 전송하지 않습니다.

## 테스트

```bash
cd /home/ssafy/S15P11C102/ai
.venv/bin/python -m pytest
```

VLM은 매 프레임 모터 PWM을 직접 생성하지 않습니다. 결정론적 perception·LocalFreeSpacePlanner·DriveController 계층이 steering/throttle과 좌우 출력을 계산하고, Agent는 임무 상태·장애물·막힘·종료·웹 이벤트·로그를 통합 관리합니다.
