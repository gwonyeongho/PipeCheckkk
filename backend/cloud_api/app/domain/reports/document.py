"""보고서 양식 렌더링(HTML / PDF).

같은 템플릿 하나로 두 결과를 만든다.
- `render_report_document`: 미리보기·디버깅용 HTML.
- `render_report_pdf`: WeasyPrint로 A4 PDF. 프론트의 「PDF 내려받기」가 쓰는 경로다.

A4 그대로 나오도록 인쇄 우선 CSS를 쓴다. PDF에 한글이 빈 사각형으로 나오지 않도록
컨테이너에 한글 폰트(fonts-nanum)가 설치돼 있어야 한다(Dockerfile 참고).
"""

from __future__ import annotations

import math
import mimetypes
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from app.core.config import get_settings
from app.domain.reports.schema import DEFECTS_PER_PAGE

TEMPLATE_DIR = Path(__file__).resolve().parents[2] / "templates"

DEFECT_TYPE_LABELS: dict[str, str] = {
    "CRACK": "균열",
    "DEBRIS": "퇴적물",
    "ROOT": "뿌리 침투",
    "BLOCKAGE": "막힘",
    "SURFACE_DAMAGE": "표면 손상",
    "OTHER": "기타 결함",
}

SEVERITY_LABELS: dict[str, str] = {
    "CRITICAL": "심각",
    "WARNING": "주의",
    "NORMAL": "경미",
}

# 템플릿의 .sev-* 클래스와 짝. 심각=빨강, 주의=앰버, 경미=본문색.
SEVERITY_CLASSES: dict[str, str] = {
    "CRITICAL": "critical",
    "WARNING": "warning",
    "NORMAL": "normal",
}

FAILURE_LABELS: dict[str, str] = {
    "NO_SNAPSHOT": "결함 사진 미등록",
    "MODEL_UNAVAILABLE": "판독 모델 미로드",
    "BUDGET_EXCEEDED": "사진 판독 건수 제한 초과",
    "IMAGE_FETCH_FAILED": "결함 사진 내려받기 실패",
    "VALIDATION_REJECTED": "판독 결과 검증 실패",
    "INFERENCE_FAILED": "판독 모델 실행 오류",
}

_environment = Environment(
    loader=FileSystemLoader(TEMPLATE_DIR),
    autoescape=select_autoescape(["html"]),
    trim_blocks=True,
    lstrip_blocks=True,
)


def _cell(value: object, suffix: str = "") -> Markup:
    """관로 제원 칸. 값이 없으면 '미입력'으로 표시한다.

    HTML을 직접 만들므로 Markup으로 감싸야 autoescape가 태그를 문자로 바꾸지 않는다.
    값은 `Markup.format`이 이스케이프하므로 DB 문자열이 그대로 주입되지 않는다.
    """
    if value is None or value == "":
        return Markup('<td class="empty">미입력</td>')
    rendered = f"{value:g}" if isinstance(value, float) else str(value)
    return Markup('<td class="num">{}{}</td>').format(rendered, suffix)


_environment.globals["cell"] = _cell


def _percent(value: object) -> str | None:
    if not isinstance(value, (int, float)):
        return None
    ratio = float(value)
    if ratio <= 1.0:
        ratio *= 100
    return f"{ratio:.0f}%"


