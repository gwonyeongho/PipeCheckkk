import cv2
import numpy as np

from pipecheckkk_ai.perception.opencv_pipe.adapter import OpenCvPipeProvider


def encode_pipe_frame(center_x: int) -> bytes:
    frame = np.zeros((240, 320, 3), dtype=np.uint8)
    cv2.ellipse(frame, (center_x, 120), (90, 100), 0, 0, 360, (230, 230, 230), -1)
    ok, encoded = cv2.imencode(".jpg", frame)
    assert ok
    return encoded.tobytes()


def test_opencv_pipe_provider_estimates_center_error_from_elliptical_opening() -> None:
    provider = OpenCvPipeProvider()

    centered = provider.analyze(encode_pipe_frame(160))
    shifted_right = provider.analyze(encode_pipe_frame(210))

    assert centered.safe_for_control is True
    assert abs(centered.center_error) < 0.05
    assert shifted_right.safe_for_control is True
    assert shifted_right.center_error > 0.20
    assert shifted_right.confidence >= 0.60
