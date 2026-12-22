"""Every response schema sent to the provider must be one Gemini accepts.

Gemini refuses the whole request (HTTP 400 INVALID_ARGUMENT) when an enum value is empty. The
fake LLM used elsewhere never sees the schema, so this is the only test that would catch it.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import BaseModel

from app.prompt import (
    NO_SOURCE,
    DraftExtraction,
    IntentOutput,
    LetterModelOutput,
    QAModelOutput,
    QuestionPart,
    _choice_of,
    letter_output_schema,
    qa_output_schema,
)

IDS = [f"S{n}" for n in range(1, 11)]  # ten sources, as in the failing production request

SENT_TO_PROVIDER: dict[str, type[BaseModel]] = {
    "qa": qa_output_schema(IDS),
    "qa (no sources)": QAModelOutput,
    "letter": letter_output_schema(IDS),
    "letter (no sources)": LetterModelOutput,
    "intent": IntentOutput,
    "draft extraction": DraftExtraction,
}


def _enums(node: Any) -> Iterator[list[Any]]:
    if isinstance(node, dict):
        if "enum" in node:
            yield node["enum"]
        if "const" in node:
            yield [node["const"]]
        for value in node.values():
            yield from _enums(value)
    elif isinstance(node, list):
        for value in node:
            yield from _enums(value)


@pytest.mark.parametrize("name", list(SENT_TO_PROVIDER))
def test_no_enum_value_sent_to_the_provider_is_empty(name: str) -> None:
    schema = SENT_TO_PROVIDER[name].model_json_schema()
    empty = [values for values in _enums(schema) if any(v == "" for v in values)]
    assert empty == [], f"{name} schema has an empty enum value: {empty}"


def test_a_question_part_with_no_source_says_none() -> None:
    schema = qa_output_schema(IDS).model_json_schema()
    sources = [values for values in _enums(schema) if NO_SOURCE in values]
    assert sources == [[*IDS, NO_SOURCE]]
    # Replies are parsed with the plain model, so "none" and old stored "" both still parse.
    assert QuestionPart(asked="fee", source=NO_SOURCE).source == "none"
    assert QuestionPart(asked="fee", source="").source == ""


def test_an_empty_choice_is_refused_before_it_reaches_the_provider() -> None:
    with pytest.raises(ValueError, match="must not be empty"):
        _choice_of(["S1", ""])
