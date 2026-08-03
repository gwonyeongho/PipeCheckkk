from __future__ import annotations

from time import perf_counter

from pipecheckkk_ai.models import PerceptionResult


class OpenCvPipeProvider:
    name = "opencv-pipe"

    def analyze(self, image_bytes: bytes) -> PerceptionResult:
        import cv2
        import numpy as np

        started = perf_counter()
        encoded = np.frombuffer(image_bytes, dtype=np.uint8)
        frame = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError("snapshot is not a decodable image")

        height, width = frame.shape[:2]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (9, 9), 0)
        _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

        candidates: list[tuple[float, float]] = []
        for mask in (binary, cv2.bitwise_not(binary)):
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for contour in contours:
                area_ratio = cv2.contourArea(contour) / float(width * height)
                if not 0.08 <= area_ratio <= 0.80 or len(contour) < 5:
                    continue
                x, y, box_width, box_height = cv2.boundingRect(contour)
                margin_x = width * 0.02
                margin_y = height * 0.02
                if (
                    x <= margin_x
                    or y <= margin_y
                    or x + box_width >= width - margin_x
                    or y + box_height >= height - margin_y
                ):
                    continue

                (center_x, _center_y), (axis_a, axis_b), _angle = cv2.fitEllipse(contour)
                major = max(axis_a, axis_b)
                minor = min(axis_a, axis_b)
                if major <= 0:
                    continue
                aspect = minor / major
                ellipse_area = max(1.0, 3.141592653589793 * axis_a * axis_b / 4.0)
                fill = min(1.0, cv2.contourArea(contour) / ellipse_area)
                area_score = min(1.0, area_ratio / 0.25)
                score = 0.45 * aspect + 0.35 * fill + 0.20 * area_score
                center_error = (center_x - width / 2.0) / (width / 2.0)
                candidates.append((score, center_error))

        if candidates:
            confidence, center_error = max(candidates, key=lambda item: item[0])
            confidence = min(1.0, max(0.0, confidence))
            center_error = min(1.0, max(-1.0, center_error))
        else:
            confidence = 0.0
            center_error = 0.0

        safe_for_control = confidence >= 0.60
        note = (
            "원형 관로 후보를 OpenCV로 추정했습니다. simulation-no-motor에서만 사용합니다."
            if safe_for_control
            else "원형 관로 경계를 신뢰할 수 없어 STOP이 필요합니다."
        )
        return PerceptionResult(
            model_name=self.name,
            backend="opencv-ellipse-baseline",
            center_error=center_error,
            confidence=confidence,
            latency_ms=(perf_counter() - started) * 1000.0,
            image_width=width,
            image_height=height,
            safe_for_control=safe_for_control,
            note=note,
        )
