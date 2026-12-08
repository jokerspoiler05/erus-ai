from datetime import datetime
from pydantic import BaseModel

class JobOut(BaseModel):
    id: str
    kind: str
    status: str
    result_url: str | None = None
    error: str | None = None
    created_at: datetime | None = None

    class Config:
        from_attributes = True

class HealthOut(BaseModel):
    app: str
    version: str
    status: str
    backend: str
    storage: str
    engines: dict[str, bool]
