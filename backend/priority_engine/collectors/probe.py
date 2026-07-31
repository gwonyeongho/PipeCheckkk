from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any

from collectors import subsidence_spec as spec

TIMEOUT = 20

SEWER_ENDPOINT = "15118453/v1/uddi:288c613e-60e7-4e6a-a51b-87c38e42caf6"
SEWER_URL = f"https://api.odcloud.kr/api/{SEWER_ENDPOINT}"

# 두 기관코드 모두 라우팅됩니다. 가이드 명시값을 먼저 시도합니다.
UNDERGROUND_BASES = [spec.BASE_URL, spec.BASE_URL_FALLBACK]

# 오퍼레이션과 필수 파라미터 (가이드 확정값). 필수 파라미터를 빼면 200 OK와
# 함께 빈 응답이 오거나 에러가 납니다. 조회 기간은 넓게 잡습니다.
UNDERGROUND_PROBES: list[tuple[str, dict[str, Any]]] = [
    (
        spec.SUBSIDENCE_LIST,
        {"sagoDateFrom": "20180101", "sagoDateTo": "20251231", "pageNo": 1, "numOfRows": 3},
    ),
    (
        spec.PRIORITY_TARGET_LIST,
        # heavyYmdto: From은 대문자 F, to는 소문자 t (가이드 원문 그대로)
        {"heavyYmdFrom": "20150101", "heavyYmdto": "20251231", "pageNo": 1, "numOfRows": 3},
    ),
]

# 응답 형식 지정 파라미터명이 포털마다 다릅니다. 명세에 없으므로 순회합니다.
FORMAT_VARIANTS: list[dict[str, Any]] = [
    {"type": "json"},
    {"_type": "json"},
    {"dataType": "JSON"},
    {},  # XML로 받아 파싱 (describe_payload가 둘 다 지원)
]


def request(url: str, params: dict, key: str, key_is_encoded: bool) -> tuple[int, str]:
    query = urllib.parse.urlencode(params)

    # Encoding 키는 이미 %2B 등이 들어있으므로 urlencode를 거치면 %252B가 됩니다.
    # 그래서 serviceKey는 항상 문자열로 직접 이어 붙입니다.
    service_key = key if key_is_encoded else urllib.parse.quote(key, safe="")
    full = f"{url}?serviceKey={service_key}&{query}"

    try:
        with urllib.request.urlopen(full, timeout=TIMEOUT) as response:
            return response.status, response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError) as error:
        return 0, f"URLError: {error}"


def looks_like_failure(body: str) -> str | None:
    markers = {
        "SERVICE_KEY_IS_NOT_REGISTERED_ERROR": "인증키 미등록: 활용신청 승인 대기이거나 키 형식(Encoding/Decoding) 불일치",
        "SERVICE KEY IS NOT REGISTERED": "인증키 미등록",
        "LIMITED_NUMBER_OF_SERVICE_REQUESTS": "일일 트래픽 초과",
        "APPLICATION_ERROR": "서비스 내부 오류",
        "NO_OPENAPI_SERVICE_ERROR": "해당 오퍼레이션 없음",
        "UNKNOWN_ERROR": "알 수 없는 오류",
        "HTTP ROUTING ERROR": "엔드포인트 경로 오류",
        "API not found": "엔드포인트 없음",
        "Unauthorized": "인증 실패",
    }
    for marker, meaning in markers.items():
        if marker in body:
            return meaning
    return None


def describe_payload(body: str) -> tuple[list[str], Any]:
    text = body.strip()

    if text.startswith("{") or text.startswith("["):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return [], None
        record = find_first_record(payload)
        return (list(record.keys()), record) if isinstance(record, dict) else ([], payload)

    if text.startswith("<"):
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            return [], None
        # item 요소를 찾아 자식 태그를 필드로 봅니다.
        for item in root.iter():
            if item.tag.endswith("item"):
                record = {child.tag: (child.text or "").strip() for child in item}
                if record:
                    return list(record.keys()), record
        return [], {element.tag: element.text for element in root.iter()}

    return [], None


def find_first_record(payload: Any, depth: int = 0) -> Any:
    if depth > 8:
        return None

    if isinstance(payload, list):
        return find_first_record(payload[0], depth + 1) if payload else None

    if isinstance(payload, dict):
        # data / items / item 같은 컨테이너 키를 우선 탐색
        for key in ("data", "items", "item", "body", "response", "result", "results"):
            if key in payload:
                found = find_first_record(payload[key], depth + 1)
                if isinstance(found, dict):
                    return found
        # 값이 스칼라뿐인 dict면 그것이 레코드
        if any(not isinstance(value, (dict, list)) for value in payload.values()):
            return payload
        for value in payload.values():
            found = find_first_record(value, depth + 1)
            if isinstance(found, dict):
                return found

    return None


