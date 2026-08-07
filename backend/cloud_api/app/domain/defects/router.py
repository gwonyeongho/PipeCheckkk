import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pymongo import DESCENDING, ReturnDocument

from app.core.config import get_settings
from app.core.agent_auth import require_agent_publish_key
from app.db.sequence import get_next_sequence
from app.domain.defects.cropping import (
    Box,
    expand_without_others,
    image_size,
    parse_detection_text,
    render_defect_photo,
)
from app.domain.defects.severity import severity_from_bbox
from app.domain.defects.schema import (
    DefectCaptureRequest,
    DefectResponse,
    DefectReviewUpdateRequest,
    DefectType,
    DetectionCaptureRequest,
    DetectionItem,
    RepairStatus,
    ReviewStatus,
    Severity,
)
from app.domain.reports.document import resolve_media_file
from app.domain.sessions.schema import DefectSummary

router = APIRouter(prefix="/api", tags=["defects"])

CROP_DIRECTORY = "crops"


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


async def account_detection_summary_once(
    database,
    session_id: int,
    event_filter: dict[str, object],
    severity: Severity,
) -> None:
    """Atomically count a stable detection identity exactly once in its session."""
    identity = json.dumps(
        [event_filter[key] for key in ("operation_id", "event_id", "detection_index")],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    severity_field = {
        Severity.CRITICAL: "defect_summary.critical",
        Severity.WARNING: "defect_summary.warning",
    }.get(severity, "defect_summary.normal")
    await database.sessions.update_one(
        {"id": session_id, "counted_detection_keys": {"$ne": identity}},
        {
            "$addToSet": {"counted_detection_keys": identity},
            "$inc": {"defect_summary.total": 1, severity_field: 1},
        },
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
    dependencies=[Depends(require_agent_publish_key)],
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

    operation_id = payload.operation_id or "legacy-capture"
    event_id = payload.event_id or json.dumps(
        [payload.snapshot_path, payload.defect_type.value],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    detection_index = payload.detection_index if payload.detection_index is not None else 0
    event_filter = {
        "session_id": session_id,
        "operation_id": operation_id,
        "event_id": event_id,
        "detection_index": detection_index,
    }
    existing = await database.defects.find_one(event_filter)
    defect_id = (
        existing["id"]
        if existing is not None
        else await get_next_sequence(database=database, sequence_name="defects")
    )
    document = {
        "id": defect_id,
        "session_id": session_id,
        "operation_id": operation_id,
        "event_id": event_id,
        "detection_index": detection_index,
        "defect_type": payload.defect_type.value,
        "severity": payload.severity.value,
        "confidence": payload.confidence,
        "approx_position_m": payload.approx_position_m,
        "snapshot_path": payload.snapshot_path,
        "repair_status": RepairStatus.BEFORE.value,
        "action_type": None,
        "review_status": ReviewStatus.PENDING.value,
        "detected_at": payload.detected_at or datetime.now(timezone.utc),
    }

    await database.defects.update_one(
        event_filter,
        {"$setOnInsert": document},
        upsert=True,
    )
    persisted = await database.defects.find_one(event_filter)
    if persisted is None:
        raise HTTPException(status_code=500, detail="결함 저장 확인에 실패했습니다.")
    await account_detection_summary_once(
        database, session_id, event_filter, Severity(persisted["severity"])
    )
    return convert_defect(persisted)


def resolve_detections(payload: DetectionCaptureRequest) -> list[DetectionItem]:
    """구조화 목록이든 YOLO 텍스트든 하나의 형태로 맞춘다."""
    if payload.detections:
        return payload.detections

    items: list[DetectionItem] = []
    for label, confidence, box in parse_detection_text(payload.detections_text or ""):
        try:
            defect_type = DefectType(label)
        except ValueError:
            # 모르는 라벨을 OTHER로 삼키면 결함점수가 0이 되어 등급이 낮게 나온다.
            raise HTTPException(
                status_code=422, detail=f"알 수 없는 결함 종류입니다: {label}"
            ) from None
        items.append(
            DetectionItem(
                defect_type=defect_type,
                confidence=confidence,
                bbox={"x1": box.x1, "y1": box.y1, "x2": box.x2, "y2": box.y2},
            )
        )
    return items


def build_detection_documents(
    session_id: int,
    payload: DetectionCaptureRequest,
    items: list[DetectionItem],
    source_bytes: bytes,
    crop_directory: Path,
    defect_ids: list[int],
) -> list[dict]:
    """결함마다 사진을 만들고 저장할 문서를 조립한다.

    남길 영역은 **다른 결함이 안 보이는 선에서 가장 넓게** 잡는다. 박스에 딱 맞추면
    관 벽면·물 흐름 같은 맥락이 사라져 판독 품질이 떨어진다. 그 영역 밖은 검게
    덮되 원본 크기는 유지한다 — 보고서 사진 상자가 고정 크기라 비율이 일정해야 하고,
    결함의 위치와 관 둘레 대비 크기도 보여야 한다.

    심각도는 **결함마다 따로** 계산한다. YOLO가 내지 않으므로 박스 면적 비율로
    정하며(`severity_from_bbox`), 탐지 항목이 심각도를 직접 보내면 그 값을 쓴다.
    한 프레임의 결함에 같은 심각도를 일괄로 주면 상태등급이 왜곡된다 — 등급은
    구간 내 결함점수의 최대값이라 가장 심한 결함 하나가 구간 전체를 정한다.
    """
    width, height = image_size(source_bytes)
    boxes = [
        Box(item.bbox.x1, item.bbox.y1, item.bbox.x2, item.bbox.y2) for item in items
    ]
    detected_at = payload.detected_at or datetime.now(timezone.utc)

    documents: list[dict] = []
    for index, (item, box, defect_id) in enumerate(zip(items, boxes, defect_ids)):
        others = [other for position, other in enumerate(boxes) if position != index]
        region = expand_without_others(
            box, others, image_width=width, image_height=height
        )
        filename, _photo_width, _photo_height = render_defect_photo(
            source_bytes, region, crop_directory
        )
        severity = item.severity or severity_from_bbox(
            item.bbox, image_width=width, image_height=height
        )

        documents.append(
            {
                "id": defect_id,
                "session_id": session_id,
                "operation_id": payload.operation_id,
                "event_id": payload.event_id,
                "detection_index": index,
                "defect_type": item.defect_type.value,
                "severity": severity.value,
                "confidence": item.confidence,
                "approx_position_m": payload.approx_position_m,
                "snapshot_path": f"/media/{CROP_DIRECTORY}/{filename}",
                "source_snapshot_path": payload.snapshot_path,
                "bbox": item.bbox.model_dump(),
                "repair_status": RepairStatus.BEFORE.value,
                "action_type": None,
                "review_status": ReviewStatus.PENDING.value,
                "detected_at": detected_at,
            }
        )
    return documents


@router.post(
    "/sessions/{session_id}/detections",
    response_model=list[DefectResponse],
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_agent_publish_key)],
)
async def create_detection_defects(
    session_id: int,
    payload: DetectionCaptureRequest,
    request: Request,
) -> list[DefectResponse]:
    """한 프레임의 탐지 결과를 결함별 크롭과 함께 전부 등록한다.

    원본 프레임은 먼저 `POST /api/media/captures`로 올리고, 그 `snapshot_path`를
    여기에 넘긴다. 결함마다 크롭이 생기고 결함 문서가 하나씩 만들어진다.
    """
    database = request.app.state.database

    session_document = await database.sessions.find_one({"id": session_id})
    if session_document is None:
        raise HTTPException(status_code=404, detail="세션을 찾을 수 없습니다.")

    try:
        items = resolve_detections(payload)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    event_filters = [
        {
            "session_id": session_id,
            "operation_id": payload.operation_id,
            "event_id": payload.event_id,
            "detection_index": index,
        }
        for index in range(len(items))
    ]
    existing_documents = [
        await database.defects.find_one(event_filter) for event_filter in event_filters
    ]
    if all(document is not None for document in existing_documents):
        for event_filter, document in zip(event_filters, existing_documents):
            assert document is not None
            await account_detection_summary_once(
                database,
                session_id,
                event_filter,
                Severity(document["severity"]),
            )
        return [convert_defect(document) for document in existing_documents if document is not None]

    # media_root 밖을 가리키는 경로를 막는다.
    resolved = resolve_media_file(payload.snapshot_path)
    if resolved is None:
        raise HTTPException(
            status_code=404, detail=f"원본 이미지를 찾을 수 없습니다: {payload.snapshot_path}"
        )
    source_bytes = resolved.read_bytes()

    defect_ids = [
        await get_next_sequence(database=database, sequence_name="defects")
        for _ in items
    ]
    crop_directory = Path(get_settings().media_root) / CROP_DIRECTORY

    try:
        documents = build_detection_documents(
            session_id, payload, items, source_bytes, crop_directory, defect_ids
        )
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"크롭 생성 실패: {error}") from error

    persisted_documents: list[dict] = []
    for event_filter, document in zip(event_filters, documents):
        await database.defects.update_one(
            event_filter,
            {"$setOnInsert": document},
            upsert=True,
        )
        persisted = await database.defects.find_one(event_filter)
        if persisted is None:
            raise HTTPException(status_code=500, detail="결함 저장 확인에 실패했습니다.")
        persisted_documents.append(persisted)
        # 결함 저장 뒤 summary 갱신이 실패해도 재시도 시 atomic identity 조건으로 복구된다.
        await account_detection_summary_once(
            database,
            session_id,
            event_filter,
            Severity(persisted["severity"]),
        )
    return [convert_defect(document) for document in persisted_documents]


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
