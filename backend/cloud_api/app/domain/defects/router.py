import json
from datetime import datetime, timedelta, timezone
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

# ---------------------------------------------------------------- 중복 탐지 정리
#
# YOLO 는 프레임마다 결과를 내고, 로봇이 천천히 지나가면 **같은 결함이 여러 프레임에
# 걸쳐 잡힌다.** 실측한 3분 12초짜리 점검에서 결함이 113건 나왔는데, 1.5초 사이에만
# 균열 10건이 찍혀 있었다 — 로봇이 거의 안 움직였으니 같은 균열이다.
#
# Agent 에도 중복 방지가 있지만 **프레임 전체를 묶어** 해시해서, 박스가 하나만
# 늘거나 줄어도 새 이벤트가 되어 그 프레임의 결함이 통째로 다시 올라온다.
#
# 그래서 받는 쪽에서 한 번 더 거른다. Agent 는 손대지 않는다.

# 같은 유형이 이 시간 안에 다시 잡히면 같은 결함으로 본다.
#
# 5초인 이유: 이 점검의 주행이 168초였고, 3초면 33건 / 5초면 25건 / 10초면 7건이
# 남았다. 10초는 73초 구간을 균열 하나로 세어 서로 다른 결함이 섞였다. 5초는
# 프레임 연속 중복을 걷어내면서 그 정도까지 뭉개지 않는 선이다.
DETECTION_MERGE_WINDOW_S = 5.0

# 이 신뢰도 아래는 잡음으로 본다. 실측 분포에서 0.4 미만이 36%였다.
DETECTION_CONFIDENCE_FLOOR = 0.4

# **심각 등급은 신뢰도가 낮아도 버리지 않는다.**
#
# 심각도는 박스 면적으로 정하고 신뢰도는 YOLO 의 확신도라 서로 다른 축이다. 실제로
# 「큰 균열인데 확신이 낮은」 CRITICAL 이 하한 0.4 에 17건 걸렸다. 하수관로 점검에서
# 심각 결함을 놓치는 것은 잡음 몇 건을 남기는 것보다 나쁘다.
SEVERITY_RANK = {Severity.NORMAL: 0, Severity.WARNING: 1, Severity.CRITICAL: 2}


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


async def keep_after_dedup(
    database,
    session_id: int,
    payload: DetectionCaptureRequest,
    items: list[DetectionItem],
    image_width: int,
    image_height: int,
) -> list[tuple[int, DetectionItem, Severity]]:
    """저장할 탐지만 골라 (원래 순번, 항목, 심각도) 로 돌려준다.

    순번을 함께 돌려주는 이유는 `detection_index` 가 **요청 안에서의 위치**여야
    하기 때문이다. 거른 뒤 다시 매기면 같은 요청을 재전송했을 때 다른 번호가 붙어
    멱등성이 깨진다.

    거르는 규칙은 두 가지다.

      1. 신뢰도가 하한 미만이면 버린다. 단 심각 등급은 남긴다.
      2. 같은 유형이 최근에 이미 기록됐으면 같은 결함으로 보고 넘긴다. 다만 이번
         것이 **더 심하면** 넘기지 않는다 — 약한 관측 뒤에 심한 관측이 오면 심한
         쪽이 보고서에 남아야 한다.
    """
    recent_since = (payload.detected_at or datetime.now(timezone.utc)) - timedelta(
        seconds=DETECTION_MERGE_WINDOW_S
    )
    kept: list[tuple[int, DetectionItem, Severity]] = []
    for index, item in enumerate(items):
        severity = item.severity or severity_from_bbox(
            item.bbox, image_width=image_width, image_height=image_height
        )
        if item.confidence < DETECTION_CONFIDENCE_FLOOR and severity is not Severity.CRITICAL:
            continue

        recent = await database.defects.find_one(
            {
                "session_id": session_id,
                "defect_type": item.defect_type.value,
                "detected_at": {"$gte": recent_since},
                "event_id": {"$ne": payload.event_id},
            },
            sort=[("detected_at", DESCENDING)],
        )
        if recent is not None:
            recent_rank = SEVERITY_RANK.get(Severity(recent["severity"]), 0)
            if SEVERITY_RANK.get(severity, 0) <= recent_rank:
                continue
        kept.append((index, item, severity))
    return kept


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

    # media_root 밖을 가리키는 경로를 막는다.
    resolved = resolve_media_file(payload.snapshot_path)
    if resolved is None:
        raise HTTPException(
            status_code=404, detail=f"원본 이미지를 찾을 수 없습니다: {payload.snapshot_path}"
        )
    source_bytes = resolved.read_bytes()
    width, height = image_size(source_bytes)

    # 잡음과 연속 중복을 먼저 걸러 낸다. 남은 것만 사진을 만들고 저장한다.
    kept = await keep_after_dedup(database, session_id, payload, items, width, height)
    if not kept:
        return []
    items = [item for _index, item, _severity in kept]

    event_filters = [
        {
            "session_id": session_id,
            "operation_id": payload.operation_id,
            "event_id": payload.event_id,
            "detection_index": index,
        }
        for index, _item, _severity in kept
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
