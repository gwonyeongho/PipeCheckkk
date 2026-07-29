from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request, status

from app.db.sequence import get_next_sequence
from app.domain.reports.schema import ReportResponse

router = APIRouter(prefix="/api", tags=["reports"])


def convert_report(document: dict) -> ReportResponse:
    document.pop("_id", None)
    return ReportResponse.model_validate(document)


@router.get("/reports", response_model=list[ReportResponse])
async def get_reports(request: Request) -> list[ReportResponse]:
    database = request.app.state.database
    documents = await database.reports.find({}).sort("generated_at", -1).to_list(length=100)
    return [convert_report(document) for document in documents]


@router.post("/sessions/{session_id}/reports", response_model=ReportResponse, status_code=status.HTTP_201_CREATED)
async def create_report(session_id: int, request: Request) -> ReportResponse:
    database = request.app.state.database
    session_document = await database.sessions.find_one({"id": session_id})
    if session_document is None:
        raise HTTPException(status_code=404, detail="세션을 찾을 수 없습니다.")

    defects = await database.defects.find({"session_id": session_id}).to_list(length=100)
    report_id = await get_next_sequence(database=database, sequence_name="reports")
    robot_document = await database.robots.find_one({"id": session_document.get("robot_id")})
    operator_document = await database.operators.find_one({"id": session_document.get("approved_by")})

    document = {
        "id": report_id,
        "session_id": session_id,
        "region": f"점검 구역 {session_document.get('district_id', 0)}",
        "robot_name": robot_document.get("name", "UNKNOWN") if robot_document else "UNKNOWN",
        "robot_model": robot_document.get("model", "UNKNOWN") if robot_document else "UNKNOWN",
        "operator_name": operator_document.get("name", "UNKNOWN") if operator_document else "UNKNOWN",
        "operator_role": operator_document.get("role", "OPERATOR") if operator_document else "OPERATOR",
        "inspection_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "duration": "00:45:00",
        "total_defect_count": len(defects),
        "critical_defect_count": sum(1 for defect in defects if defect.get("severity") == "CRITICAL"),
        "summary": ", ".join(
            [f"{defect.get('defect_type', 'UNKNOWN')} {defect.get('severity', 'UNKNOWN')}" for defect in defects[:3]]
        ) or "정상",
        "generated_at": datetime.now(timezone.utc),
    }

    await database.reports.insert_one(document)
    return convert_report(document)
