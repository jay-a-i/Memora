from pydantic import BaseModel


class HealthCheckResponse(BaseModel):
    status: str = "healthy"
    database: dict[str, str]
    version: str


class ErrorResponse(BaseModel):
    detail: str
    error_code: str | None = None
