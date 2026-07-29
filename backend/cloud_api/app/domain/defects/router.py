from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request, status
from pymongo import DESCENDING, ReturnDocument

from app.db.sequence import get_next_sequence
from app.domain.defects.schema import (
    DefectCaptureRequest,
    DefectResponse,
    DefectReviewUpdateRequest,
    RepairStatus,
    ReviewStatus,
    Severity,
)
from app.domain.sessions.schema import DefectSummary

router = APIRouter(prefix="/api", tags=["defects"])


def convert_defect(document: dict) -> DefectResponse:
    document.pop("_id", None)
    return DefectResponse.model_validate(document)


async def update_session_defect_summary(database, session_id: int, severity: Severity) -> None:
    session_document = await database.sessions.find_one({"id": session_id})
    if session_document is None:
        return

    summary_data = session_document.get("defect_summary") or DefectSummary().model_dump()
    summary = DefectSummary.model_validate(summary_data)

    if severity == Severity.CRITICAL:
        summary.critical += 1
    elif severity == Severity.WARNING:
        summary.warning += 1
    else:
        summary.normal += 1

    summary.total += 1

    await database.sessions.update_one(
        {"id": session_id},
        {"$set": {"defect_summary": summary.model_dump()}},
    )


@router.get("/sessions/{session_id}/defects", response_model=list[DefectResponse])
async def get_session_defects(session_id: int, request: Request) -> list[DefectResponse]:
    database = request.app.state.database
    cursor = (
        database.defects.find({"session_id": session_id})
        .sort("detected_at", DESCENDING)
        .limit(100)
    )
    documents = await cursor.to_list(length=100)
    return [convert_defect(document) for document in documents]


@router.post(
    "/sessions/{session_id}/captures",
    response_model=DefectResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_capture_defect(
    session_id: int,
    payload: DefectCaptureRequest,
    request: Request,
) -> DefectResponse:
    database = request.app.state.database

    session_document = await database.sessions.find_one({"id": session_id})
    if session_document is None:
        raise HTTPException(status_code=404, detail="세션을 찾을 수 없습니다.")

    defect_id = await get_next_sequence(database=database, sequence_name="defects")
    document = {
        "id": defect_id,
        "session_id": session_id,
        "defect_type": payload.defect_type.value,
        "severity": payload.severity.value,
        "confidence": payload.confidence,
        "blockage_ratio": payload.blockage_ratio,
        "approx_position_m": payload.approx_position_m,
        "snapshot_path": payload.snapshot_path,
        "repair_status": RepairStatus.BEFORE.value,
        "action_type": None,
        "review_status": ReviewStatus.PENDING.value,
        "detected_at": payload.detected_at or datetime.now(timezone.utc),
    }

    await database.defects.insert_one(document)
    await update_session_defect_summary(database, session_id, payload.severity)
    return convert_defect(document)


@router.patch("/defects/{defect_id}", response_model=DefectResponse)
async def update_defect_review(
    defect_id: int,
    payload: DefectReviewUpdateRequest,
    request: Request,
) -> DefectResponse:
    database = request.app.state.database

    update_data = payload.model_dump(exclude_unset=True, exclude_none=True)
    if "repair_status" in update_data and isinstance(update_data["repair_status"], str):
        update_data["repair_status"] = update_data["repair_status"].upper()
    if "review_status" in update_data and isinstance(update_data["review_status"], str):
        update_data["review_status"] = update_data["review_status"].upper()

    document = await database.defects.find_one_and_update(
        {"id": defect_id},
        {"$set": update_data},
        return_document=ReturnDocument.AFTER,
    )

    if document is None:
        raise HTTPException(status_code=404, detail="결함을 찾을 수 없습니다.")

    return convert_defect(document)


@router.get("/defects/{defect_id}/snapshot")
async def get_defect_snapshot(defect_id: int, request: Request) -> dict[str, str]:
    database = request.app.state.database
    document = await database.defects.find_one({"id": defect_id})

    if document is None:
        raise HTTPException(status_code=404, detail="결함을 찾을 수 없습니다.")

    return {"snapshot_path": str(document.get("snapshot_path", ""))}
