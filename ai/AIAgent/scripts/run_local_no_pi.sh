#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

unset PIPECHECKKK_EDGE_URL
unset PIPECHECKKK_EDGE_TOKEN
export PIPECHECKKK_CAMERA_SNAPSHOT_URL="${PIPECHECKKK_CAMERA_SNAPSHOT_URL:-http://127.0.0.1:9/snapshot.jpg}"
export PIPECHECKKK_YOLO_MODEL="${PIPECHECKKK_YOLO_MODEL:-models/yolo11n.pt}"

exec ../.venv/bin/python -m uvicorn pipecheckkk_ai.api:app \
  --host "${PIPECHECKKK_AI_HOST:-0.0.0.0}" \
  --port "${PIPECHECKKK_AI_PORT:-8000}"
