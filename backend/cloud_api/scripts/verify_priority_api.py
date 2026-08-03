# priority 도메인 API 검증. MongoDB 서버 없이 돕니다.
#
# mongomock(동기)에 얇은 async 래퍼를 씌워 실제 HTTP 요청을 ASGI로 흘립니다.
# 래퍼는 우리 코드가 실제로 쓰는 연산만 지원하므로, 통과하면 그 연산 집합이
# 맞다는 뜻입니다. priority_engine 의 data/ 산출물이 있어야 합니다.
#
# 필요 패키지: mongomock · httpx
# python3 scripts/verify_priority_api.py

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("MONGODB_URL", "mongodb://localhost:27017")

import mongomock  # noqa: E402
import httpx  # noqa: E402


class AsyncCursor:
    def __init__(self, cursor):
        self._cursor = cursor

    def sort(self, *args, **kwargs):
        self._cursor = self._cursor.sort(*args, **kwargs)
        return self

    def skip(self, n):
        self._cursor = self._cursor.skip(n)
        return self

    def limit(self, n):
        self._cursor = self._cursor.limit(n)
        return self

    async def to_list(self, length=None):
        rows = list(self._cursor)
        return rows if length is None else rows[:length]

    def __aiter__(self):
        self._iter = iter(list(self._cursor))
        return self

    async def __anext__(self):
        try:
            return next(self._iter)
        except StopIteration:
            raise StopAsyncIteration


class AsyncCollection:
    def __init__(self, collection):
        self._c = collection

    def find(self, *args, **kwargs):
        return AsyncCursor(self._c.find(*args, **kwargs))

    async def find_one(self, *args, **kwargs):
        return self._c.find_one(*args, **kwargs)

    async def count_documents(self, *args, **kwargs):
        return self._c.count_documents(*args, **kwargs)

    async def insert_one(self, *args, **kwargs):
        return self._c.insert_one(*args, **kwargs)

    async def insert_many(self, *args, **kwargs):
        return self._c.insert_many(*args, **kwargs)

    async def update_one(self, *args, **kwargs):
        return self._c.update_one(*args, **kwargs)

    async def delete_many(self, *args, **kwargs):
        return self._c.delete_many(*args, **kwargs)

    async def bulk_write(self, operations, ordered=False):
        # mongomock 4.3 + 최신 pymongo 조합에서 UpdateOne._add_to_bulk 가
        # 'sort' kwarg 로 깨집니다. 라이브러리 비호환이므로 여기서 풀어 씁니다.
        for operation in operations:
            self._c.update_one(
                operation._filter, operation._doc, upsert=operation._upsert
            )
        return None

    async def find_one_and_update(self, *args, **kwargs):
        return self._c.find_one_and_update(*args, **kwargs)

    async def create_index(self, *args, **kwargs):
        return None


class AsyncDatabase:
    def __init__(self):
        self._db = mongomock.MongoClient().db

    def __getattr__(self, name):
        return AsyncCollection(self._db[name])

    async def command(self, *args, **kwargs):
        return {"ok": 1}


PASS = FAIL = 0


def check(label, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [OK  ] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label}  {detail}")


