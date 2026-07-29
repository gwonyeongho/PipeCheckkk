from pymongo import ASCENDING, DESCENDING
from pymongo.asynchronous.database import AsyncDatabase


async def ensure_database_indexes(database: AsyncDatabase) -> None:
    await database.sessions.create_index("id", unique=True)
    await database.sessions.create_index([("started_at", DESCENDING)])

    await database.defects.create_index("id", unique=True)
    await database.defects.create_index([("session_id", ASCENDING)])

    await database.drive_logs.create_index("id", unique=True)
    await database.drive_logs.create_index([("session_id", ASCENDING)])

    await database.reports.create_index("id", unique=True)
    await database.reports.create_index([("session_id", ASCENDING)])

    await database.reconstructions.create_index("id", unique=True)
    await database.reconstructions.create_index([("session_id", ASCENDING)])

    await database.robots.create_index("id", unique=True)
    await database.operators.create_index("id", unique=True)
    await database.counters.create_index("_id")
