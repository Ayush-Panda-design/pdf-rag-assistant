"""Text people type into a document, made safe to keep and to put in a Word file."""

import re
from typing import Annotated, Any

from pydantic import BeforeValidator

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")  # neither Postgres nor Word holds these


def plain(value: Any) -> Any:
    if not isinstance(value, str):
        return value  # refused by the type itself
    return _CONTROL.sub("", value.replace("\r\n", "\n").replace("\r", "\n"))


PlainText = Annotated[str, BeforeValidator(plain)]
