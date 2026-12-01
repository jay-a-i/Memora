import re
from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    SecretStr,
    TypeAdapter,
    field_validator,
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
        min_length=8,
        max_length=128,
    )

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        v = v.strip()
        return str(_EMAIL.validate_python(v)).lower()

    @field_validator("password", mode="before")
    @classmethod
    def validate_password(cls, v):
        if isinstance(v, SecretStr):
            v = v.get_secret_value()

        if not isinstance(v, str):
            return v

        if not 8 <= len(v) <= 128:
            raise ValueError("password must be 8-128 characters")

        return v



class SignUpRequest(BaseModel):
    email: str = Field(
        ...,
        max_length=255,
        description="a valid email address",
        examples=["memora@example.com"],

    )
    password: SecretStr = Field(
        ...,
        min_length=8,
        max_length=128,
    )

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        v = v.strip()
        return str(_EMAIL.validate_python(v)).lower()

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        if not 8 <= len(v) <= 128:
            raise ValueError("password must be 8-128 characters")
        return v