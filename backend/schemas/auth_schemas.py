from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    TypeAdapter,
    field_validator,
    model_validator,
)

_EMAIL = TypeAdapter(EmailStr)
_USERNAME = TypeAdapter(str)


class LoginRequest(BaseModel):
    username_or_email: str = Field(
        ...,
        max_length=255,
        description="username or email address",
        examples=["jdoe", "memora@example.com"],
    )
    password: SecretStr = Field(
        ...,
        min_length=12,
        max_length=128,
    )

    @field_validator("username_or_email")
    @classmethod
    def validate_username_or_email(cls, v: str) -> str:
        v = v.strip().lower()
        if "@" in v:
            return str(_EMAIL.validate_python(v))
        return v


class SignUpRequest(BaseModel):
    username: str = Field(
        ...,
        max_length=128,
        description="Unique username",
        examples=["jdoe"],
    )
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

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        v = v.strip().lower()
        if not v:
            raise ValueError("Username is required")
        if not v.replace("_", "").replace("-", "").isalnum():
            raise ValueError("Username may only contain letters, numbers, underscores and hyphens")
        return v

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        v = v.strip()
        return str(_EMAIL.validate_python(v)).lower()


class UserMetadata(BaseModel):
    id: UUID
    username: str
    email: EmailStr
    role: Literal["user", "admin"]
    email_verified_at: datetime | None

    model_config = ConfigDict(from_attributes=True)


class UserResponse(BaseModel):
    """Response for signup and login.

    The session token travels only in the HttpOnly cookie set by the same
    response. It is deliberately absent from this JSON body.
    """

    user_metadata: UserMetadata


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=1)
    new_password: SecretStr = Field(..., min_length=12, max_length=128)
    confirm_password: SecretStr = Field(..., min_length=12, max_length=128)

    @model_validator(mode="after")
    def verify_passwords_match(self) -> Self:
        if self.new_password.get_secret_value() != self.confirm_password.get_secret_value():
            raise ValueError("Passwords do not match")
        return self


class VerifyEmailRequest(BaseModel):
    token: str


class VerificationResponse(BaseModel):
    message: str


class EmailOnlyRequest(BaseModel):
    email: str = Field(..., max_length=255)

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        v = v.strip()
        return str(_EMAIL.validate_python(v)).lower()


class ForgotPasswordRequest(EmailOnlyRequest):
    pass


class DeleteAccountRequest(BaseModel):
    password: SecretStr = Field(..., min_length=1, max_length=128)
