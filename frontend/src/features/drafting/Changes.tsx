import type { DraftEdit } from "../../api/types";
import { EDITS } from "./useDraftForm";
import type { DraftForm } from "./useDraftForm";

const DONE = { remove: "Removed", replace: "Changed", add: "Added" } as const;

function EditList({ edits, form }: { edits: DraftEdit[]; form: DraftForm }) {
  const current = new Set(form.draft.edits.map((edit) => edit.key));
  return (
    <ul className="cards">
      {edits.map((edit) => (
        <li key={edit.key}>
          <h3>{DONE[edit.action]}</h3>
          <blockquote className="quote">
            {edit.action === "remove" ? edit.was : [edit.heading, edit.text].filter(Boolean).join(": ")}
          </blockquote>
          {current.has(edit.key) ? (
            <button
              type="button"
              className="link-button"
              disabled={form.isSaving(EDITS)}
              onClick={() => void form.undoEdit(edit.key)}
            >
              Undo
            </button>
          ) : (
            <p className="settled">Undone</p>
          )}
        </li>
      ))}
    </ul>
  );
}

/** What the AI changed for the officer in the chat, to be read once. */
export function EditsToConfirm({ edits, form }: { edits: DraftEdit[]; form: DraftForm }) {
  const problem = form.problemOf(EDITS);
  const isOpen = form.draft.edits.some((edit) => !edit.confirmed);
  return (
    <>
      <EditList edits={edits} form={form} />
      {isOpen && !form.isSaving(EDITS) ? (
        <button type="button" className="button pill" onClick={() => void form.confirmPart(EDITS)}>
          These changes are right
        </button>
      ) : (
        <p className="settled">{isOpen ? "Saving…" : "Checked by you"}</p>
      )}
      {problem && (
        <p className="field-problem" role="alert">
          {problem.message}
        </p>
      )}
    </>
  );
}

/** Every paragraph that differs from the department's format. */
export function Changes({ form }: { form: DraftForm }) {
  const { edits } = form.draft;
  return (
    <>
      <p className="hint">
        To change, remove or add a paragraph, press it in the document. You can also ask for the change in the box
        under the document.
      </p>
      {edits.length > 0 && <EditList edits={edits} form={form} />}
    </>
  );
}
