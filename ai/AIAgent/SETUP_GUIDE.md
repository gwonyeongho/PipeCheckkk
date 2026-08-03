# PipeCheckkk AI 모델 설치 및 서버 실행 안내

이 문서는 새 컴퓨터에서 **로컬 AI 서버 + Qwen Dashboard 안내 + Frontend**를 실행하는 절차입니다. Raspberry Pi 없이도 API와 Dashboard를 실행할 수 있습니다.

## 1. 권장 환경

- Linux
- Python `3.11` (`3.12+`는 현재 `pyproject.toml` 범위 밖)
- Node.js 20 이상
- Qwen 사용 시 NVIDIA GPU 권장
  - RTX 4070 Laptop 8GB VRAM에서 검증됨
  - CPU 실행은 매우 느리므로 권장하지 않음
- 모델 전체 다운로드를 위해 여유 디스크 5GB 이상 권장

## 2. 필요한 모델

| 역할 | 모델 | 저장 위치 | 크기(약) | 준비 방법 |
|---|---|---|---:|---|
| 자유공간/깊이 | `depth-anything/Depth-Anything-V2-Small-hf` | `ai/AIAgent/models/depth-anything-v2-small/weights/` | 0.09 GiB | 다운로드 script |
| Qwen 진행 안내 | `Qwen/Qwen2.5-VL-3B-Instruct-AWQ` | `ai/AIAgent/models/qwen2.5-vl-3b-instruct-awq/weights/` | 3.18 GiB | 다운로드 script |
| 객체 탐지 | Ultralytics `yolo11n.pt` | `ai/AIAgent/models/yolo11n.pt` | 5.4 MiB | 다운로드 script |
| V2 주행 정책 | PipeCheckkk `12-64-64-6` MLP | `ai/AIAgent/models/navigation-v2/navigation_policy.pt` | 수십 KiB | 로컬 학습 script |

`segformer-b2`는 registry에 남아 있는 선택형 perception 모델이며, 현재 기본 `depth-freespace` 실행에는 필요하지 않습니다.

### 자동 다운로드 정책

서버 실행 중에는 모델을 자동 다운로드하지 않습니다. Depth/Qwen/YOLO adapter는 로컬 파일만 사용하며, 누락 시 해당 기능을 사용할 수 없습니다. 다음 script를 명시적으로 한 번 실행해야 합니다.

모델 weight, Hugging Face cache, `.env`, 가상환경은 Git에 commit하지 않습니다.

## 3. AI 환경 설치

```bash
cd /path/to/S15P11C102/ai
python3.11 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e 'AIAgent[dev,models]'
```

NVIDIA GPU 확인:

```bash
nvidia-smi
.venv/bin/python -c "import torch; print(torch.__version__, torch.cuda.is_available())"
```

`torch.cuda.is_available()`이 `False`이면 PyTorch 공식 설치 선택기에서 현재 CUDA 환경에 맞는 wheel을 먼저 설치한 뒤 프로젝트 dependency를 설치합니다.

## 4. 모델 다운로드

목록만 확인:

```bash
cd /path/to/S15P11C102/ai
.venv/bin/python AIAgent/scripts/download_models.py --list
```

Depth + Qwen + YOLO 전체 다운로드:

```bash
.venv/bin/python AIAgent/scripts/download_models.py --model all
```

개별 다운로드:

```bash
.venv/bin/python AIAgent/scripts/download_models.py --model depth
.venv/bin/python AIAgent/scripts/download_models.py --model qwen
.venv/bin/python AIAgent/scripts/download_models.py --model yolo
```

다운로드 script는 재현 가능한 Hugging Face revision을 사용합니다.

- Depth: `5426e4f0f36572d16453bbda7a8389317b1bef99`
- Qwen: `e7b623934290c5a4da0ee3c6e1e57bfb6b5abbf2`

V2 주행 weight 생성:

```bash
.venv/bin/python AIAgent/scripts/train_navigation_v2.py \
  --output AIAgent/models/navigation-v2/navigation_policy.pt
```

V2 weight가 없거나 손상되면 서버는 fail-closed로 V1 planner를 사용합니다.

## 5. Raspberry Pi 없이 AI 서버 실행

```bash
cd /path/to/S15P11C102/ai
./AIAgent/scripts/run_local_no_pi.sh
```

기본 주소:

- AI REST: `http://127.0.0.1:8000`
- WebSocket: `ws://127.0.0.1:8000/ws/events`
- Qwen summary: `http://127.0.0.1:8000/api/progress-summary`
- YOLO MJPEG: `http://127.0.0.1:8000/api/vision/yolo-stream.mjpg`

