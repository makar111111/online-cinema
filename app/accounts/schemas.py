from typing import Annotated

from pydantic import BaseModel, EmailStr, Field, SecretStr, field_validator


class RegistrationRequest(BaseModel):
    email: EmailStr
    password: SecretStr

    @field_validator("password")
    @classmethod
    def validate_password(cls, password: SecretStr) -> SecretStr:
        value = password.get_secret_value()
        if not 8 <= len(value) <= 128 or not all(
            any(check(character) for character in value)
            for check in (str.islower, str.isupper, str.isdigit)
        ):
            raise ValueError("Use 8–128 characters, including upper and lowercase letters and a digit")
        return password


class RegisteredUser(BaseModel):
    id: int
    email: EmailStr
    is_active: bool


class ActivationRequest(BaseModel):
    token: Annotated[str, Field(min_length=1, max_length=256)]


class ResendActivationRequest(BaseModel):
    email: EmailStr
