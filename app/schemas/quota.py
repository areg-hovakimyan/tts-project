from datetime import date

from pydantic import BaseModel


class QuotaResponse(BaseModel):
    chars_used: int
    chars_limit: int
    chars_remaining: int
    requests_count: int
    period_start: date
    period_end: date
