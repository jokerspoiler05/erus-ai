from datetime import datetime

from pydantic import BaseModel, ConfigDict


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    status: str
    style: str | None = None
    result_url: str | None = None
    error: str | None = None
    created_at: datetime | None = None
    completed_at: datetime | None = None


class JobCreated(BaseModel):
    job_id: str
    status: str


class HealthOut(BaseModel):
    app: str
    version: str
    status: str
    database: str
    storage: str
    engines: dict[str, bool]


class ErrorOut(BaseModel):
    detail: str
