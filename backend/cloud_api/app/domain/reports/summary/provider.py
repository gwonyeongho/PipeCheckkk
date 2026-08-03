"""원격 LLM 호출부.

Cloud API는 GPU 없이 EC2 컨테이너에서 돌기 때문에, 모델은 HTTP 너머에 있다.
GMS처럼 여러 모델을 한 키로 중계하는 게이트웨이는 대부분 OpenAI 호환
(`POST /v1/chat/completions`)이라 그것을 기본 구현으로 둔다.

규격이 다른 게이트웨이로 바꿔야 하면 `ChatProvider`를 만족하는 클래스를 하나 더
쓰고 `build_provider`가 그것을 돌려주게 하면 된다. 서비스 로직은 손대지 않는다.

의존성을 늘리지 않으려고 `urllib`을 쓴다. 호출은 블로킹이므로 라우터가
`run_in_threadpool`로 감싼다.
"""

from __future__ import annotations

import base64
import json
import logging
from http.client import IncompleteRead
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.core.config import get_settings

logger = logging.getLogger(__name__)

# SSAFY GMS 프록시는 비전 요청 응답에서 본문 머리 28바이트(`{\n  "id": "chatcmpl-` +
# id 앞 8자)를 떨어뜨리고, Content-Length는 원래 길이 그대로 보낸다. 텍스트 요청은
# chunked로 멀쩡히 오고 비전 요청만 그렇다. 재현율 100%.
#
# 받은 만큼으로 파싱이 안 되면 이 머리를 붙여 다시 시도한다. id 값이 잘리지만
# 우리가 쓰지 않는 필드다. 정상 응답에는 손대지 않으므로 GMS가 고쳐도 안전하다.
_TRUNCATED_HEAD = b'{\n  "id": "'


class ChatProvider(Protocol):
    """텍스트 한 번 주고 텍스트 한 번 받는, 이 모듈이 필요로 하는 최소 인터페이스."""

    name: str
    supports_vision: bool

    def complete(
        self,
        *,
        system_prompt: str,
        user_payload: dict[str, Any],
        image: tuple[str, bytes] | None = ...,
        max_tokens: int = ...,
    ) -> str: ...


