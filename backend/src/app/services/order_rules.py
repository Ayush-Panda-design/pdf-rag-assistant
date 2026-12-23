"""Answers which rules of the manual a court order comes under.

The rules are picked and checked as for a court document (see `Rulebook`): the words and figures of
each really stand on the page it names. Code counts and lists them; no model writes this reply."""

from collections.abc import Sequence

from app.drafting.rules import Rule, doubts
from app.prompt import (
    ORDER_RULES_NONE,
    PREPARE_DOCUMENT_OPTION,
    RULE_PICK_PROMPT_VERSION,
    render_order_rule,
    render_order_rules,
)
from app.schemas.chat import ClaimView
from app.services.grounding import rule_view
from app.services.turn import GenerationRecord, Turn, add_tokens


def order_rules_turn(
    rules: Sequence[Rule], records: Sequence[GenerationRecord], *, offer_document: bool
) -> Turn:
    """`rules` are in the order to show them, with those in doubt last."""
    turn = Turn(
        kind="insufficient_context",
        text=ORDER_RULES_NONE,
        prompt_version=RULE_PICK_PROMPT_VERSION,
        reason="no_rules",
        tokens_in=add_tokens(*(r.tokens_in for r in records)),
        tokens_out=add_tokens(*(r.tokens_out for r in records)),
        timings_ms={"llm": float(sum(r.latency_ms or 0 for r in records))},
        generations=list(records),
    )
    if not rules:
        return turn
    in_doubt = len(doubts(rules))
    opening = render_order_rules(len(rules) - in_doubt, in_doubt)
    turn.kind, turn.reason = "answer", "ok"
    turn.claims = [ClaimView(kind="fact", text=opening, source_ids=[])]
    for number, rule in enumerate(rules, start=1):
        source_id = f"S{number}"
        line = render_order_rule(number, rule.sentence(), rule.page, rule.question)
        turn.claims.append(ClaimView(kind="fact", text=line, source_ids=[source_id]))
        turn.citations.append(rule_view(source_id, rule))
    turn.text = "\n".join(claim.text for claim in turn.claims)
    if offer_document:
        turn.options = [PREPARE_DOCUMENT_OPTION]
    return turn
