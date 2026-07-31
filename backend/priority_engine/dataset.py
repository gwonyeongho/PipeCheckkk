from __future__ import annotations

import json
from pathlib import Path

import paths

# 수집 결과에서 뽑는 지표 이름. 모델(scoring/risk.py)이 쓰는 이름과 같지만
# 여기가 데이터 계층입니다. 모델을 바꿔도 이 목록은 바뀌지 않습니다.
INDICATORS = [
    "aged_ratio_25y",
    "concrete_ratio",
    "sewer_subsidence_per_km",
    "combined_sewer_ratio",
    "unconnected_ratio",
    "large_diameter_ratio",
]

# 지표 한글명의 단일 출처. scoring/risk.py 가 이것을 재수출하고 산출물 meta 로
# 나가므로, 프론트가 한글명을 하드코딩하지 않습니다.
DISPLAY_NAMES: dict[str, str] = {
    "aged_ratio_25y": "실측 노후율 (25년 이상 경과)",
    "concrete_ratio": "콘크리트관 비율",
    "sewer_subsidence_per_km": "km당 하수관 원인 침하",
    "combined_sewer_ratio": "합류식 비율",
    "unconnected_ratio": "배수설비 미연결률",
    "large_diameter_ratio": "대구경 비율 (500mm 이상)",
}

# 분석에서만 쓰는 부가 지표. 모델에서 제거했지만 상관을 재확인할 때 필요합니다.
EXTRA_NAMES: dict[str, str] = {
    "pipe_mean_age_years": "관로 평균 경과연수",
    "facility_avg_age_years": "처리시설 평균 연령",
    "pipe_total_length_km": "관로 총연장 (km)",
}


def load_json(path: Path) -> list[dict] | None:
    if not path.exists():
        return None
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def merge(data_dir: Path | None = None) -> tuple[list[dict], dict]:
    data_dir = data_dir or paths.DATA

    master = load_json(data_dir / paths.DISTRICTS_MASTER_FILE)
    if master is None:
        raise SystemExit(
            f"{data_dir / paths.DISTRICTS_MASTER_FILE} 가 없습니다.\n"
            "  boundary/build_boundaries.py 를 먼저 실행하세요."
        )

    sewer = load_json(data_dir / paths.SEWER_BY_SGG_FILE)
    if sewer is None:
        raise SystemExit(
            f"{data_dir / paths.SEWER_BY_SGG_FILE} 가 없습니다.\n"
            "  python3 -m collectors.sewer --csv 를 먼저 실행하세요."
        )

    facilities = load_json(data_dir / paths.FACILITY_AGE_BY_SGG_FILE) or []
    subsidence = load_json(data_dir / paths.SUBSIDENCE_BY_SGG_FILE) or []

    # 주력 지표. 없으면 노후도가 전부 결측이 되므로 run.py 가 경고합니다
    # (한때 이 파일을 만들고도 읽지 않고 있었습니다).
    pipe_age = load_json(data_dir / paths.PIPE_AGE_BY_SGG_FILE) or []

    sewer_map = {row["sgg_code"]: row for row in sewer}
    facility_map = {row["sgg_code"]: row for row in facilities}
    subsidence_map = {row["sgg_code"]: row for row in subsidence}
    pipe_age_map = {row["sgg_code"]: row for row in pipe_age}

    sources = {
        "master": len(master),
        "sewer": len(sewer),
        "pipe_age": len(pipe_age),
        "facilities": len(facilities),
        "subsidence": len(subsidence),
    }

    merged: list[dict] = []
    for row in master:
        code = row["sgg_code"]
        pipes = sewer_map.get(code, {})
        facility = facility_map.get(code, {})
        sinkholes = subsidence_map.get(code, {})
        ages = pipe_age_map.get(code, {})

        length = pipes.get("pipe_total_length")

        # 침하는 반드시 노출량(km)으로 정규화합니다. 원 건수를 쓰면 점수가
        # 사실상 총연장의 복사본이 되어 "관로 긴 곳 순위"가 됩니다.
        count = sinkholes.get("sewer_cause_count")
        per_km = None
        if count is not None and length and length > 0:
            per_km = count / (length / 1000.0)

        merged.append(
            {
                "sgg_code": code,
                "full_name": row["full_name"],
                "sido_code": row.get("sido_code"),
                "sido_name": row.get("sido_name"),
                # ---- 발생확률 지표
                "aged_ratio_25y": ages.get("aged_ratio_25y"),
                "concrete_ratio": ages.get("concrete_ratio"),
                "sewer_subsidence_per_km": per_km,
                "combined_sewer_ratio": pipes.get("combined_sewer_ratio"),
                "unconnected_ratio": pipes.get("unconnected_ratio"),
                # ---- 영향도 지표
                "large_diameter_ratio": ages.get("large_diameter_ratio"),
                # ---- 모델에서 제거했지만 상관 확인에 씁니다
                "facility_avg_age_years": facility.get("facility_avg_age_years"),
                "pipe_mean_age_years": ages.get("pipe_mean_age_years"),
                # ---- 부가 정보
                "pipe_total_length": length,
                "pipe_total_length_km": round(length / 1000.0, 1) if length else None,
                "plant_count": facility.get("plant_count"),
                "oldest_facility": facility.get("oldest_facility"),
                "subsidence_count": count,
                "is_priority_target": bool(sinkholes.get("is_priority_target")),
                "age_missing_reason": ages.get("age_missing_reason"),
            }
        )

    return merged, sources


def observed(rows: list[dict], name: str) -> list[float]:
    return [row[name] for row in rows if row.get(name) is not None]


def available_indicators(rows: list[dict], names: list[str] | None = None) -> list[str]:
    return [
        name
        for name in (names or INDICATORS)
        if any(row.get(name) is not None for row in rows)
    ]


def complete_rows(rows: list[dict], names: list[str]) -> list[dict]:
    return [row for row in rows if all(row.get(name) is not None for name in names)]


def label(name: str) -> str:
    return DISPLAY_NAMES.get(name) or EXTRA_NAMES.get(name) or name
