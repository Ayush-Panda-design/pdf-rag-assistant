import { useState } from "react";

import { useDrafts } from "../../api/drafts";
import type { DocumentView } from "../../api/types";
import { LoadingLines } from "../../components/Loading";
import { describeError } from "../../lib/errors";
import { DraftEditor } from "./DraftEditor";

interface Props {
  document: DocumentView;
  /** A draft to open at once, for example the one the chat has just prepared. */
  initialId?: string | null;
  onBack: () => void;
  /** Returns to the chat with a request for a new draft ready to send. */
  onStart: () => void;
}

/** The drafts made from one uploaded order. New ones are asked for in the chat. */
export function DraftWorkspace({ document, initialId = null, onBack, onStart }: Props) {
  const drafts = useDrafts(document.id);
  const [openId, setOpenId] = useState<string | null>(initialId);

  // A draft opened from the chat goes back to the chat; one from this list, to the list.
  if (openId) {
    return <DraftEditor id={openId} onBack={() => (openId === initialId ? onBack() : setOpenId(null))} />;
  }

  return (
    <section className="draft" aria-labelledby="drafts-title">
      <header className="draft-header">
        <button type="button" className="button pill" onClick={onBack}>
          Back to the chat
        </button>
        <h1 id="drafts-title">Drafts from {document.filename}</h1>
      </header>
      <div className="draft-start">
        <h2>Ask for a document in the chat</h2>
        <p className="hint">
          Say what you need in your own words, for example "make the show cause affidavit, our
          appeal is pending" or "write the speaking order". The app works out which of the
          department's formats fits, copies the case numbers, dates, parties and the court's
          direction from this order, and shows you each with its page to check.
        </p>
        <button
          type="button"
          className="button button-primary pill"
          disabled={document.status !== "ready"}
          onClick={onStart}
        >
          Ask for a new document
        </button>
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
