"""File downloads."""

from urllib.parse import quote

from fastapi import Response

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def word_file(name: str, content: bytes) -> Response:
    """A Word download. It is personal, so nothing on the way may keep a copy."""
    return Response(
        content=content,
        media_type=DOCX,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
            "Cache-Control": "no-store",
        },
    )
