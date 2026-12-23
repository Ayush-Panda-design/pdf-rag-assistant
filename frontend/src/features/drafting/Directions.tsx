import type { DraftDirection } from "../../api/types";
import { DIRECTIONS } from "./useDraftForm";
import type { DraftForm } from "./useDraftForm";

function foundWhere({ status, page }: DraftDirection): string {
  if (status === "found") return `Word for word on page ${page} of the order`;
  if (status === "check") return `Not found word for word${page ? `; said to be on page ${page}` : ""}`;
  return "Entered or checked by you";
}

/** What the court directed, quoted in the document word for word. */
export function Directions({ form }: { form: DraftForm }) {
  const { directions } = form.draft;
  const { quotation: texts, setQuotation: setTexts } = form;
  const saving = form.isSaving(DIRECTIONS);
  const problem = form.problemOf(DIRECTIONS);
  const edit = () => setTexts(directions.length > 0 ? directions.map((d) => d.text) : [""]);

  return (
    <div className="directions">
      {texts === null ? (
        <>
          {directions.length === 0 && <p>No paragraph of the order was found. Please add it.</p>}
          {directions.map((direction, i) => (
            <figure key={i}>
              <blockquote className="quote">{direction.text}</blockquote>
              <figcaption className="hint">{foundWhere(direction)}</figcaption>
            </figure>
          ))}
          <div className="buttons">
            {directions.some((d) => d.status === "check") && (
              <button
                type="button"
                className="button pill"
                disabled={saving}
                onClick={() => void form.confirmPart(DIRECTIONS)}
              >
                These words are right
              </button>
            )}
            <button type="button" className="button pill" disabled={saving} onClick={edit}>
              {directions.length === 0 ? "Add the paragraph" : "Edit the quoted paragraphs"}
            </button>
          </div>
        </>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void form.saveDirections(texts).then((saved) => saved && setTexts(null));
          }}
        >
          {texts.map((text, i) => (
            <textarea
              key={i}
              aria-label={`Quoted paragraph ${i + 1}`}
              rows={4}
              value={text}
              autoFocus={i === 0}
              onChange={(e) => setTexts(texts.map((t, j) => (j === i ? e.target.value : t)))}
            />
          ))}
          <p className="hint">Copy each paragraph exactly as the order writes it, with its number.</p>
          <div className="buttons">
            <button type="submit" className="button button-primary pill" disabled={saving}>
              {saving ? "Saving…" : "Save the quotation"}
            </button>
            <button type="button" className="button pill" disabled={saving} onClick={() => setTexts([...texts, ""])}>
              Add a paragraph
            </button>
            <button type="button" className="button pill" disabled={saving} onClick={() => setTexts(null)}>
              Cancel
            </button>
          </div>
        </form>
      )}
      {problem && (
        <p className="field-problem" role="alert">
          {problem.message}
        </p>
      )}
    </div>
  );
}
