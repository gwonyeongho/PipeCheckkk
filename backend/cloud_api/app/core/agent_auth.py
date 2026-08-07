from __future__ import annotations

from hmac import compare_digest

from fastapi import Header, HTTPException, status

from app.core.config import get_settings


def agent_publish_key_is_valid(provided: str) -> bool:
    expected = get_settings().agent_publish_key
    if not expected:
        return False
    return compare_digest(
        provided.encode("utf-8"),
        expected.encode("utf-8"),
    )


def require_agent_publish_key(
    x_agent_publish_key: str = Header(default="", alias="X-Agent-Publish-Key"),
) -> None:
    """Authenticate laptop-Agent writes while keeping Dashboard reads public."""
    if not get_settings().agent_publish_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Agent publish key is not configured",
        )
    if not agent_publish_key_is_valid(x_agent_publish_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Agent publish key가 올바르지 않습니다.",
        )
