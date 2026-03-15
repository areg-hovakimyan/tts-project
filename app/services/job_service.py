import uuid
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.job import Job, JobStatus
from app.repositories.job_repo import JobRepository


async def create_job(
    session: AsyncSession,
    api_key_id: uuid.UUID,
    text: str,
    webhook_url: Optional[str],
) -> Job:
    repo = JobRepository(session)
    job = await repo.create(
        api_key_id=api_key_id,
        text=text,
        char_count=len(text),
        status=JobStatus.queued,
        webhook_url=webhook_url,
    )
    return job
