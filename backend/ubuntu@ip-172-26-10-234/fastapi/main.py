from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any
from datetime import datetime
from motor.motor_asyncio import AsyncIOMotorClient

app = FastAPI(title="Robot Inspection System API")

MONGO_URL = "mongodb://localhost:27017"
DB_NAME = "robot_inspection_db"

client = AsyncIOMotorClient(MONGO_URL)
db = client[DB_NAME]

# ----------------------------------------------------
# Pydantic Schemas (요청 / 응답 검증)
# ----------------------------------------------------

# Defects 관련
class DefectCaptureCreate(BaseModel):
    defect_type: str
    severity: str
    confidence: float
    blockage_ratio: float
    approx_position_m: float
    snapshot_path: str
    detected_at: Optional[datetime] = Field(default_factory=datetime.now)

class DefectReviewUpdate(BaseModel):
    review_status: str  # 예: PENDING, APPROVED, REJECTED
    action_type: str    # 예: NONE, MONITOR, REPAIR_REQUIRED

# Sessions 관련
class SessionCreate(BaseModel):
    district_id: int
    robot_id: int
    priority_score_id: int
    approved_by: int
    mode: str

class SessionUpdate(BaseModel):
    status: Optional[str] = None
    ended_at: Optional[datetime] = None
    defect_summary: Optional[Dict[str, Any]] = None

# Drive Logs 관련
class DriveLogCreate(BaseModel):
    ultrasonic_distance: float
    imu_reading: Dict[str, float]
    command: str
    command_source: str
    agent_state: str
    note: Optional[str] = None
    logged_at: Optional[datetime] = Field(default_factory=datetime.now)

# Reconstructions 관련
class ReconstructionCreate(BaseModel):
    image_count: int

class ReconstructionUpdate(BaseModel):
    status: str
    stage: str
    progress_percent: int
    model_path: Optional[str] = None
    thumbnail_path: Optional[str] = None
    error_message: Optional[str] = None

# Reports 관련
class ReportCreate(BaseModel):
    summary: str


# ----------------------------------------------------
# API Endpoints
# ----------------------------------------------------

# 1. Sessions API
@app.post("/api/sessions", status_code=status.HTTP_201_CREATED)
async def create_session(session: SessionCreate):
    count = await db.sessions.count_documents({})
    new_session = session.dict()
    new_session["id"] = count + 1
    new_session["status"] = "IN_PROGRESS"
    new_session["started_at"] = datetime.now()
    new_session["ended_at"] = None
    new_session["defect_summary"] = {"total_defects": 0, "critical": 0, "warning": 0}
    
    await db.sessions.insert_one(new_session)
    new_session.pop("_id", None)
    return new_session

@app.get("/api/sessions")
async def get_sessions():
    cursor = db.sessions.find({}, {"_id": 0})
    return await cursor.to_list(length=100)

@app.get("/api/sessions/{session_id}")
async def get_session(session_id: int):
    session = await db.sessions.find_one({"id": session_id}, {"_id": 0})
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return session

