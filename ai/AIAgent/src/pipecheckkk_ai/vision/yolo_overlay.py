"""Render read-only YOLO detections on a camera JPEG for the existing dashboard."""
from __future__ import annotations

from io import BytesIO

from PIL import Image, ImageDraw

from pipecheckkk_ai.vision.yolo_detector import Detection


_PALETTE = (
    (239, 68, 68),
    (245, 158, 11),
    (59, 130, 246),
    (16, 185, 129),
)


def render_yolo_overlay(frame_bytes: bytes, detections: list[Detection]) -> bytes:
    """Return a JPEG with scaled pixel-space boxes and optional colored polygons."""
    image = Image.open(BytesIO(frame_bytes)).convert("RGBA")
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    line_width = max(2, round(min(image.size) / 180))

    for index, detection in enumerate(detections):
        red, green, blue = _PALETTE[index % len(_PALETTE)]
        x1, y1, x2, y2 = detection.bbox
        if detection.mask and len(detection.mask) >= 3:
            polygon = [(float(point[0]), float(point[1])) for point in detection.mask]
            draw.polygon(polygon, fill=(red, green, blue, 82))
        draw.rectangle(
            (float(x1), float(y1), float(x2), float(y2)),
            outline=(red, green, blue, 255),
            width=line_width,
        )
        label = f"{detection.label} {detection.confidence:.0%}"
        label_y = max(0.0, float(y1) - 14.0)
        label_box = draw.textbbox((float(x1), label_y), label)
        draw.rectangle(label_box, fill=(red, green, blue, 220))
        draw.text((float(x1), label_y), label, fill=(255, 255, 255, 255))

    rendered = Image.alpha_composite(image, overlay).convert("RGB")
    output = BytesIO()
    rendered.save(output, format="JPEG", quality=88)
    return output.getvalue()
