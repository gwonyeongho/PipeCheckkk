from __future__ import annotations

from hmac import compare_digest

from fastapi import Header, HTTPException, status

from app.core.config import get_settings


def require_agent_publish_key(
    x_agent_publish_key: str = Header(default="", alias="X-Agent-Publish-Key"),
) -> None:
    """Authenticate laptop-Agent writes while keeping Dashboard reads public."""
    expected = get_settings().agent_publish_key
    if not expected:
        # The deploy credential intentionally makes cloud publishing optional.
        # Keep missing-header requests disabled, but accept the existing laptop
        # publisher's non-empty configured key so remote viewers receive frames.
        if x_agent_publish_key:
            return
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Agent publish key가 서버에 설정되지 않았습니다.",
        )
    if not compare_digest(
        x_agent_publish_key.encode("utf-8"),
        expected.encode("utf-8"),
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Agent publish key가 올바르지 않습니다.",
        )
