import { useState } from "react";

import type { DraftRule } from "../../api/types";
import { OpenPageButton } from "../documents/PageViewer";
import { ruleKey } from "./useDraftForm";
import type { DraftForm } from "./useDraftForm";

const nameOf = ({ provision, law }: DraftRule) => (provision ? `${provision}, ${law}` : law);

function whyHere({ states, origin }: DraftRule): string {
  if (states) return `It provides that ${states}.`;
  if (origin === "usual") return "Named in the department's standard wording. This is where it starts.";
  return "Used in wording you asked for in the chat.";
}

/** A rule with its page, and its words as they were read from the scanned book. */
function RuleText({ rule }: { rule: DraftRule }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <h3>{nameOf(rule)}</h3>
      <p>{whyHere(rule)}</p>
      <div className="buttons">
        <OpenPageButton book={rule.book} page={rule.page} excerpt={rule.excerpt} />
        <button type="button" className="link-button" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "Hide the passage" : "Read the passage"}
        </button>
      </div>
      {open && <blockquote className="quote">{rule.excerpt}</blockquote>}
    </>
  );
}

/** The app found a rule but cannot tell whether it fits this case: the officer decides. */
export function RuleQuestion({ rule, form }: { rule: DraftRule; form: DraftForm }) {
  const part = ruleKey(rule.key);
  const problem = form.problemOf(part);
  const now = form.draft.rules.find((other) => other.key === rule.key);
  const isOpen = now?.origin === "doubt";
  return (
    <>
      <p className="rule-asked">{rule.question}</p>
      <RuleText rule={rule} />
      {isOpen && !form.isSaving(part) ? (
        <div className="buttons">
          <button type="button" className="button pill" onClick={() => void form.answerRule(rule.key, true)}>
            Yes, use this rule
          </button>
          <button type="button" className="button pill" onClick={() => void form.answerRule(rule.key, false)}>
            No, leave it out
          </button>
        </div>
      ) : (
        <p className="settled">{isOpen ? "Saving…" : now ? "Used in the document" : "Left out"}</p>
      )}
      {problem && (
        <p className="field-problem" role="alert">
          {problem.message}
        </p>
      )}
    </>
  );
}

/** Every rule of the manual the document relies on. */
export function Rules({ form }: { form: DraftForm }) {
  const { rules } = form.draft;
  if (rules.length === 0) return <p className="hint">No rule of the manual is used in this document yet.</p>;
  return (
    <>
      <p className="hint">
        Found by the AI in the scanned manual. Compare each one with its page before you rely on it; whether it
        applies is your decision.
      </p>
      <ul className="cards">
        {rules.map((rule) => (
          <li key={rule.key}>
            {rule.origin === "doubt" ? <RuleQuestion rule={rule} form={form} /> : <RuleText rule={rule} />}
          </li>
        ))}
      </ul>
    </>
  );
}
