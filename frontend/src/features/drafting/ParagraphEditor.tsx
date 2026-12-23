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
  error: string | null;
}

export function ParagraphEditor({ writing, setWriting, onSave, saving, error }: Props) {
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
      onKeyDown={(e) => {
        if (e.key === "Escape" && !changed && !saving) setWriting(null);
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
      <div className="buttons">
        <button type="submit" className="button button-primary pill" disabled={!changed || !text.trim() || saving}>
          {saving ? "Saving…" : "Save paragraph"}
        </button>
        <button type="button" className="button pill" disabled={saving} onClick={() => setWriting(null)}>
          Cancel
        </button>
        {!adding && !changed && (
          <>
            <button
              type="button"
              className="button pill"
              disabled={saving}
              onClick={() => setWriting({ key, action: "add", text: "", was: "" })}
            >
              Add a paragraph below
            </button>
            <button
              type="button"
              className="button pill"
              disabled={saving}
              onClick={() => (removing ? onSave({ action: "remove", key, text: "" }) : setRemoving(true))}
            >
              {removing ? "Yes, remove it" : "Remove this paragraph"}
            </button>
          </>
        )}
      </div>
      <p className="hint">The paragraphs are numbered for you.</p>
      {error && (
        <p role="alert" className="field-problem">
          {error}
        </p>
      )}
    </form>
  );
}
