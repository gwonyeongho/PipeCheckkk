from __future__ import annotations

from pathlib import Path

from pipecheckkk_ai.model_registry import get_model_spec
from pipecheckkk_ai.perception.base import PerceptionProvider


def create_perception_provider(name: str) -> PerceptionProvider:
    if name == "opencv-pipe":
        from pipecheckkk_ai.perception.opencv_pipe.adapter import OpenCvPipeProvider

        return OpenCvPipeProvider()
    if name == "segformer-b2":
        from pipecheckkk_ai.perception.segformer_b2.adapter import SegFormerB2Provider

        return SegFormerB2Provider()
    if name == "depth-freespace":
        from pipecheckkk_ai.perception.depth_freespace.adapter import DepthFreeSpaceProvider

        spec = get_model_spec("depth-anything-v2-small")
        model_dir = Path(__file__).parents[3] / spec.local_dir
        return DepthFreeSpaceProvider(model_dir=model_dir)
    raise ValueError(f"unknown perception provider: {name}")
