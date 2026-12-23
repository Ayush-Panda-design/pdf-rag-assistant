import { useId, useState } from "react";

import type { DraftField } from "../../api/types";
import { Icon } from "../../components/Icon";
import type { DraftForm } from "./useDraftForm";

const CHOICES: Record<string, string> = { yes: "Yes", no: "No" };

/** Where the value comes from, or what is asked of the officer. With a quotation, the page follows
 * as the button that shows it. */
function sourceOf({ status, page, quote, required }: DraftField): string {
  switch (status) {
    case "found":
      return quote ? "From the order," : `From the order, page ${page ?? "?"}`;
    case "check":
      if (quote) return "Compare with";
      return page ? `Compare with page ${page}` : "Check that it is right";
    case "entered":
      return "Entered or checked by you";
    case "profile":
      return "Your saved details";
    case "default":
      return "Usual wording";
    default:
      return required ? "Needed" : "Optional";
  }
}

interface Props {
  field: DraftField;
  form: DraftForm;
  /** The officer is at this field: its place in the document can be shown. */
  onAt: (field: DraftField) => void;
}

/** One detail of the draft: its value, where it comes from, and a click to say it is right. */
export function DraftFieldRow({ field, form, onAt }: Props) {
  const id = `field-${field.name}`;
  const quoteId = useId();
  const [quoted, setQuoted] = useState(false);
  const { status, required, page, quote } = field;
  const value = form.valueOf(field);
  const problem = form.problemOf(field.name);
  const saving = form.isSaving(field.name);
  const toCheck = status === "check";
  const open = toCheck || (required && !status);
  const common = {
    id,
    value,
    "aria-describedby": `${id}-source`,
    "aria-invalid": problem ? true : undefined,
    onFocus: () => onAt(field),
  };

  return (
    <div className={`field${open ? " field-open" : ""}`}>
      <label htmlFor={id}>
        {field.label}
        {!required && <span className="hint"> (optional)</span>}
      </label>
      {field.kind === "choice" ? (
        <select {...common} onChange={(e) => void form.save(field, e.target.value)}>
          <option value="">Choose…</option>
          {field.options.map((option) => (
            <option key={option} value={option}>
              {CHOICES[option] ?? option}
            </option>
          ))}
        </select>
      ) : field.kind === "longtext" ? (
        <textarea
          {...common}
          rows={3}
          onChange={(e) => form.type(field, e.target.value)}
          onBlur={() => form.leave(field)}
        />
      ) : (
        <input
          {...common}
          type="text"
          inputMode={field.kind === "number" || field.kind === "year" ? "numeric" : "text"}
          placeholder={field.kind === "date" ? "DD.MM.YYYY" : undefined}
          onChange={(e) => form.type(field, e.target.value)}
          onBlur={() => form.leave(field)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.nativeEvent.isComposing) void form.save(field);
          }}
        />
      )}
      {problem && (
        <p className="field-problem" role="alert">
          {problem.message}
        </p>
      )}
      <div className="field-foot">
        <span id={`${id}-source`} className={`field-source source-${saving ? "saving" : (status ?? "none")}`}>
          {!saving && status && !toCheck && <Icon name="check" />}
          {saving ? "Saving…" : sourceOf(field)}
        </span>
        {quote && (
          <button
            type="button"
            className="link-button field-quote"
            aria-expanded={quoted}
            aria-controls={quoteId}
            title="Show the words of the order"
            onClick={() => setQuoted(!quoted)}
          >
            {page ? `page ${page}` : "the order"}
            <Icon name="down" />
          </button>
        )}
        {toCheck && !saving && (
          <button type="button" className="button pill field-right" onClick={() => form.confirm(field)}>
            <Icon name="check" />
            This is right
          </button>
        )}
      </div>
      {quoted && (
        <q id={quoteId} className="quote">
          {quote}
        </q>
      )}
      {field.help && <p className="hint">{field.help}</p>}
    </div>
  );
}
