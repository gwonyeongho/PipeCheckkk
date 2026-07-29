from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from app.domain.sessions.router import router as sessions_router

from app.core.config import get_settings
from app.db.mongodb import mongodb_lifespan

settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    lifespan=mongodb_lifespan,
)


app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "https://i15c102.p.ssafy.io",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(sessions_router)

@app.get("/api/health")
async def health_check(request: Request) -> dict[str, str]:
    database = request.app.state.database
    await database.command("ping")

    return {
        "status": "ok",
        "server": "connected",
        "mongodb": "connected",
    }