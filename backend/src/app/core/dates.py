"""Today's date for the prompts. A model has no clock, so every request carries the date."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def utc_now() -> datetime:
    """The one place the current time is read, so a test can pin it."""
    return datetime.now(UTC)


def _zone(name: str | None) -> tuple[ZoneInfo | None, str]:
    """The browser's IANA zone ("Asia/Kolkata"), or UTC when it is missing or not a real zone."""
    if name:
        try:
            return ZoneInfo(name), name
        except (ZoneInfoNotFoundError, ValueError, OSError):
            pass
    return None, "UTC"


def todays_date_line(timezone: str | None = None) -> str:
    """One line for the top of a prompt, e.g. "Today's date: Monday, 21 December 2026 (2026-12-21),
    time zone Asia/Kolkata." The date is written two ways, so a letter may use either."""
    zone, label = _zone(timezone)
    now = utc_now().astimezone(zone) if zone else utc_now()
    return f"Today's date: {now:%A}, {now.day} {now:%B %Y} ({now:%Y-%m-%d}), time zone {label}."
