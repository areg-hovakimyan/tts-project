from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.db import AsyncSessionLocal

router = APIRouter()


@router.get("/health")
async def health_check():
    db_status = "ok"
    redis_status = "ok"

    try:
        async with AsyncSessionLocal() as session:
            await session.execute(text("SELECT 1"))
    except Exception:
        db_status = "fail"

    try:
        import redis.asyncio as aioredis
        from app.config import settings
        client = aioredis.from_url(settings.REDIS_URL)
        await client.ping()
        await client.aclose()
    except Exception:
        redis_status = "fail"

    healthy = db_status == "ok" and redis_status == "ok"
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={"status": "ok" if healthy else "degraded", "db": db_status, "redis": redis_status},
    )
