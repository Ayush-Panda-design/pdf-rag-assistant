"""A prompt or output schema edited without a version bump fails here.

Every stored reply and every generations row names its prompt version, so two different prompts
must never share one. When this test fails: bump the version constant in app/prompt.py, then
paste the new hash it prints below.
"""

import hashlib
import json

from pydantic import BaseModel

from app.prompt import (
    DRAFT_ANSWER_PROMPT_VERSION,
    DRAFT_ANSWER_SYSTEM_PROMPT,
    FORMAT_PICK_PROMPT_VERSION,
    FORMAT_PICK_SYSTEM_PROMPT,
    INTENT_PROMPT_VERSION,
    INTENT_SYSTEM_PROMPT,
    LETTER_PROMPT_VERSION,
    LETTER_RULEBOOK_RULE,
    LETTER_SYSTEM_PROMPT,
    PROMPT_VERSION,
    QA_CLARIFY_RULE,
    QA_NO_CLARIFY_RULE,
    QA_SYSTEM_PROMPT,
    RULE_PICK_PROMPT_VERSION,
    RULE_PICK_SYSTEM_PROMPT,
    DraftAnswers,
    FormatPick,
    IntentOutput,
    LetterModelOutput,
    QAModelOutput,
    RulePick,
)

PINNED = {
    "format-pick-v1": "145b8c926e700cbd59ddfa6290a9bb3dfe32f4e560613efb9711d38bf58a3556",
    "qa-v10": "14b22a3d6ffa32d6b6ecc4da718a211049bd941b4c15697682c2455a0a933f05",
    "letter-v8": "7eb16b01b3f34b0d4474586b351b1a09d1e9b056306acebaa77decf344b600d6",
    "draft-answer-v1": "03826222491c4477bada41d224e766794b3fd61220ba779e9ccb86223065894f",
    "rule-pick-v1": "332fa67321c272f71b681c9b24bd8a8d8a9c640139d47333dfd0b2617fe60ec9",
    "intent-v5": "17c1c2d3540d942b32f7bc161f653537f0dd075de7eb5134798931ef9cc9eff6",
}


def _fingerprint(prompt: str, schema: type[BaseModel]) -> str:
    schema_json = json.dumps(schema.model_json_schema(), sort_keys=True)
    return hashlib.sha256(
        (prompt + hashlib.sha256(schema_json.encode()).hexdigest()).encode()
    ).hexdigest()


def test_each_prompt_version_names_exactly_one_prompt_and_schema() -> None:
    current = {
        PROMPT_VERSION: _fingerprint(
            QA_SYSTEM_PROMPT + QA_CLARIFY_RULE + QA_NO_CLARIFY_RULE, QAModelOutput
        ),
        LETTER_PROMPT_VERSION: _fingerprint(
            LETTER_SYSTEM_PROMPT + LETTER_RULEBOOK_RULE, LetterModelOutput
        ),
        DRAFT_ANSWER_PROMPT_VERSION: _fingerprint(DRAFT_ANSWER_SYSTEM_PROMPT, DraftAnswers),
        RULE_PICK_PROMPT_VERSION: _fingerprint(RULE_PICK_SYSTEM_PROMPT, RulePick),
        FORMAT_PICK_PROMPT_VERSION: _fingerprint(FORMAT_PICK_SYSTEM_PROMPT, FormatPick),
        INTENT_PROMPT_VERSION: _fingerprint(INTENT_SYSTEM_PROMPT, IntentOutput),
    }
    for version, digest in current.items():
        assert version in PINNED, f"New prompt version {version}: add it with hash {digest}"
        assert PINNED[version] == digest, (
            f"The prompt or schema for {version} changed without a version bump. "
            f"Bump the version, then pin the new hash: {digest}"
        )
