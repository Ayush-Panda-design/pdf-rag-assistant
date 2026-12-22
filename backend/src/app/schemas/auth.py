from typing import Literal

from pydantic import BaseModel, Field


class SignupRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=128)
    name: str = Field(default="", max_length=80)


class LoginRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=128)


class GoogleLoginRequest(BaseModel):
    credential: str = Field(min_length=10, max_length=4096)


class UserView(BaseModel):
    id: str
    email: str
    name: str
    picture_url: str | None
    has_password: bool
    has_google: bool
    is_admin: bool = False
    # This person's upload limits: administrators upload the rulebooks and get larger ones.
    max_upload_mb: int = 20
    max_pdf_pages: int = 300


class AuthConfig(BaseModel):
    """What the sign-in screen needs before anyone is signed in."""

    mode: Literal["session", "demo"]
    google_client_id: str | None
    password_min_length: int


class UsageItem(BaseModel):
    used: int
    limit: int
    resets_in_seconds: int


class UsageView(BaseModel):
    chat_per_minute: UsageItem
    chat_per_day: UsageItem
    uploads_per_day: UsageItem
    documents: UsageItem
