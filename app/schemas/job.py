import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, HttpUrl, field_validator

from app.models.job import JobStatus


class CreateJobRequest(BaseModel):
    text: str
    webhook_url: Optional[str] = None

    @field_validator("text")
    @classmethod
    def text_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("text must not be empty")
        if len(v) > 5000:
            raise ValueError("text must be at most 5000 characters")
        return v


class JobResponse(BaseModel):
    job_id: uuid.UUID
    status: JobStatus
    char_count: int
    audio_url: Optional[str] = None
    duration_seconds: Optional[float] = None
    error_message: Optional[str] = None
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    message: Optional[str] = None

    class Config:
        from_attributes = True


class CreateJobResponse(BaseModel):
    job_id: uuid.UUID
    status: JobStatus
    char_count: int
    message: str
