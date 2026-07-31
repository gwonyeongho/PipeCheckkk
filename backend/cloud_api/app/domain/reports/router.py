import logging
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse
from pymongo import ReturnDocument
from starlette.concurrency import run_in_threadpool

from app.db.sequence import get_next_sequence
from app.domain.reports.document import render_report_document, render_report_pdf
from app.domain.reports.schema import (
    DEFAULT_SURVEY_PURPOSE,
    ReportResponse,
    ReportSummaryUpdateRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["reports"])


def convert_report(document: dict) -> ReportResponse:
    document.pop("_id", None)

    # report_no 도입 이전에 만들어진 문서도 읽을 수 있어야 한다. 저장값을 바꾸지 않고
    # 응답에서만 생성 일자와 id로 번호를 유추한다.
    if not document.get("report_no"):
        generated_at = document.get("generated_at")
        day = generated_at.strftime("%Y%m%d") if isinstance(generated_at, datetime) else "00000000"
        document["report_no"] = f"R-{day}-{int(document.get('id', 0)):03d}"

    return ReportResponse.model_validate(document)


def format_duration(started_at: object, ended_at: object) -> str:
    """주행 시간 HH:MM:SS. 종료 전이거나 시각이 없으면 00:00:00."""
    if not isinstance(started_at, datetime) or not isinstance(ended_at, datetime):
        return "00:00:00"

    elapsed = int((ended_at - started_at).total_seconds())
    if elapsed < 0:
        return "00:00:00"

    hours, remainder = divmod(elapsed, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


async def issue_report_no(database, *, issued_at: datetime) -> str:
    """R-YYYYMMDD-NNN. 일자별 카운터라 사람이 보고 언제 것인지 바로 안다.

    `counters._id`가 문자열이므로 일자를 시퀀스 이름에 넣어 기존 발번기를 그대로
    재사용한다. `id`(정수 PK)는 그대로 두고 표시용 번호만 따로 발급한다.
    """
    day = issued_at.strftime("%Y%m%d")
    sequence = await get_next_sequence(database=database, sequence_name=f"reports:{day}")
    return f"R-{day}-{sequence:03d}"


@router.get("/reports", response_model=list[ReportResponse])
async def get_reports(request: Request) -> list[ReportResponse]:
    database = request.app.state.database
    documents = await database.reports.find({}).sort("generated_at", -1).to_list(length=100)
    return [convert_report(document) for document in documents]


@router.get("/reports/{report_id}", response_model=ReportResponse)
async def get_report(report_id: int, request: Request) -> ReportResponse:
    database = request.app.state.database
    document = await database.reports.find_one({"id": report_id})
    if document is None:
        raise HTTPException(status_code=404, detail="보고서를 찾을 수 없습니다.")
    return convert_report(document)


@router.patch("/reports/{report_id}", response_model=ReportResponse)
async def update_report_summary(
    report_id: int,
    payload: ReportSummaryUpdateRequest,
    request: Request,
) -> ReportResponse:
    """llm_report가 만든 서술형 요약을 보고서에 붙인다."""
    database = request.app.state.database

    update_data = payload.model_dump(exclude_unset=True, exclude_none=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="수정할 데이터가 없습니다.")

    document = await database.reports.find_one_and_update(
        {"id": report_id},
        {"$set": update_data},
        return_document=ReturnDocument.AFTER,
    )
    if document is None:
        raise HTTPException(status_code=404, detail="보고서를 찾을 수 없습니다.")

    return convert_report(document)


async def load_report_context(
    database, report_id: int
) -> tuple[dict, list[dict]]:
    """보고서와 그 세션의 결함을 함께 읽는다."""
    document = await database.reports.find_one({"id": report_id})
    if document is None:
        raise HTTPException(status_code=404, detail="보고서를 찾을 수 없습니다.")

    report = convert_report(document).model_dump()
    defects = (
        await database.defects.find({"session_id": report["session_id"]})
        .sort("approx_position_m", 1)
        .to_list(length=200)
    )
    for defect in defects:
        defect.pop("_id", None)
    return report, defects


@router.get("/reports/{report_id}/document", response_class=HTMLResponse)
async def get_report_document(report_id: int, request: Request) -> HTMLResponse:
    """양식 HTML. 미리보기·디버깅용이며 PDF는 아래 엔드포인트를 쓴다."""
    report, defects = await load_report_context(request.app.state.database, report_id)
    return HTMLResponse(render_report_document(report, defects))


@router.get("/reports/{report_id}/document.pdf")
async def get_report_pdf(report_id: int, request: Request) -> Response:
    """양식을 A4 PDF로 내려준다. 프론트의 「보고서 출력」 버튼이 이걸 호출한다."""
    report, defects = await load_report_context(request.app.state.database, report_id)

    # WeasyPrint는 blocking이라 이벤트 루프에서 직접 돌리면 서버가 멈춘다.
    try:
        pdf = await run_in_threadpool(render_report_pdf, report, defects)
    except Exception as error:  # 렌더 실패 원인을 응답에 그대로 담는다
        logger.exception("report %s: PDF 렌더 실패", report_id)
        raise HTTPException(
            status_code=500, detail=f"보고서 PDF 생성에 실패했습니다: {error}"
        ) from error

    filename = f"{report['report_no']}.pdf"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post(
    "/sessions/{session_id}/reports",
    response_model=ReportResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_report(session_id: int, request: Request) -> ReportResponse:
    database = request.app.state.database
    session_document = await database.sessions.find_one({"id": session_id})
    if session_document is None:
        raise HTTPException(status_code=404, detail="세션을 찾을 수 없습니다.")

    defects = await database.defects.find({"session_id": session_id}).to_list(length=100)
    report_id = await get_next_sequence(database=database, sequence_name="reports")
    robot_document = await database.robots.find_one({"id": session_document.get("robot_id")})
    operator_document = await database.operators.find_one(
        {"id": session_document.get("approved_by")}
    )

    generated_at = datetime.now(timezone.utc)
    pipe = session_document.get("pipe") or {}
    survey = session_document.get("survey") or {}

    document = {
        "id": report_id,
        "report_no": await issue_report_no(database, issued_at=generated_at),
        "session_id": session_id,
        "region": f"점검 구역 {session_document.get('district_id', 0)}",
        "survey_location": survey.get("survey_location"),
        "survey_purpose": DEFAULT_SURVEY_PURPOSE,
        "robot_name": robot_document.get("name", "UNKNOWN") if robot_document else "UNKNOWN",
        "robot_model": robot_document.get("model", "UNKNOWN") if robot_document else "UNKNOWN",
        "operator_name": (
            operator_document.get("name", "UNKNOWN") if operator_document else "UNKNOWN"
        ),
        "operator_role": (
            operator_document.get("role", "OPERATOR") if operator_document else "OPERATOR"
        ),
        "inspection_date": generated_at.strftime("%Y-%m-%d"),
        "duration": format_duration(
            session_document.get("started_at"), session_document.get("ended_at")
        ),
        "pipe_no": pipe.get("pipe_no"),
        "pipe_category": pipe.get("pipe_category"),
        "pipe_type": pipe.get("pipe_type"),
        "diameter_mm": pipe.get("diameter_mm"),
        "drainage_type": pipe.get("drainage_type"),
        "pipe_length_m": pipe.get("pipe_length_m"),
        "total_distance_m": survey.get("total_distance_m"),
        "undriven_distance_m": survey.get("undriven_distance_m"),
        "total_defect_count": len(defects),
        "critical_defect_count": sum(
            1 for defect in defects if defect.get("severity") == "CRITICAL"
        ),
        "summary": ", ".join(
            [
                f"{defect.get('defect_type', 'UNKNOWN')} {defect.get('severity', 'UNKNOWN')}"
                for defect in defects[:3]
            ]
        )
        or "정상",
        "generated_at": generated_at,
    }

    await database.reports.insert_one(document)
    return convert_report(document)