def build_rows(
    observations: list[dict[str, Any]], defects: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """양식에 찍을 결함 행을 만든다.

    판독 소견(observations)이 저장돼 있으면 그것을 쓰고, 아직 요약을 돌리지 않았으면
    결함 레코드만으로 기본 행을 만든다. 즉 llm_report 없이도 양식이 나온다.
    """
    by_id = {defect.get("id"): defect for defect in defects}
    rows: list[dict[str, Any]] = []

    sources: list[tuple[dict[str, Any], dict[str, Any]]] = []
    if observations:
        for observation in observations:
            defect = by_id.get(observation.get("defect_id")) or {}
            sources.append((observation, defect))
    else:
        for defect in sorted(defects, key=lambda item: item.get("approx_position_m") or 0):
            sources.append(({}, defect))

    for observation, defect in sources:
        position = observation.get("position_m")
        if position is None:
            position = defect.get("approx_position_m") or 0.0
        defect_type = observation.get("defect_type") or defect.get("defect_type") or "OTHER"
        severity = observation.get("severity") or defect.get("severity") or "NORMAL"
        snapshot_path = defect.get("snapshot_path")

        failure_code = observation.get("failure_code")
        failure_note = None
        if failure_code:
            failure_note = f"{failure_code} · {FAILURE_LABELS.get(failure_code, '판독 미수행')}"

        description = observation.get("description")
        if not description:
            description = (
                f"{position:g}m 지점에서 "
                f"{DEFECT_TYPE_LABELS.get(defect_type, '기타 결함')} 확인됨. "
                "판독 소견 미생성."
            )

        rows.append(
            {
                "position_label": f"{float(position):g}m",
                "type_label": DEFECT_TYPE_LABELS.get(defect_type, "기타 결함"),
                "severity_label": SEVERITY_LABELS.get(severity, "경미"),
                "severity_class": SEVERITY_CLASSES.get(severity, "normal"),
                "confidence_label": _percent(defect.get("confidence")),
                "blockage_label": _percent(defect.get("blockage_ratio")),
                # 상대 경로를 쓰면 호스트가 바뀌어도 사진이 깨지지 않는다.
                "image_path": snapshot_path,
                "description": description,
                "source": observation.get("source") or "metadata",
                "failure_code": failure_note,
            }
        )

    return rows


def render_report_document(report: dict[str, Any], defects: list[dict[str, Any]]) -> str:
    rows = build_rows(report.get("observations") or [], defects)
    photo_pages = max(1, math.ceil(len(rows) / DEFECTS_PER_PAGE))

    # 총주행거리가 연장에 못 미친 구간이 있을 때만 미주행 표를 낸다.
    undriven = report.get("undriven_distance_m")
    show_undriven = isinstance(undriven, (int, float)) and float(undriven) > 0

    template = _environment.get_template("report_document.html")
    return template.render(
        report=report,
        rows=rows,
        defects_per_page=DEFECTS_PER_PAGE,
        page_no=1,
        page_total=1 + photo_pages,
        show_undriven=show_undriven,
        vision_count=sum(1 for row in rows if row["source"] == "vision"),
    )


def _media_url_fetcher(url: str) -> dict[str, Any]:
    """결함 사진을 디스크에서 직접 읽는다.

    HTTP로 가져오면 안 된다. uvicorn 워커가 1개라 요청 처리 중에 자기 서버로 동기
    요청을 보내면 그 요청을 받아줄 워커가 없어 교착에 빠진다. `/media/...`는
    같은 컨테이너의 media 볼륨이므로 파일로 읽는다.
    """
    from weasyprint.urls import default_url_fetcher

    path = url
    if path.startswith(("http://", "https://")):
        path = urlsplit(path).path

    if path.startswith("/media/"):
        media_root = Path(get_settings().media_root)
        candidate = (media_root / path[len("/media/") :]).resolve()
        # media_root 밖을 가리키는 경로는 거부한다.
        if candidate.is_relative_to(media_root.resolve()) and candidate.is_file():
            return {
                "file_obj": candidate.open("rb"),
                "mime_type": mimetypes.guess_type(candidate.name)[0] or "image/jpeg",
            }
        raise FileNotFoundError(f"snapshot not found on disk: {url}")

    # 폰트나 다른 자원은 기본 처리(현재 템플릿은 외부 자원을 쓰지 않는다).
    return default_url_fetcher(url)


def render_report_pdf(report: dict[str, Any], defects: list[dict[str, Any]]) -> bytes:
    """양식 HTML을 A4 PDF로 변환한다.

    WeasyPrint 호출은 blocking이므로 라우터에서 스레드풀로 넘겨야 한다.
    """
    from weasyprint import HTML

    html = render_report_document(report, defects)
    return HTML(
        string=html,
        base_url="/",
        url_fetcher=_media_url_fetcher,
    ).write_pdf()
