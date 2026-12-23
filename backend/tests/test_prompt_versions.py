"""A prompt or output schema edited without a version bump fails here.

Every stored reply and every generations row names its prompt version, so two different prompts
must never share one. When this test fails: bump the version constant in app/prompt.py, then
paste the new hash it prints below.
"""

import hashlib
import json

from pydantic import BaseModel

from app.prompt import (
    BOOK_SEARCH_PROMPT_VERSION,
    BOOK_SEARCH_SYSTEM_PROMPT,
    BOOK_SKIM_PROMPT_VERSION,
    BOOK_SKIM_SYSTEM_PROMPT,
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
    BookSearch,
    BookSkim,
    DraftAnswers,
    FormatPick,
    IntentOutput,
    LetterModelOutput,
    QAModelOutput,
    RulePick,
)

PINNED = {
    "book-skim-v1": "6f92dfb4c7bce59c2ab156d3fe839eb659f2b21355e53254df10811e8c7f0019",
    "book-search-v1": "3f98e88fdd5ee6e260a3a3669d1a031abebd9a4fbe32cb6bc76a3b6fffd03ac0",
    "format-pick-v1": "145b8c926e700cbd59ddfa6290a9bb3dfe32f4e560613efb9711d38bf58a3556",
    "qa-v11": "c32dd2fad29f6f90125c0e5737e9f49301c4c3fdd41586effeffcc827a333db3",
    "letter-v9": "9c17feca7c257fc37372587358b4bfd182da8e6f32a58d4d10cfc467236dd429",
    "draft-answer-v1": "03826222491c4477bada41d224e766794b3fd61220ba779e9ccb86223065894f",
    "rule-pick-v2": "c7b9fb3d61c4f09d127b709af799669feea6f1caf1760f7fd6ab3e26964ba49e",
    "intent-v6": "5ac9d88dfeac4fe90c2014919c471f90cde6022f80a84149f6980ca545f216f2",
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
        BOOK_SEARCH_PROMPT_VERSION: _fingerprint(BOOK_SEARCH_SYSTEM_PROMPT, BookSearch),
        BOOK_SKIM_PROMPT_VERSION: _fingerprint(BOOK_SKIM_SYSTEM_PROMPT, BookSkim),
        INTENT_PROMPT_VERSION: _fingerprint(INTENT_SYSTEM_PROMPT, IntentOutput),
    }
    for version, digest in current.items():
        assert version in PINNED, f"New prompt version {version}: add it with hash {digest}"
        assert PINNED[version] == digest, (
            f"The prompt or schema for {version} changed without a version bump. "
            f"Bump the version, then pin the new hash: {digest}"
        )
