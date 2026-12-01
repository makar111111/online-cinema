from datetime import date
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, SecretStr

from app.accounts.models import Gender, Role


def validate_password(password: SecretStr) -> SecretStr:
    value = password.get_secret_value()
    if not 8 <= len(value) <= 128 or not all(
        any(check(character) for character in value)
        for check in (str.islower, str.isupper, str.isdigit)
    ):
        raise ValueError("Use 8–128 characters, including upper and lowercase letters and a digit")
    return password


StrongPassword = Annotated[SecretStr, AfterValidator(validate_password)]


class RegistrationRequest(BaseModel):
    email: EmailStr
    password: StrongPassword


class RegisteredUser(BaseModel):
    id: int
    email: EmailStr
    is_active: bool


class ActivationRequest(BaseModel):
    token: Annotated[str, Field(min_length=1, max_length=256)]


class ResendActivationRequest(BaseModel):
    email: EmailStr


class PasswordResetRequest(BaseModel):
    email: EmailStr


class PasswordResetConfirmation(BaseModel):
    token: Annotated[SecretStr, Field(min_length=1, max_length=256)]
    new_password: StrongPassword


class PasswordChangeRequest(BaseModel):
    old_password: Annotated[SecretStr, Field(min_length=1, max_length=128)]
    new_password: StrongPassword


class LoginRequest(BaseModel):
    email: EmailStr
    password: Annotated[SecretStr, Field(min_length=1, max_length=128)]


class RefreshRequest(BaseModel):
    refresh_token: Annotated[SecretStr, Field(min_length=1, max_length=2048)]


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class AccountResponse(RegisteredUser):
    role: Role


class ProfileInput(BaseModel):
    first_name: Annotated[str | None, Field(max_length=100)] = None
    last_name: Annotated[str | None, Field(max_length=100)] = None
    avatar: Annotated[str | None, Field(max_length=500)] = None
    gender: Gender | None = None
    date_of_birth: date | None = None
    info: str | None = None


class ProfileResponse(ProfileInput):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
