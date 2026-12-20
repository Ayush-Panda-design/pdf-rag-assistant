"""Recognises the most common small talk without calling a model. Pure, no database.

Only a whole message that is exactly a known phrase counts. "hi, what is the late fee?" does not
match, so a real question is never answered with small talk here.
"""

import re

from app.prompt import ChatIntent

_PHRASES: dict[ChatIntent, tuple[str, ...]] = {
    "greeting": (
        "hi",
        "hii",
        "hello",
        "hey",
        "hi there",
        "hello there",
        "hey there",
        "good morning",
        "good afternoon",
        "good evening",
        "namaste",
    ),
    "thanks": (
        "thanks",
        "thank you",
        "thank you so much",
        "thank you very much",
        "thanks a lot",
        "many thanks",
        "thx",
        "ty",
    ),
    "goodbye": ("bye", "bye bye", "goodbye", "good night", "see you", "see you later"),
    "small_talk": ("how are you", "how are you doing", "how r u", "whats up"),
    "about_assistant": (
        "who are you",
        "what are you",
        "what can you do",
        "what do you do",
        "how can you help me",
        "can you read my document",
        "can you read my documents",
        "can u read my document",
        "can u read my documents",
    ),
}
# An acknowledgement, unless the last reply asked something: then it may be the answer to it.
_ACKNOWLEDGEMENTS = ("ok", "okay", "cool", "great", "nice", "got it", "perfect")

_LOOKUP: dict[str, ChatIntent] = {
    phrase: intent for intent, phrases in _PHRASES.items() for phrase in phrases
}


def _plain(message: str) -> str:
    text = re.sub(r"['\u2019]", "", message.casefold())
    text = " ".join(re.sub(r"[^\w\s]|_", " ", text).split())
    return re.sub(r"(.)\1{2,}", r"\1", text)  # "hiiii" and "heyyy"


def match_shortcut(message: str, *, awaiting_reply: bool) -> ChatIntent | None:
    """The kind of small talk this is, or None when the message needs a closer look."""
    text = _plain(message)
    if text in _ACKNOWLEDGEMENTS:
        return None if awaiting_reply else "thanks"
    return _LOOKUP.get(text)
