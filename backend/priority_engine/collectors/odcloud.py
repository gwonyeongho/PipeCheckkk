from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

ODCLOUD_BASE = "https://api.odcloud.kr/api"

DEFAULT_PER_PAGE = 1000
DEFAULT_TIMEOUT = 30
MAX_RETRIES = 3


class OdcloudError(RuntimeError):
    pass


def fetch_page(
    endpoint: str,
    service_key: str,
    page: int,
    per_page: int = DEFAULT_PER_PAGE,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    query = urllib.parse.urlencode(
        {
            "page": page,
            "perPage": per_page,
            "returnType": "JSON",
            "serviceKey": service_key,
        }
    )
    url = f"{ODCLOUD_BASE}/{endpoint.lstrip('/')}?{query}"

    last_error: Exception | None = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            request = urllib.request.Request(
                url,
                headers={"Accept": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", errors="replace")[:300]
            # 인증 오류는 재시도해도 소용없으므로 즉시 중단합니다.
            if error.code in {401, 403}:
                raise OdcloudError(
                    f"인증 실패({error.code}). Decoding 키를 쓰고 있는지, "
                    f"활용신청이 승인됐는지 확인하세요.\n응답: {body}"
                ) from error
            last_error = OdcloudError(f"HTTP {error.code}: {body}")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            last_error = OdcloudError(f"요청 실패: {error}")
        else:
            if "data" not in payload:
                raise OdcloudError(f"예상과 다른 응답 형식입니다: {str(payload)[:300]}")
            return payload

        if attempt < MAX_RETRIES:
            time.sleep(attempt * 1.5)

    raise OdcloudError(f"{MAX_RETRIES}회 재시도 후 실패: {last_error}")


def fetch_all(
    endpoint: str,
    service_key: str,
    per_page: int = DEFAULT_PER_PAGE,
    verbose: bool = True,
) -> list[dict]:
    rows: list[dict] = []
    page = 1
    total: int | None = None

    while True:
        payload = fetch_page(endpoint, service_key, page, per_page)

        if total is None:
            total = int(payload.get("totalCount") or 0)
            if verbose:
                print(f"  totalCount={total:,}")

        batch = payload.get("data") or []
        rows.extend(batch)

        if verbose:
            print(f"  page {page}: {len(batch)}건 (누적 {len(rows):,})")

        # 다음 페이지 조건: 이번 배치가 꽉 찼고 아직 총건수에 못 미쳤을 때
        if not batch or len(batch) < per_page:
            break
        if total and len(rows) >= total:
            break

        page += 1

        # 페이징 버그로 인한 무한 루프 방지
        if page > 1000:
            raise OdcloudError("페이지가 1000을 넘었습니다. 응답을 확인하세요.")

    if total and len(rows) != total:
        print(f"  [!] 수집 {len(rows):,}건 ≠ totalCount {total:,}건")

    return rows
