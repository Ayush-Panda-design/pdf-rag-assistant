"""Shortening text that is read by a model or a search with a limited size."""


def gist(text: str, limit: int) -> str:
    """The beginning and the end of a long text: a request says first what is wanted, and its
    details follow. Text within the limit is returned as it is."""
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half].rstrip()} \u2026 {text[-half:].lstrip()}"