class OpenAICompatibleProvider:
    """`POST {base_url}/chat/completions` 규격 클라이언트.

    이미지는 OpenAI 비전 규격대로 `image_url` 콘텐츠 블록에 data URI로 실어 보낸다.
    게이트웨이가 그 규격을 지원하지 않으면 사진 판독만 실패하고, 서비스가 해당
    결함을 메타데이터 소견으로 강등한다 — 문단 요약은 그대로 남는다.
    """

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        vision_model: str | None = None,
        timeout_s: float = 60.0,
        opener: Any = urlopen,
    ) -> None:
        resolved = base_url.rstrip("/")
        if not resolved.startswith(("http://", "https://")):
            raise ValueError("LLM base URL은 http 또는 https여야 합니다.")
        self.base_url = resolved
        self.api_key = api_key
        self.model = model
        self.vision_model = vision_model or model
        self.timeout_s = timeout_s
        self.opener = opener
        self.name = model
        self.supports_vision = bool(self.vision_model)

    def complete(
        self,
        *,
        system_prompt: str,
        user_payload: dict[str, Any],
        image: tuple[str, bytes] | None = None,
        max_tokens: int = 1024,
    ) -> str:
        text = json.dumps(user_payload, ensure_ascii=False)

        # 사진이 없으면 content를 문자열로 보낸다. 콘텐츠 블록 배열을 받아주지 않는
        # 게이트웨이가 있어서, 가장 중요한 문단 요약 호출은 제일 보수적인 형태로 낸다.
        content: str | list[dict[str, Any]] = text
        if image is not None:
            media_type, payload = image
            encoded = base64.b64encode(payload).decode()
            # 이미지를 먼저 두어야 모델이 텍스트를 "이 사진에 대한 전제"로 읽는다.
            content = [
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{media_type};base64,{encoded}"},
                },
                {"type": "text", "text": text},
            ]

        body = {
            "model": self.vision_model if image is not None else self.model,
            "max_tokens": max_tokens,
            # 보고서는 매번 같은 입력에 같은 문장이 나오는 편이 검토에 낫다.
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": content},
            ],
        }

        response = self._post("/chat/completions", body)
        return self._extract_text(response)

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        request = Request(
            f"{self.base_url}{path}",
            data=json.dumps(body, ensure_ascii=False).encode(),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with self.opener(request, timeout=self.timeout_s) as response:
                try:
                    body = response.read()
                except IncompleteRead as partial:
                    # 선언된 길이보다 짧게 왔다. 받은 만큼으로 진행한다.
                    body = partial.partial
        except HTTPError as error:
            # 본문에 원인이 들어 있는 경우가 많아 읽어서 로그에 남긴다. 키는 절대 찍지 않는다.
            try:
                detail = error.read().decode()[:500]
            except Exception:
                detail = ""
            if error.code == 400 and "Model not found in request" in detail:
                # GMS가 요청 본문을 파싱하지 못했을 때 내는 메시지다. model은 보냈으므로
                # 실제 원인은 대개 본문 크기 초과(약 100KB)다.
                raise RuntimeError(
                    "LLM 요청 거부됨: 게이트웨이가 본문을 파싱하지 못함 "
                    f"(본문 {len(request.data or b'') / 1024:.0f}KB — 크기 제한 의심). {detail}"
                ) from error
            raise RuntimeError(f"LLM 요청 거부됨: HTTP {error.code} {detail}") from error
        except (URLError, TimeoutError, OSError) as error:
            raise RuntimeError(f"LLM 연결 실패: {error}") from error

        payload = self._loads(body)
        if not isinstance(payload, dict):
            raise RuntimeError("LLM 응답이 JSON 객체가 아님")
        return payload

    @staticmethod
    def _loads(body: bytes) -> Any:
        """정상 파싱을 먼저 시도하고, 실패하면 잘린 머리를 붙여 한 번 더 시도한다."""
        try:
            return json.loads(body)
        except json.JSONDecodeError as error:
            try:
                payload = json.loads(_TRUNCATED_HEAD + body)
            except json.JSONDecodeError:
                raise RuntimeError(f"LLM이 JSON이 아닌 응답을 보냄: {error}") from error
            logger.warning("게이트웨이가 응답 머리를 잘라 보냄 — 복구해서 진행함")
            return payload

    @staticmethod
    def _extract_text(payload: dict[str, Any]) -> str:
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise RuntimeError("LLM 응답에 choices가 없음")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        if not isinstance(message, dict):
            raise RuntimeError("LLM 응답에 message가 없음")

        content = message.get("content")
        if isinstance(content, str):
            return content.strip()
        # 일부 게이트웨이는 content를 블록 배열로 돌려준다.
        if isinstance(content, list):
            parts = [
                str(block.get("text", ""))
                for block in content
                if isinstance(block, dict) and block.get("type") == "text"
            ]
            joined = "".join(parts).strip()
            if joined:
                return joined
        raise RuntimeError("LLM 응답 본문이 비어 있음")


def build_provider() -> ChatProvider | None:
    """설정이 갖춰졌을 때만 provider를 만든다.

    키가 없으면 `None`을 돌려주고, 서비스는 규칙 기반 요약으로 보고서를 채운다.
    설정 실수로 PDF 다운로드가 통째로 막히는 편보다 낫다.
    """
    settings = get_settings()
    if not settings.llm_enabled:
        return None
    if not settings.llm_api_key or not settings.llm_api_base_url:
        logger.info("LLM 요약 비활성: LLM_API_KEY 또는 LLM_API_BASE_URL 미설정")
        return None

    try:
        return OpenAICompatibleProvider(
            base_url=settings.llm_api_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            vision_model=settings.llm_vision_model or settings.llm_model,
            timeout_s=settings.llm_timeout_s,
        )
    except ValueError as error:
        logger.warning("LLM provider 구성 실패: %s", error)
        return None
