#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json

from pipecheckkk_ai_v2.training import train_navigation_model


def main() -> None:
    parser = argparse.ArgumentParser(description="Train PipeCheckkk neural navigation V2")
    parser.add_argument("--output", default="models/navigation-v2/navigation_policy.pt")
    parser.add_argument("--samples", type=int, default=24_000)
    parser.add_argument("--epochs", type=int, default=80)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    metrics = train_navigation_model(
        output_path=args.output,
        sample_count=args.samples,
        epochs=args.epochs,
        seed=args.seed,
    )
    print(json.dumps(metrics, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
