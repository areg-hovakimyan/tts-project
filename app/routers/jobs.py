import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_api_key, get_db
from app.models.api_key import APIKey
from app.models.job import JobStatus
from app.repositories.job_repo import JobRepository
from app.schemas.job import CreateJobRequest, CreateJobResponse, JobResponse
from app.services import job_service
from app.services.quota_service import check_quota

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])


@router.post("", status_code=status.HTTP_202_ACCEPTED, response_model=CreateJobResponse)
async def submit_job(
    body: CreateJobRequest,
    api_key: APIKey = Depends(get_api_key),
    db: AsyncSession = Depends(get_db),
):
    char_count = len(body.text)

    # Quota check
    within_quota = await check_quota(api_key.id, char_count, api_key.chars_limit)
    if not within_quota:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Monthly character quota exceeded",
        )

    job = await job_service.create_job(
        session=db,
        api_key_id=api_key.id,
        text=body.text,
        webhook_url=body.webhook_url,
    )

    # Enqueue TTS task
    from app.tasks.tts import synthesize_speech
    task = synthesize_speech.apply_async(args=[str(job.id)], queue="tts")

    # Store celery task ID
    job.celery_task_id = task.id
    await db.commit()
    await db.refresh(job)

    return CreateJobResponse(
        job_id=job.id,
        status=job.status,
        char_count=job.char_count,
        message="Job submitted successfully",
    )


@router.get("/{job_id}", response_model=JobResponse)
async def get_job(
    job_id: uuid.UUID,
    api_key: APIKey = Depends(get_api_key),
    db: AsyncSession = Depends(get_db),
):
    repo = JobRepository(db)
    job = await repo.get_by_id(job_id)

    if job is None or job.api_key_id != api_key.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")

    audio_url: Optional[str] = None
    if job.status in (
        JobStatus.completed,
        JobStatus.webhook_pending,
        JobStatus.webhook_delivered,
    ):
        audio_url = f"/api/v1/jobs/{job_id}/audio"

    return JobResponse(
        job_id=job.id,
        status=job.status,
        char_count=job.char_count,
        audio_url=audio_url,
        duration_seconds=job.duration_seconds,
        error_message=job.error_message,
        created_at=job.created_at,
        started_at=job.started_at,
        completed_at=job.completed_at,
    )


@router.get("/{job_id}/audio")
async def get_audio(
    job_id: uuid.UUID,
    api_key: APIKey = Depends(get_api_key),
    db: AsyncSession = Depends(get_db),
):
    repo = JobRepository(db)
    job = await repo.get_by_id(job_id)

    if job is None or job.api_key_id != api_key.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")

    if job.audio_path is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Audio not yet available",
        )

    import os
    if not os.path.exists(job.audio_path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Audio file not found on disk",
        )

    return FileResponse(
        path=job.audio_path,
        media_type="audio/wav",
        filename=f"{job_id}.wav",
    )