이 모드는 `simulation-no-motor`이며 motor 명령을 Raspberry Pi로 보내지 않습니다. Raspberry Pi 카메라가 없으므로 실시간 영상과 카메라 inference는 들어오지 않지만, API·WebSocket·Qwen 진행 안내·Dashboard 연동을 개발할 수 있습니다.

결함 Qwen 안내 POST는 기본적으로 AI 서버와 같은 컴퓨터의 Dashboard(`127.0.0.1`, `::1`)만 허용합니다. Frontend를 다른 컴퓨터에서 실행해야 하면 AI 서버 시작 전에 해당 Frontend 컴퓨터의 IP를 명시적으로 추가합니다.

```bash
export PIPECHECKKK_PROGRESS_TRUSTED_HOSTS="127.0.0.1,::1,192.168.100.50"
./AIAgent/scripts/run_local_no_pi.sh
```

공용망 전체 허용 값은 사용하지 않습니다. 결함 요청은 현재 mission ID와 고유 event ID를 요구하고, 중복·과속·대기열 초과 요청을 거부합니다.

확인:

```bash
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/api/models
curl http://127.0.0.1:8000/api/progress-summary
```

## 6. Frontend 연결 및 실행

새 terminal에서:

```bash
cd /path/to/S15P11C102/frontend
npm ci
VITE_AGENT_API_URL=http://127.0.0.1:8000 \
VITE_AGENT_WS_URL=ws://127.0.0.1:8000/ws/events \
VITE_YOLO_STREAM_URL=http://127.0.0.1:8000/api/vision/yolo-stream.mjpg \
npm run dev
```

브라우저에서 Vite가 출력한 주소(기본 `http://localhost:3000`)를 엽니다. Dashboard의 **진행 상황 요약** 카드는 다음 경로를 사용합니다.

```text
deterministic event detector
→ ProgressAnnouncementService
→ Qwen/Qwen2.5-VL-3B-Instruct-AWQ
→ GET /api/progress-summary + progress.summary WebSocket
→ Dashboard 진행 상황 요약
```

Qwen 출력은 안내 문장으로만 사용하며 navigation 또는 motor control 입력으로 사용하지 않습니다.

## 7. Raspberry Pi 연결 모드

`ai/AIAgent/.env.example`을 복사해 실제 값으로 채웁니다. `.env`는 Git에 올리지 않습니다.

```bash
cd /path/to/S15P11C102/ai/AIAgent
cp .env.example .env
```

필수 항목:

```dotenv
PIPECHECKKK_EDGE_URL=http://192.168.100.246:8765
PIPECHECKKK_EDGE_TOKEN=PI와_AI서버에_동일하게_설정한_토큰
PIPECHECKKK_CAMERA_SNAPSHOT_URL=http://192.168.100.246:8081/snapshot.jpg
PIPECHECKKK_NAVIGATION_VERSION=v1
PIPECHECKKK_NAVIGATION_V2_MODEL=models/navigation-v2/navigation_policy.pt
```

실행:

```bash
set -a
source .env
set +a
../.venv/bin/python -m uvicorn pipecheckkk_ai.api:app --host 0.0.0.0 --port 8000
```

`PIPECHECKKK_EDGE_URL`과 `PIPECHECKKK_EDGE_TOKEN`은 반드시 함께 설정해야 합니다. 둘 중 하나만 설정되면 서버가 시작되지 않습니다.

Pi motor server는 기본적으로 `127.0.0.1`에만 bind합니다. AI 컴퓨터와 직접 연결된 trusted LAN에서 사용할 때도 `0.0.0.0`을 사용하지 말고 Pi의 고정 LAN IP와 AI 컴퓨터의 단일 허용 IP를 모두 명시합니다. Token은 HTTP에서 평문으로 전달되므로 public/routed network에 노출하지 않습니다.

```bash
export PIPECHECKKK_MOTOR_HOST=192.168.100.246
export PIPECHECKKK_MOTOR_ALLOWED_CLIENTS=192.168.100.50/32
export PIPECHECKKK_EDGE_TOKEN='AI_서버와_동일한_랜덤_토큰'
export PIPECHECKKK_REAL_MOTOR=enabled
python -m edge.motor.server
```

Non-loopback bind에서는 `PIPECHECKKK_MOTOR_ALLOWED_CLIENTS`가 필수이며, wildcard bind(`0.0.0.0`, `::`)는 거부됩니다. Pi firewall도 같은 AI IP의 TCP 8765만 허용하도록 구성합니다.

## 8. 테스트

```bash
cd /path/to/S15P11C102/ai
.venv/bin/python -m pytest -q AIAgent/tests
.venv/bin/python -m ruff check AIAgent/src AIAgent/tests AIAgent/scripts

cd ../frontend
npm test
npm run lint
npm run build
```
