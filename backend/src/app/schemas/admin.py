from datetime import datetime

from pydantic import BaseModel


class AdminUserView(BaseModel):
    id: str
    email: str
    name: str
    signs_in_with: list[str]
    created_at: datetime
    last_login_at: datetime | None


class AdminUsersView(BaseModel):
    total: int
    signed_in_ever: int
    users: list[AdminUserView]
