import type { DraftField } from "../../api/types";
import { useRereadDraft } from "../../api/drafts";
import { describeError } from "../../lib/errors";
import { Directions } from "./Directions";
import { DraftFieldRow } from "./DraftFieldRow";
import type { DraftForm } from "./useDraftForm";

/** Every detail of the case, in the groups of the form. */
export function Details({ form, onAt }: { form: DraftForm; onAt: (field: DraftField) => void }) {
  const { draft } = form;
  const reread = useRereadDraft(draft.id);
  const groups = new Map<string, DraftField[]>();
  for (const field of draft.fields.filter(form.applies))
    groups.set(field.group, [...(groups.get(field.group) ?? []), field]);

  return (
    <>
      <p className="hint">Each value shows where it comes from. What you change saves by itself.</p>
      {[...groups].map(([group, fields]) => (
        <section key={group} className="group" aria-label={group}>
          <h3>{group}</h3>
          {fields.map((field) => (
            <DraftFieldRow key={field.name} field={field} form={form} onAt={onAt} />
          ))}
          {fields.some((field) => field.profile) && (
            <label className="tick">
              <input
                type="checkbox"
                checked={form.remember}
                onChange={(e) => form.setRemember(e.target.checked)}
              />
              <span>Remember these details for my next document</span>
            </label>
          )}
        </section>
      ))}
      <section className="group" aria-labelledby="directions-title">
        <h3 id="directions-title">What the court directed, word for word</h3>
        <Directions form={form} />
      </section>
      {draft.pages_total !== null && (
        <section className="group" aria-labelledby="reread-title">
          <h3 id="reread-title">The court order</h3>
          <p>
            {draft.pages_read} of {draft.pages_total} pages were read. You can have it read again; what you
            entered or checked stays.
          </p>
          <button type="button" className="button pill" disabled={reread.isPending} onClick={() => reread.mutate()}>
            {reread.isPending ? "Reading the order…" : "Read the order again"}
          </button>
          {reread.error && (
            <p role="alert" className="field-problem">
              {describeError(reread.error).message}
            </p>
          )}
        </section>
      )}
    </>
  );
}
