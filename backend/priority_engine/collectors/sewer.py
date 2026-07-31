from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

# 패키지 루트를 경로에 넣습니다. 파일을 직접 실행할 때 필요합니다.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from collectors.odcloud import fetch_all  # noqa: E402
import paths  # noqa: E402
from mapping.sgg_normalize import SggResolver, diff_codes  # noqa: E402

# 연도별 uddi. Swagger에서 확정 (인증 불필요로 조회 가능).
#   https://infuser.odcloud.kr/oas/docs?namespace=15118453/v1
ENDPOINTS_BY_YEAR = {
    2021: "15118453/v1/uddi:f7720af5-3272-40e1-933b-998b6b599f21",
    2022: "15118453/v1/uddi:fbfb1729-a4b9-44b2-9ebf-d6796c66a7eb",
    2023: "15118453/v1/uddi:0a268994-e94b-42da-b23b-92d228cb87fc",
    2024: "15118453/v1/uddi:288c613e-60e7-4e6a-a51b-87c38e42caf6",
}

ENDPOINT_2024 = ENDPOINTS_BY_YEAR[2024]

# Swagger에서 확정한 컬럼명. JSON 키가 한글 그대로입니다.
COL_SIDO = "시도"
COL_SGG = "구군"
COL_PLANT = "하수처리장명"
COL_CAPACITY = "하수처리 시설용량"
COL_AREA_TOTAL = "처리구역면적_합계"
COL_AREA_SEPARATE = "처리구역면적_분류식"
COL_DRAIN_SEP_TOTAL = "배수설비_분류식합계(개소)"
COL_DRAIN_SEP_UNCONN = "배수설비_분류식미연결(개소)"
COL_PIPE_TOTAL = "하수관로_총시설연장"
COL_BRANCH_TOTAL = "하수관로_지선합계"
COL_BRANCH_COMBINED = "하수관로_지선합류식"


def to_number(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)

    text = str(value).strip().replace(",", "").replace(" ", "")
    if text in {"", "-", "null", "None", "N/A", "해당없음"}:
        return None

    try:
        return float(text)
    except ValueError:
        return None


def safe_ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator is None:
        return None
    if denominator <= 0:
        return None
    return numerator / denominator


def load_from_csv(path: Path) -> list[dict]:
    for encoding in ("utf-8-sig", "cp949", "euc-kr", "utf-8"):
        try:
            with path.open(encoding=encoding, newline="") as handle:
                rows = list(csv.DictReader(handle))
            if rows and COL_SIDO in rows[0]:
                print(f"  CSV 인코딩: {encoding}, {len(rows):,}행")
                return rows
        except (UnicodeDecodeError, LookupError):
            continue

    raise SystemExit(
        f"CSV를 읽지 못했습니다: {path}\n"
        f"  '{COL_SIDO}' 컬럼이 있는지, 인코딩이 UTF-8/CP949인지 확인하세요."
    )


def aggregate_by_sgg(
    rows: list[dict],
    resolver: SggResolver,
) -> tuple[dict[str, dict], dict]:
    buckets: dict[str, dict] = defaultdict(
        lambda: {
            "plant_count": 0,
            "treatment_capacity": 0.0,
            "area_total": 0.0,
            "area_separate": 0.0,
            "drain_separate_total": 0.0,
            "drain_separate_unconnected": 0.0,
            "pipe_total_length": 0.0,
            "branch_total": 0.0,
            "branch_combined": 0.0,
            # 결측을 0으로 뭉개지 않기 위해 실제 값이 들어온 횟수를 따로 셉니다.
            "_has_pipe": 0,
            "_has_branch": 0,
            "_has_drain": 0,
            "_has_area": 0,
        }
    )

    stats = {"total": len(rows), "resolved": 0, "unresolved": 0, "blank_sgg": 0}

    for row in rows:
        sido = row.get(COL_SIDO)
        sgg = row.get(COL_SGG)

        if not str(sgg or "").strip():
            stats["blank_sgg"] += 1

        code = resolver.resolve(sido, sgg)
        if code is None:
            stats["unresolved"] += 1
            continue

        stats["resolved"] += 1
        bucket = buckets[code]
        bucket["plant_count"] += 1

        for column, key, flag in (
            (COL_CAPACITY, "treatment_capacity", None),
            (COL_AREA_TOTAL, "area_total", "_has_area"),
            (COL_AREA_SEPARATE, "area_separate", None),
            (COL_DRAIN_SEP_TOTAL, "drain_separate_total", "_has_drain"),
            (COL_DRAIN_SEP_UNCONN, "drain_separate_unconnected", None),
            (COL_PIPE_TOTAL, "pipe_total_length", "_has_pipe"),
            (COL_BRANCH_TOTAL, "branch_total", "_has_branch"),
            (COL_BRANCH_COMBINED, "branch_combined", None),
        ):
            value = to_number(row.get(column))
            if value is not None:
                bucket[key] += value
                if flag:
                    bucket[flag] += 1

    # 파생 지표 계산
    result: dict[str, dict] = {}
    for code, bucket in buckets.items():
        has_pipe = bucket.pop("_has_pipe") > 0
        has_branch = bucket.pop("_has_branch") > 0
        has_drain = bucket.pop("_has_drain") > 0
        has_area = bucket.pop("_has_area") > 0

        result[code] = {
            "sgg_code": code,
            "full_name": resolver.name_of(code),
            "plant_count": bucket["plant_count"],
            "treatment_capacity": bucket["treatment_capacity"],
            # 노출량. 점수 정규화의 분모입니다. 단위는 Phase 0에서 확인 필요(km 추정).
            "pipe_total_length": bucket["pipe_total_length"] if has_pipe else None,
            # 노후 프록시 1: 지선 중 합류식 비율. 합류식은 구세대 방식입니다.
            "combined_sewer_ratio": (
                safe_ratio(bucket["branch_combined"], bucket["branch_total"])
                if has_branch
                else None
            ),
            # 관리 부실: 분류식으로 만들었는데 연결 안 된 배수설비 비율
            "unconnected_ratio": (
                safe_ratio(
                    bucket["drain_separate_unconnected"],
                    bucket["drain_separate_total"],
                )
                if has_drain
                else None
            ),
            # 면적 기준 분류식화율. 처리장별 `분류식화율`을 단순 평균하면 규모가
            # 다른 처리장이 동일 가중치를 받으므로 면적 합으로 다시 계산합니다.
            "separate_ratio": (
                safe_ratio(bucket["area_separate"], bucket["area_total"])
                if has_area
                else None
            ),
            "_raw": {
                "branch_total": bucket["branch_total"],
                "branch_combined": bucket["branch_combined"],
                "drain_separate_total": bucket["drain_separate_total"],
                "drain_separate_unconnected": bucket["drain_separate_unconnected"],
                "area_total": bucket["area_total"],
                "area_separate": bucket["area_separate"],
            },
        }

    return result, stats


