from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

Query = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class SearchRequest(BaseModel):
    query: Query
    top_k: int | None = Field(default=None, ge=1, le=20)
    mode: Literal["hybrid", "dense", "fulltext"] = "hybrid"


class SearchHit(BaseModel):
    chunk_id: str
    page_start: int
    page_end: int
    section: str | None
    text: str
    score: float
    similarity: float | None


class SearchResponse(BaseModel):
    query: str
    mode: str
    results: list[SearchHit]
