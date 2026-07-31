#!/usr/bin/env python3
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

AI_ROOT = Path(__file__).resolve().parents[1]
MODEL_ROOT = AI_ROOT / "models"

HF_MODELS = {
    "depth": {
        "repo_id": "depth-anything/Depth-Anything-V2-Small-hf",
        "revision": "5426e4f0f36572d16453bbda7a8389317b1bef99",
        "local_dir": MODEL_ROOT / "depth-anything-v2-small" / "weights",
    },
    "qwen": {
        "repo_id": "Qwen/Qwen2.5-VL-3B-Instruct-AWQ",
        "revision": "e7b623934290c5a4da0ee3c6e1e57bfb6b5abbf2",
        "local_dir": MODEL_ROOT / "qwen2.5-vl-3b-instruct-awq" / "weights",
    },
    # 보고서 사진 판독용. Agent의 실시간 안내는 3B를 그대로 쓰고, 배치로 도는
    # llm_report만 7B를 쓴다. 용량이 커서 `--model all`에는 넣지 않는다.
    "qwen-report": {
        "repo_id": "Qwen/Qwen2.5-VL-7B-Instruct-AWQ",
        # TODO: 최초 다운로드 후 실제 커밋 해시로 고정할 것 (재현성).
        "revision": None,
        "local_dir": MODEL_ROOT / "qwen2.5-vl-7b-instruct-awq" / "weights",
    },
}


def download_huggingface(name: str) -> None:
    from huggingface_hub import snapshot_download

    spec = HF_MODELS[name]
    target = Path(spec["local_dir"])
    target.mkdir(parents=True, exist_ok=True)
    revision = spec.get("revision")
    print(f"[download] {spec['repo_id']} -> {target}")
    if revision is None:
        print(
            f"[warn] {name}: revision이 고정되지 않아 기본 브랜치를 받습니다. "
            "재현성을 위해 다운로드 후 커밋 해시를 HF_MODELS에 기록하세요."
        )
    snapshot_download(
        repo_id=str(spec["repo_id"]),
        revision=None if revision is None else str(revision),
        local_dir=target,
    )


def download_yolo() -> None:
    from ultralytics.utils.downloads import attempt_download_asset

    target = MODEL_ROOT / "yolo11n.pt"
    target.parent.mkdir(parents=True, exist_ok=True)
    downloaded = Path(attempt_download_asset("yolo11n.pt")).resolve()
    if downloaded != target.resolve():
        shutil.copy2(downloaded, target)
    print(f"[download] Ultralytics YOLO11n -> {target}")


def print_models() -> None:
    print("depth: depth-anything/Depth-Anything-V2-Small-hf (~0.09 GiB)")
    print("qwen : Qwen/Qwen2.5-VL-3B-Instruct-AWQ (~3.18 GiB) — Agent 실시간 안내")
    print("yolo : Ultralytics yolo11n.pt (~5.4 MiB)")
    print("nav-v2: scripts/train_navigation_v2.py로 로컬 생성")
    print()
    print("[--model all 에 포함되지 않는 선택 모델]")
    print("qwen-report: Qwen/Qwen2.5-VL-7B-Instruct-AWQ — 보고서 사진 판독")
    print("             없으면 llm_report가 3B로 자동 대체합니다.")


def main() -> None:
    parser = argparse.ArgumentParser(description="PipeCheckkk AI model downloader")
    parser.add_argument(
        "--model",
        choices=("all", "depth", "qwen", "qwen-report", "yolo"),
        default="all",
        help="download target (default: all — qwen-report는 별도로 지정)",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="show model IDs and exit without downloading",
    )
    args = parser.parse_args()

    if args.list:
        print_models()
        return
    if args.model in {"all", "depth"}:
        download_huggingface("depth")
    if args.model in {"all", "qwen"}:
        download_huggingface("qwen")
    if args.model == "qwen-report":
        download_huggingface("qwen-report")
    if args.model in {"all", "yolo"}:
        download_yolo()


if __name__ == "__main__":
    main()
