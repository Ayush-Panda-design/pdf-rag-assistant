"""Request ID carried in a context variable so every log line and error body can include it."""

import re
from contextvars import ContextVar
from uuid import uuid4

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def new_request_id(incoming: str | None) -> str:
    """Accept a well-formed client ID, otherwise generate one (avoids log injection)."""
    if incoming and _VALID_ID.match(incoming):
        return incoming
    return uuid4().hex


def current_request_id() -> str:
    return request_id_var.get()
