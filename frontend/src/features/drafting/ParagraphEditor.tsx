import { useId, useState } from "react";

import type { ParagraphChange } from "../../api/types";

/** The paragraph being written: an existing one, or a new one that follows it. */
export interface Writing {
  key: string;
  action: "replace" | "add";
  text: string;
  /** The wording it started from; empty for a new paragraph. */
  was: string;
}

interface Props {
  writing: Writing;
  setWriting: (writing: Writing | null) => void;
  onSave: (change: ParagraphChange) => void;
  saving: boolean;
  /** Something else on the draft is not saved yet, and would be lost. */
  blocked: boolean;
  error: string | null;
}

export function ParagraphEditor({ writing, setWriting, onSave, saving, blocked, error }: Props) {
  const id = useId();
  const [removing, setRemoving] = useState(false);
  const { key, action, text, was } = writing;
  const changed = text.trim() !== was.trim();
  const adding = action === "add";
  return (
    <form
      className="paragraph-editor"
      onSubmit={(e) => {
        e.preventDefault();
        onSave({ action, key, text });
      }}
    >
      <label htmlFor={id}>{adding ? "New paragraph" : "Edit this paragraph"}</label>
      <textarea
        id={id}
        key={action}
        rows={Math.min(14, Math.max(4, Math.ceil(text.length / 55)))}
        maxLength={3000}
        value={text}
        autoFocus
        onChange={(e) => setWriting({ ...writing, text: e.target.value })}
      />
      <div className="editor-actions">
        <button
          type="submit"
          className="button button-primary pill"
          disabled={!changed || !text.trim() || saving || blocked}
        >
          {saving ? "Saving…" : "Save paragraph"}
        </button>
        <button type="button" className="button pill" disabled={saving} onClick={() => setWriting(null)}>
          Cancel
        </button>
        {!adding && (
          <>
            <button
              type="button"
              className="button pill"
              disabled={saving || changed}
              onClick={() => setWriting({ key, action: "add", text: "", was: "" })}
            >
              Add a paragraph below
            </button>
            <button
              type="button"
              className="button pill"
              disabled={saving || blocked}
              onClick={() => (removing ? onSave({ action: "remove", key, text: "" }) : setRemoving(true))}
            >
              {removing ? "Yes, remove it" : "Remove this paragraph"}
            </button>
          </>
        )}
      </div>
      <p className="hint">
        {blocked
          ? "Save your other changes first."
          : "The paragraphs are numbered for you."}
      </p>
      {error && (
        <p role="alert" className="editor-error">
          {error}
        </p>
      )}
    </form>
  );
}
