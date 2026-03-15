import hashlib
import secrets
import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_db
from app.models.api_key import APIKey
from app.schemas.auth import LoginRequest, LoginResponse

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post("/login", response_model=LoginResponse)
async def login(body: LoginRequest, db: AsyncSession = Depends(get_db)):
    username = body.username.strip()
    if not username:
        raise HTTPException(status_code=422, detail="Username cannot be empty")

    result = await db.execute(select(APIKey).where(APIKey.name == username))
    existing = result.scalar_one_or_none()

    if existing:
        return LoginResponse(username=existing.name, api_key=existing.key_raw, created=False)

    raw_key = secrets.token_hex(32)
    api_key = APIKey(
        id=uuid.uuid4(),
        key_hash=hashlib.sha256(raw_key.encode()).hexdigest(),
        key_raw=raw_key,
        name=username,
        chars_limit=0,
        is_active=True,
    )
    db.add(api_key)
    await db.commit()

    return LoginResponse(username=username, api_key=raw_key, created=True)
