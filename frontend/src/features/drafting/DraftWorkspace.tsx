import { useState } from "react";

import { useCreateDraft, useDrafts } from "../../api/drafts";
import type { DocumentView } from "../../api/types";
import { LoadingLines } from "../../components/Loading";
import { describeError } from "../../lib/errors";
import { DraftEditor } from "./DraftEditor";

/** The drafts made from one uploaded order, and starting a new one. */
export function DraftWorkspace({ document, onBack }: { document: DocumentView; onBack: () => void }) {
  const drafts = useDrafts(document.id);
  const create = useCreateDraft();
  const [openId, setOpenId] = useState<string | null>(null);

  if (openId) return <DraftEditor id={openId} onBack={() => setOpenId(null)} />;

  return (
    <section className="draft" aria-labelledby="drafts-title">
      <header className="draft-header">
        <button type="button" className="button pill" onClick={onBack}>
          Back to the chat
        </button>
        <h1 id="drafts-title">Drafts from {document.filename}</h1>
      </header>
      <div className="draft-start">
        <h2>Show-cause affidavit: contempt case, writ appeal pending</h2>
        <p className="hint">
          Attach the order passed in the writ petition (or the contempt petition). The AI copies the
          case numbers, dates, parties and the court's direction from it, each with its page; you
          check them, add the writ appeal and the deponent's details, and download the affidavit in
          the department's format.
        </p>
        <button
          type="button"
          className="button button-primary pill"
          disabled={document.status !== "ready" || create.isPending}
          onClick={() => create.mutate(document.id, { onSuccess: (draft) => setOpenId(draft.id) })}
        >
          {create.isPending ? "Reading the order…" : "Start a new affidavit"}
        </button>
        {create.error && (
          <p role="alert" className="draft-error">
            {describeError(create.error).message}
          </p>
        )}
      </div>
      {drafts.isError ? (
        <p className="page-note">{describeError(drafts.error).message}</p>
      ) : !drafts.data ? (
        <LoadingLines label="Loading drafts…" lines={2} />
      ) : drafts.data.length > 0 ? (
        <ul className="draft-list">
          {drafts.data.map((d) => (
            <li key={d.id}>
              <button type="button" className="button pill" onClick={() => setOpenId(d.id)}>
                Open
              </button>
              <span>
                {d.title}, saved {new Date(d.updated_at).toLocaleString()}
                {d.exported_at ? `; downloaded ${new Date(d.exported_at).toLocaleString()}` : ""}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