def print_fields(label: str, keys: list[str], sample: Any) -> None:
    print(f"    [OK] {label}")
    print(f"       필드 {len(keys)}개: {keys}")
    if isinstance(sample, dict):
        print("       샘플:")
        for key, value in list(sample.items())[:25]:
            shown = str(value)
            if len(shown) > 60:
                shown = shown[:57] + "..."
            print(f"         {key} = {shown!r}")


def probe_sewer(key: str) -> None:
    print("=" * 70)
    print("A. 하수관로시설별설치현황 (odcloud)")
    print("=" * 70)
    print(f"  {SEWER_URL}")

    for label, is_encoded in (("Decoding 키", False), ("Encoding 키", True)):
        status, body = request(
            SEWER_URL,
            {"page": 1, "perPage": 2, "returnType": "JSON"},
            key,
            is_encoded,
        )
        failure = looks_like_failure(body)

        if status == 200 and not failure:
            payload = json.loads(body)
            print(f"    totalCount = {payload.get('totalCount')}")
            keys, sample = describe_payload(body)
            print_fields(f"{label} 성공", keys, sample)
            expected = {"시도", "구군", "하수관로_총시설연장", "하수관로_지선합계"}
            missing = expected - set(keys)
            if missing:
                print(f"       [!] 예상 컬럼 없음: {sorted(missing)}")
            else:
                print("       [OK] Swagger 컬럼명과 일치: collectors/sewer.py 바로 실행 가능")
            return

        print(f"    [X] {label}: HTTP {status} {failure or body[:120]}")

    print("    → 활용신청 승인 여부를 확인하세요 (data.go.kr 마이페이지)")


def check_expected(operation: str, keys: list[str]) -> None:
    expected = {
        spec.SUBSIDENCE_LIST: set(spec.SUBSIDENCE_LIST_FIELDS),
        spec.SUBSIDENCE_INFO: set(spec.SUBSIDENCE_INFO_FIELDS),
        spec.PRIORITY_TARGET_LIST: set(spec.PRIORITY_TARGET_LIST_FIELDS),
    }.get(operation)
    if not expected:
        return

    received = set(keys)
    missing = expected - received
    extra = received - expected

    if not missing:
        print(f"       [OK] 가이드 v1.4 명세와 일치 ({len(expected)}개 필드)")
    else:
        print(f"       [!] 명세에 있으나 응답에 없음: {sorted(missing)}")
    if extra:
        print(f"       ℹ️ 명세에 없는 필드: {sorted(extra)}")


def probe_underground(key: str) -> None:
    print()
    print("=" * 70)
    print("B. 지하안전정보 (지반침하사고 · 중점관리대상)")
    print("=" * 70)
    print("  가이드 v1.4 명세대로 실제 응답이 오는지 검증합니다.")
    print(f"  기관코드 {spec.BASE_URL.split('/')[3]} 우선, 실패 시 "
          f"{spec.BASE_URL_FALLBACK.split('/')[3]} 재시도")

    working: dict | None = None

    for operation, required in UNDERGROUND_PROBES:
        print()
        print(f"  [{operation}] {spec.OPERATIONS[operation]}")
        found = False

        # 이미 통하는 조합을 찾았으면 그것만 씁니다 (불필요한 호출을 줄임).
        bases = [working["base"]] if working else UNDERGROUND_BASES
        formats = [working["format"]] if working else FORMAT_VARIANTS
        key_forms = (
            [(working["label"], working["encoded"])]
            if working
            else [("Encoding", True), ("Decoding", False)]
        )

        for base in bases:
            for fmt in formats:
                for label, is_encoded in key_forms:
                    params = {**required, **fmt}
                    status, body = request(f"{base}/{operation}", params, key, is_encoded)
                    failure = looks_like_failure(body)

                    if status != 200 or failure:
                        continue

                    keys, sample = describe_payload(body)
                    if not keys:
                        # 200인데 레코드가 없는 것은 조회 기간에 데이터가 없다는
                        # 뜻일 수도 있으므로 실패로 단정하지 않습니다.
                        print(f"    [!] 200이나 레코드 없음 (기간 내 데이터 0건?): {body[:120]}")
                        continue

                    org = base.split("/")[3]
                    shown = fmt or {"(형식 미지정 · XML)": ""}
                    print_fields(
                        f"기관 {org} / {label} 키 / {', '.join(shown)}", keys, sample
                    )
                    check_expected(operation, keys)
                    working = {
                        "base": base,
                        "format": fmt,
                        "label": label,
                        "encoded": is_encoded,
                    }
                    found = True
                    break
                if found:
                    break
            if found:
                break

        if not found:
            base = working["base"] if working else spec.BASE_URL
            params = {**required, **FORMAT_VARIANTS[0]}
            status, body = request(f"{base}/{operation}", params, key, True)
            print(f"    [X] 실패: HTTP {status} {looks_like_failure(body) or body[:150]}")
            if operation == spec.PRIORITY_TARGET_LIST:
                print("      → 중점관리대상은 없어도 진행할 수 있습니다.")
                print("        scoring/weighted.py 의 PRIORITY_TARGET_MULTIPLIER 를 1.0으로.")

    if working:
        org = working["base"].split("/")[3]
        print()
        print(f"  [OK] 동작 조합: 기관코드 {org} · {working['label']} 키 · "
              f"형식 {working['format'] or 'XML'}")
        print(f"     collectors/subsidence.py 에 이 조합을 쓰세요.")

    # 읍면동은 리스트에 없고 상세 조회에만 있습니다. Level 2를 하려면
    # 사고번호별로 Info01을 개별 호출해야 하므로 이 확인이 중요합니다.
    if working:
        probe_subsidence_detail(key, working)


