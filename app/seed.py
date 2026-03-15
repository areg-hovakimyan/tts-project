"""Utility to create an API key for manual testing."""
import hashlib
import secrets
import uuid

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import settings
from app.models.api_key import APIKey


def create_key(name: str = "test-key", chars_limit: int = 0) -> str:
    raw_key = secrets.token_hex(32)
    key_hash = hashlib.sha256(raw_key.encode()).hexdigest()

    engine = create_engine(settings.SYNC_DATABASE_URL)
    with Session(engine) as session:
        api_key = APIKey(
            id=uuid.uuid4(),
            key_hash=key_hash,
            key_raw=raw_key,
            name=name,
            chars_limit=chars_limit,
            is_active=True,
        )
        session.add(api_key)
        session.commit()

    print(f"API Key created!")
    print(f"  Name:  {name}")
    print(f"  Key:   {raw_key}")
    print(f"  Limit: {chars_limit:,} chars/month")
    return raw_key


if __name__ == "__main__":
    create_key()