def report(
    aggregated: dict[str, dict],
    resolver: SggResolver,
    stats: dict,
    master_codes: set[str],
) -> None:
    print()
    print(f"입력 {stats['total']:,}행 → 매칭 {stats['resolved']:,} / 미해결 {stats['unresolved']:,}")
    if stats["blank_sgg"]:
        print(f"  `구군` 공란 {stats['blank_sgg']:,}행 (포털 명시 함정: 시도 단독으로 처리)")

    if resolver.unresolved:
        print()
        print(resolver.report_unresolved())

    print()
    print(f"집계된 시군구 {len(aggregated)}개 / 마스터 {len(master_codes)}개")

    only_data, only_map = diff_codes(set(aggregated), master_codes)
    if only_data:
        print(f"  [!] 데이터에만 있음 {len(only_data)}개: {sorted(only_data)}")
    if only_map:
        names = [resolver.name_of(code) for code in sorted(only_map)]
        print(f"  [!] 마스터에만 있음 {len(only_map)}개 (하수관로 데이터 없음):")
        for name in names[:20]:
            print(f"      {name}")
        if len(names) > 20:
            print(f"      ... 외 {len(names) - 20}개")

    # 결측 현황: 점수 계산에서 제외되거나 대체값이 필요한 항목
    print()
    for field in ("pipe_total_length", "combined_sewer_ratio", "unconnected_ratio", "separate_ratio"):
        missing = [code for code, row in aggregated.items() if row[field] is None]
        print(f"  {field:24s} 결측 {len(missing):3d}개")

    print()
    print("=== 광주 5개 구 ===")
    for code in sorted(c for c in aggregated if c.startswith("29")):
        row = aggregated[code]
        pipe = row["pipe_total_length"]
        combined = row["combined_sewer_ratio"]
        unconn = row["unconnected_ratio"]
        print(
            f"  {code} {row['full_name']:18s} "
            f"처리장 {row['plant_count']:2d}  "
            f"연장 {pipe if pipe is None else format(pipe, ',.1f'):>12}  "
            f"합류식 {'  N/A' if combined is None else format(combined, '.3f')}  "
            f"미연결 {'  N/A' if unconn is None else format(unconn, '.3f')}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="하수관로시설별설치현황을 수집해 시군구로 집계합니다.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--key", help="공공데이터포털 Decoding 인증키")
    source.add_argument(
        "--csv",
        type=Path,
        nargs="?",
        const=paths.SEWER_CSV,
        help=f"CSV 경로. 값 없이 --csv 만 주면 {paths.SEWER_CSV.name}",
    )
    parser.add_argument(
        "--master",
        type=Path,
        default=paths.DISTRICTS_MASTER,
        help="시군구 마스터 (기본: 기초자치단체 229개)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=paths.SEWER_BY_SGG,
    )
    parser.add_argument("--endpoint", default=ENDPOINT_2024)
    args = parser.parse_args()

    resolver = SggResolver.from_master(args.master)
    master_codes = set(resolver.names)
    print(f"마스터 로드: {len(master_codes)}개 ({args.master})")

    if args.csv:
        rows = load_from_csv(args.csv)
    else:
        print(f"odcloud 수집: {args.endpoint}")
        rows = fetch_all(args.endpoint, args.key)

    if not rows:
        raise SystemExit("수집된 행이 없습니다.")

    # 첫 행의 키를 찍어 Swagger 컬럼명과 일치하는지 즉시 확인
    print()
    print("응답 컬럼 확인:")
    missing_columns = [
        column
        for column in (COL_SIDO, COL_SGG, COL_PIPE_TOTAL, COL_BRANCH_TOTAL)
        if column not in rows[0]
    ]
    if missing_columns:
        print(f"  [!] 예상 컬럼 없음: {missing_columns}")
        print(f"  실제 컬럼: {list(rows[0].keys())}")
    else:
        print(f"  주요 컬럼 확인됨 (총 {len(rows[0])}개)")

    aggregated, stats = aggregate_by_sgg(rows, resolver)
    report(aggregated, resolver, stats, master_codes)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    payload = sorted(aggregated.values(), key=lambda row: row["sgg_code"])
    with args.out.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)
    print()
    print(f"→ {args.out} ({len(payload)}개)")


if __name__ == "__main__":
    main()