async def main():
    from app.domain.priority import loader
    from app.domain.priority.router import router
    from fastapi import FastAPI

    database = AsyncDatabase()
    app = FastAPI()
    app.include_router(router)
    app.state.database = database

    print("[로더]")
    result = await loader.load_scores(database)
    check("적재 성공", result["district_count"] == 229, str(result["district_count"]))
    check("batch_id 가 입력 지문 기반", result["batch_id"].startswith("risk-v2-"), result["batch_id"])
    check("최초 적재는 직전 배치 없음", result["previous_batch_id"] is None)
    check("districts 229개", await database.districts.count_documents({}) == 229)
    check("admin_dongs 3557개(전국)", await database.admin_dongs.count_documents({}) == 3557,
          str(await database.admin_dongs.count_documents({})))

    # 배치 문서가 없어도 priority_meta 로 최신 배치를 찾아야 합니다.
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        print("\n[GET /districts]")
        r = await client.get("/api/priority/districts")
        check("200", r.status_code == 200, r.text[:200])
        body = r.json()
        check("total 229", body["total"] == 229, str(body.get("total")))
        check("1위가 rank 1", body["districts"][0]["rank"] == 1)
        check("meta 봉투 포함", body["meta"]["model_version"] == "risk-v2")
        # 지표 개수는 가중치 개정마다 바뀝니다(2차 개정에서 집중강우 중점관리구역
        # 추가로 6 → 7). 개수를 박는 대신 "쓰는 지표 전부에 한글명이 있다"는
        # 성질을 봅니다 — 프론트가 한글명을 하드코딩하지 않는 근거가 그것입니다.
        names = body["meta"]["display_names"]
        weighted = set(body["meta"]["occurrence_weights"]) | set(
            body["meta"]["impact"]["features"]
        )
        check("가중치 지표 전부에 한글명 있음", weighted <= set(names),
              str(sorted(weighted - set(names))))
        # 노후율 커버리지는 원본 판차에 따라 바뀝니다(2024판 155 → 2025판 171).
        # 특정 숫자를 박으면 원본을 갱신할 때마다 이 테스트가 깨지므로,
        # "일부만 관측된다"는 성질만 확인합니다. 전수(229)가 되면 결측 처리
        # 경로가 통째로 안 타므로 그때는 알아야 합니다.
        aged_coverage = body["meta"]["coverage"]["aged_ratio_25y"]
        check("coverage 노후율은 일부만 관측 (0 < n < 229)",
              0 < aged_coverage < 229, str(body["meta"]["coverage"]))
        check("coverage 콘크리트 229", body["meta"]["coverage"]["concrete_ratio"] == 229,
              str(body["meta"]["coverage"]["concrete_ratio"]))

        r = await client.get("/api/priority/districts", params={"sido": "29"})
        check("시도 필터 광주 5개", r.json()["total"] == 5, str(r.json()["total"]))

        r = await client.get("/api/priority/districts", params={"grade": 5})
        check("5등급 23개", r.json()["total"] == 23, str(r.json()["total"]))

        r = await client.get("/api/priority/districts", params={"limit": 3, "offset": 2})
        check("페이징 동작", [d["rank"] for d in r.json()["districts"]] == [3, 4, 5],
              str([d["rank"] for d in r.json()["districts"]]))

        print("\n[GET /districts/{district}]")
        r = await client.get("/api/priority/districts/29140")
        check("5자리 코드로 조회", r.status_code == 200, r.text[:200])
        detail = r.json()
        check("광주 서구", detail["full_name"] == "광주광역시 서구", detail.get("full_name",""))
        check("contributions 있음", len(detail["contributions"]) == 5, str(len(detail["contributions"])))
        s = sum(detail["contributions"].values())
        check("기여도 합 == base_risk", abs(s - detail["features"]["base_risk"]) < 1e-12,
              f"{s} vs {detail['features']['base_risk']}")
        # 침하는 2026-08-03 실키 수집으로 결측이 해소됐습니다. 지표별 결측 여부를
        # 박아두면 데이터가 채워질 때마다 깨지므로, missing_features 가 실제
        # 지표 이름만 담는지(형식)와 결측 지표가 기여도에서 빠지는지만 봅니다.
        check("missing_features 는 지표 이름만",
              set(detail["missing_features"]) <= set(detail["display_names"]),
              str(detail["missing_features"]))
        check("display_names 동봉", "aged_ratio_25y" in detail["display_names"])

        did = detail["district_id"]
        r2 = await client.get(f"/api/priority/districts/{did}")
        check("int id 로도 조회", r2.status_code == 200 and r2.json()["sgg_code"] == "29140",
              r2.text[:160])

        r = await client.get("/api/priority/districts/99999")
        check("없는 코드 404", r.status_code == 404, str(r.status_code))
        r = await client.get("/api/priority/districts/abc")
        check("잘못된 형식 400", r.status_code == 400, str(r.status_code))

        print("\n[GET /districts/geojson]")
        r = await client.get("/api/priority/districts/geojson")
        check("200", r.status_code == 200, str(r.status_code))
        etag = r.headers.get("etag")
        check("ETag 헤더", bool(etag), str(dict(r.headers)))
        check("Cache-Control", "max-age" in r.headers.get("cache-control", ""))
        r = await client.get("/api/priority/districts/geojson",
                             headers={"If-None-Match": etag})
        check("재요청 304", r.status_code == 304, str(r.status_code))

        print("\n[GET /dongs/geojson]")
        r = await client.get("/api/priority/dongs/geojson", params={"sgg": "29155"})
        check("200", r.status_code == 200, str(r.status_code))
        dongs_geo = r.json()
        sgg_set = {f["properties"]["sgg_code"] for f in dongs_geo["features"]}
        check("sgg 필터 동작", sgg_set == {"29155"}, str(sgg_set))
        check("서구 읍면동 17개", len(dongs_geo["features"]) == 17,
              str(len(dongs_geo["features"])))
        check("adm_code 속성", "adm_code" in dongs_geo["features"][0]["properties"])
        dong_etag = r.headers.get("etag", "")
        check("sgg별 ETag 구분", dong_etag.endswith('-29155"'), dong_etag)
        r = await client.get("/api/priority/dongs/geojson",
                             params={"sgg": "29155"},
                             headers={"If-None-Match": dong_etag})
        check("재요청 304", r.status_code == 304, str(r.status_code))
        r = await client.get("/api/priority/dongs/geojson", params={"sgg": "00000"})
        check("없는 시군구는 빈 목록", r.json()["features"] == [], r.text[:80])

        print("\n[GET /sido]")
        r = await client.get("/api/priority/sido")
        check("17개 시도", len(r.json()) == 17, str(len(r.json())))
        check("1위부터 정렬", r.json()[0]["rank"] == 1)

        print("\n[GET /districts/{id}/dongs]")
        r = await client.get("/api/priority/districts/29140/dongs")
        check("200", r.status_code == 200, r.text[:200])
        body = r.json()
        check("광주 서구 읍면동 목록", body["total"] > 0, str(body["total"]))
        check("Level 2 는 점수화 안 함", body["scored"] is False)

        print("\n[GET /history]")
        r = await client.get("/api/priority/history", params={"district": "29140"})
        check("200", r.status_code == 200, r.text[:200])
        check("이력 1건(최초)", len(r.json()["points"]) == 1, str(len(r.json()["points"])))
        check("점검 이력 없으면 빈 목록", r.json()["inspections"] == [],
              str(r.json()["inspections"]))

        # 실측 비교: 이 구역에서 세션이 돌고 결함이 나왔다면 나란히 실려야 합니다.
        seogu = await database.districts.find_one({"sgg_code": "29140"})
        await database.sessions.insert_one(
            {"id": 9001, "district_id": seogu["id"], "status": "COMPLETED",
             "started_at": "2026-08-01T10:00:00"}
        )
        await database.defects.insert_many(
            [{"id": 1, "session_id": 9001}, {"id": 2, "session_id": 9001}]
        )
        r = await client.get("/api/priority/history", params={"district": "29140"})
        inspections = r.json()["inspections"]
        check("세션 1건 조인", len(inspections) == 1, str(inspections))
        check("결함 2건 집계", inspections[0]["defect_count"] == 2, str(inspections))
        await database.sessions.delete_many({"id": 9001})
        await database.defects.delete_many({"session_id": 9001})

        print("\n[POST /recalculate]")
        r = await client.post("/api/priority/recalculate", json={"reason": "테스트"})
        check("202 Accepted", r.status_code == 202, str(r.status_code))
        accepted = r.json()
        check("batch_id 반환", "batch_id" in accepted, str(accepted))
        check("status_url 반환", accepted["status_url"].startswith("/api/priority/batches/"))
        check("status QUEUED", accepted["status"] == "QUEUED")

        # BackgroundTasks 가 응답 후 실행되므로 여기서는 이미 완료 상태여야 합니다.
        r = await client.get("/api/priority/batches")
        batches = r.json()
        check("배치 기록 생성", len(batches) == 1, str(len(batches)))
        check("완료 상태", batches[0]["status"] == "COMPLETED",
              f"{batches[0]['status']} err={batches[0].get('error')}")
        # 문서의 batch_id(임시 id)는 유지되어야 합니다. 교체하면 202 의
        # status_url 이 완료 순간 404 가 되고, 같은 입력 재적재가 unique
        # 충돌로 RUNNING 에 갇힙니다. 엔진 id 는 engine_batch_id 로만.
        check("임시 batch_id 유지", batches[0]["batch_id"].startswith("pending-"),
              batches[0]["batch_id"])
        check("engine_batch_id 기록",
              (batches[0].get("engine_batch_id") or "").startswith("risk-v2-"),
              str(batches[0].get("engine_batch_id")))
        check("입력 지문 기록", bool(batches[0].get("input_digest")))

        r = await client.get(f"/api/priority/batches/{batches[0]['batch_id']}")
        check("배치 단건 조회 (임시 id)", r.status_code == 200, str(r.status_code))
        r = await client.get(
            f"/api/priority/batches/{batches[0]['engine_batch_id']}"
        )
        check("배치 단건 조회 (엔진 id)", r.status_code == 200, str(r.status_code))
        r = await client.get("/api/priority/batches/pending-없는것")
        check("없는 배치 404", r.status_code == 404, str(r.status_code))

        print("\n[같은 입력 재산정]")
        # 입력이 안 바뀌면 엔진 batch_id 가 같습니다. 두 번째 배치도 완료까지
        # 가야 합니다 (버그였던 케이스: unique 충돌로 RUNNING 에 갇힘).
        r = await client.post(
            "/api/priority/recalculate", json={"reason": "동일 입력 재실행"}
        )
        check("두 번째 202", r.status_code == 202, str(r.status_code))
        second_id = r.json()["batch_id"]
        r = await client.get(f"/api/priority/batches/{second_id}")
        second = r.json()
        check("두 번째도 완료", second["status"] == "COMPLETED",
              f"{second['status']} err={second.get('error')}")
        check("같은 엔진 id", second.get("engine_batch_id") == batches[0]["engine_batch_id"],
              str(second.get("engine_batch_id")))
        # 입력이 같으면 순위도 같습니다. 예전에는 입력이 같은 배치를 건너뛰고 그
        # 이전과 비교해서, 아무것도 안 바뀐 적재에도 변동 수가 나왔습니다.
        check("입력 변화 없음으로 표시", second.get("input_changed") is False,
              str(second.get("input_changed")))
        check("변동 0개로 보고", second.get("changed_ranks") == 0,
              str(second.get("changed_ranks")))

        print("\n[동시 실행 방지]")
        await database.priority_batches.insert_one(
            {"batch_id": "pending-x", "status": "RUNNING",
             "queued_at": batches[0]["queued_at"], "run_engine": False}
        )
        r = await client.post("/api/priority/recalculate", json={})
        check("진행 중이면 409", r.status_code == 409, str(r.status_code))
        await database.priority_batches.delete_many({"batch_id": "pending-x"})

        print("\n[재적재 멱등성]")
        before = await database.priority_scores.count_documents({})
        await loader.load_scores(database)
        after = await database.priority_scores.count_documents({})
        check("같은 배치 재적재 시 중복 없음", before == after == 229, f"{before} → {after}")

    print("\n" + "=" * 56)
    print(f"통과 {PASS}개 / 실패 {FAIL}개")
    return FAIL


if __name__ == "__main__":
    raise SystemExit(1 if asyncio.run(main()) else 0)