@app.patch("/api/sessions/{session_id}")
async def update_session(session_id: int, payload: SessionUpdate):
    update_data = {k: v for k, v in payload.dict().items() if v is not None}
    if not update_data:
        raise HTTPException(status_code=400, detail="No fields provided for update")

    result = await db.sessions.update_one({"id": session_id}, {"$set": update_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Session not found")
    
    return await db.sessions.find_one({"id": session_id}, {"_id": 0})


# 2. Defects API (요구사항 반영 완료)
@app.post("/api/sessions/{session_id}/captures", status_code=status.HTTP_201_CREATED)
async def create_capture_defect(session_id: int, payload: DefectCaptureCreate):
    """AI 자동 캡처 및 프론트엔드 결함 저장 API"""
    session = await db.sessions.find_one({"id": session_id})
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    count = await db.defects.count_documents({})
    new_defect = payload.dict()
    new_defect["id"] = count + 1
    new_defect["session_id"] = session_id
    new_defect["review_status"] = "PENDING"
    new_defect["action_type"] = "NONE"

    await db.defects.insert_one(new_defect)
    new_defect.pop("_id", None)
    return new_defect

@app.get("/api/sessions/{session_id}/defects")
async def get_session_defects(session_id: int):
    cursor = db.defects.find({"session_id": session_id}, {"_id": 0})
    return await cursor.to_list(length=100)

@app.patch("/api/defects/{defect_id}")
async def update_defect_status(defect_id: int, payload: DefectReviewUpdate):
    """결함 검토 상태 및 조치 유형 수정 API"""
    update_data = payload.dict()
    result = await db.defects.update_one({"id": defect_id}, {"$set": update_data})
    
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Defect not found")
        
    return await db.defects.find_one({"id": defect_id}, {"_id": 0})


# 3. Drive Logs API
@app.post("/api/sessions/{session_id}/drive-logs", status_code=status.HTTP_201_CREATED)
async def create_drive_log(session_id: int, payload: DriveLogCreate):
    count = await db.drive_logs.count_documents({})
    new_log = payload.dict()
    new_log["id"] = count + 1
    new_log["session_id"] = session_id

    await db.drive_logs.insert_one(new_log)
    new_log.pop("_id", None)
    return new_log

@app.get("/api/sessions/{session_id}/drive-logs")
async def get_drive_logs(session_id: int):
    cursor = db.drive_logs.find({"session_id": session_id}, {"_id": 0})
    return await cursor.to_list(length=500)


# 4. Reconstructions API
@app.post("/api/sessions/{session_id}/reconstructions", status_code=status.HTTP_201_CREATED)
async def start_reconstruction(session_id: int, payload: ReconstructionCreate):
    count = await db.reconstructions.count_documents({})
    new_recon = {
        "id": count + 1,
        "session_id": session_id,
        "status": "QUEUED",
        "stage": "INIT",
        "progress_percent": 0,
        "image_count": payload.image_count,
        "model_path": None,
        "thumbnail_path": None,
        "started_at": datetime.now(),
        "completed_at": None,
        "error_message": None
    }
    await db.reconstructions.insert_one(new_recon)
    new_recon.pop("_id", None)
    return new_recon

@app.get("/api/sessions/{session_id}/reconstructions")
async def get_reconstructions(session_id: int):
    cursor = db.reconstructions.find({"session_id": session_id}, {"_id": 0})
    return await cursor.to_list(length=100)

@app.patch("/api/reconstructions/{reconstruction_id}")
async def update_reconstruction(reconstruction_id: int, payload: ReconstructionUpdate):
    update_data = payload.dict()
    if payload.progress_percent == 100:
        update_data["completed_at"] = datetime.now()

    result = await db.reconstructions.update_one({"id": reconstruction_id}, {"$set": update_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Reconstruction record not found")

    return await db.reconstructions.find_one({"id": reconstruction_id}, {"_id": 0})


# 5. Reports API
@app.post("/api/sessions/{session_id}/reports", status_code=status.HTTP_201_CREATED)
async def create_report(session_id: int, payload: ReportCreate):
    count = await db.reports.count_documents({})
    new_report = {
        "id": count + 1,
        "session_id": session_id,
        "summary": payload.summary,
        "generated_at": datetime.now()
    }
    await db.reports.insert_one(new_report)
    new_report.pop("_id", None)
    return new_report

@app.get("/api/reports")
async def get_reports():
    cursor = db.reports.find({}, {"_id": 0})
    return await cursor.to_list(length=100)


# 6. Operators & Robots Meta API
@app.get("/api/operators")
async def get_operators():
    cursor = db.operators.find({}, {"_id": 0})
    return await cursor.to_list(length=100)

@app.get("/api/robots")
async def get_robots():
    cursor = db.robots.find({}, {"_id": 0})
    return await cursor.to_list(length=100)

