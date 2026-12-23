import { useState } from "react";

import { Icon } from "./Icon";

interface Props {
  /** What would be deleted, for the button's name: "Delete policy.pdf". */
  name: string;
  question: string;
  busy: boolean;
  failed: boolean;
  /** Clears an earlier failure before the question is asked again. */
  onAsk: () => void;
  onDelete: () => void;
}

/** A delete button that asks first, in its place. */
export function DeleteWithCheck({ name, question, busy, failed, onAsk, onDelete }: Props) {
  const [asking, setAsking] = useState(false);

  if (!asking) {
    return (
      <button
        type="button"
        className="icon-button delete"
        aria-label={`Delete ${name}`}
        title="Delete"
        onClick={() => {
          onAsk();
          setAsking(true);
        }}
      >
        <Icon name="bin" />
      </button>
    );
  }
  return (
    <div className="delete-check" role="group" aria-label={`Delete ${name}`}>
      <p>{question}</p>
      {failed && <p role="alert">Couldn't delete it. Please try again.</p>}
      <div className="delete-check-actions">
        <button type="button" className="danger" disabled={busy} autoFocus onClick={onDelete}>
          {busy ? "Deleting…" : "Yes, delete"}
        </button>
        <button type="button" disabled={busy} onClick={() => setAsking(false)}>
          Cancel
        </button>
      </div>
    </div>
  );
}
