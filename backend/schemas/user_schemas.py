from typing import Literal
from datetime import datetime
from uuid import UUID
from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    SecretStr,
    TypeAdapter,
    field_validator,
    ConfigDict
)

_EMAIL = TypeAdapter(EmailStr)

class LoginRequest(BaseModel):
    email: str = Field(
        ...,
        max_length=255,
        description="a valid email address",
        examples=["memora@example.com"],
    )
    password: SecretStr = Field(
        ...,
        min_length=12,
        max_length=128,
    )

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        v = v.strip()
        return str(_EMAIL.validate_python(v)).lower()




class SignUpRequest(BaseModel):
    email: str = Field(
        ...,
        max_length=255,
        description="a valid email address",
        examples=["memora@example.com"],

    )
    password: SecretStr = Field(
        ...,
        min_length=12,
        max_length=128,
    )

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        v = v.strip()
        return str(_EMAIL.validate_python(v)).lower()


class UserResponse(BaseModel):
    id: UUID
    email: EmailStr
    role: Literal["user", "admin"]
    email_verified_at: datetime | None

    model_config = ConfigDict(from_attributes=True)