def probe_subsidence_detail(key: str, working: dict) -> None:
    print()
    print(f"  [{spec.SUBSIDENCE_INFO}] 상세: 읍면동·원인 확인")

    params = {
        **{"sagoDateFrom": "20240101", "sagoDateTo": "20241231", "pageNo": 1, "numOfRows": 5},
        **working["format"],
    }
    status, body = request(
        f"{working['base']}/{spec.SUBSIDENCE_LIST}", params, key, working["encoded"]
    )
    if status != 200 or looks_like_failure(body):
        print("    [!] 사고번호를 얻지 못해 상세 확인을 건너뜁니다.")
        return

    keys, sample = describe_payload(body)
    sago_no = sample.get("sagoNo") if isinstance(sample, dict) else None
    if not sago_no:
        print("    [!] 응답에 sagoNo가 없어 상세 확인을 건너뜁니다.")
        return

    detail_params = {**{"sagoNo": sago_no, "pageNo": 1, "numOfRows": 1}, **working["format"]}
    status, body = request(
        f"{working['base']}/{spec.SUBSIDENCE_INFO}", detail_params, key, working["encoded"]
    )
    failure = looks_like_failure(body)
    if status != 200 or failure:
        print(f"    [X] 실패: HTTP {status} {failure or body[:150]}")
        return

    keys, sample = describe_payload(body)
    print_fields(f"sagoNo={sago_no}", keys, sample)
    check_expected(spec.SUBSIDENCE_INFO, keys)

    if isinstance(sample, dict):
        dong = sample.get("dong")
        cause = sample.get("sagoDetail")
        print(f"       읍면동: {dong!r}: {'[OK] 채워짐' if dong else '[!] 비어 있음 (Level 2 재검토)'}")
        print(f"       원인:   {cause!r}")
        print("       ※ 원인은 코드가 아닌 자유 텍스트입니다. "
              f"하수관 키워드 {list(spec.SEWER_CAUSE_KEYWORDS)} 로 매칭합니다.")


def main() -> None:
    parser = argparse.ArgumentParser(description="공공데이터 API 연결과 응답 필드를 확인합니다.")
    parser.add_argument("--key", required=True, help="공공데이터포털 인증키")
    parser.add_argument(
        "--only",
        choices=["sewer", "underground"],
        help="하나만 탐침",
    )
    args = parser.parse_args()

    if args.only in (None, "sewer"):
        probe_sewer(args.key)
    if args.only in (None, "underground"):
        probe_underground(args.key)

    print()
    print("=" * 70)
    print("남은 확인 사항")
    print("=" * 70)
    print("  1. 하수관로 `구군` 값이 '수원시'인지 '수원시 장안구'인지")
    print("     → 전자면 districts_master.json(229개), 후자면 districts_master_sgg.json(252개)")
    print()
    print("  가이드 v1.4로 이미 확정된 것 (더 확인할 필요 없음)")
    print("    - 시도/시군구는 코드가 아닌 문자열이므로 sgg_normalize 가 그대로 처리")
    print("    - 읍면동(dong)은 리스트에 없고 상세 조회에만 있으므로 Level 2는 N+1 호출")
    print("    - 원인(sagoDetail)은 코드가 아닌 자유 텍스트이므로 키워드 매칭")


if __name__ == "__main__":
    main()
