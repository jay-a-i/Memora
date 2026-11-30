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
_USERNAME_RE = re.compile(r"^[a-z0-9_.]{3,32}$")

class LoginRequest(BaseModel):
    email: str = Field(
        ...,
        max_length=255,
        description="a valid email address",
        examples=["jay@example.com"],
    )
    password: SecretStr = Field(
        ...,
        min_length=8,
        max_length=16,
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

        if not 8 <= len(v) <= 16:
            raise ValueError("password must be 8-16 characters")

        return v



class SignUpRequest(BaseModel):
    email: str = Field(
        ...,
        max_length=255,
        description="a valid email address",
        examples=["jay@example.com"],

    )
    password: str = Field(
        ...,
        min_length=8,
        max_length=16,
    )

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        v = v.strip()
        return str(_EMAIL.validate_python(v)).lower()

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        if not 8 <= len(v) <= 16:
            raise ValueError("password must be 8-16 characters")
        return v