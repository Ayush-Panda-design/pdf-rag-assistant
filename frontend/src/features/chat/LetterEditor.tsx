import { useId, useState } from "react";

import { saveLetter } from "../../api/chat";
import type { ChatResponse } from "../../api/types";
import { describeError } from "../../lib/errors";

const MAX_CHARS = 20_000;

interface Props {
  response: ChatResponse;
  onSaved: (response: ChatResponse) => void;
  onClose: () => void;
}

/** The whole letter as plain text, to correct by hand. Nothing here asks the AI. */
export function LetterEditor({ response, onSaved, onClose }: Props) {
  const id = useId();
  const [text, setText] = useState(response.answer);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const original = response.letter_original;
  const changed = text.trim() !== response.answer.trim();

  async function save() {
    setError(null);
    setSaving(true);
    try {
      onSaved(await saveLetter(response.message_id, { revision: response.letter_revision, text }));
    } catch (failure) {
      setError(describeError(failure).message);
      setSaving(false);
    }
  }

  return (
    <form
      className="letter-editor"
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
    >
      <label htmlFor={id}>Edit the letter</label>
      <textarea
        id={id}
        rows={18}
        maxLength={MAX_CHARS}
        value={text}
        aria-describedby={`${id}-hint`}
        autoFocus
        onChange={(e) => setText(e.target.value)}
      />
      <p id={`${id}-hint`} className="hint">
        What you type is marked as your own words. The Word file will have your changes.
      </p>
      <div className="editor-actions">
        <button
          type="submit"
          className="button button-primary pill"
          disabled={!changed || !text.trim() || saving}
        >
          {saving ? "Saving…" : "Save changes"}
        </button>
        <button type="button" className="button pill" disabled={saving} onClick={onClose}>
          Cancel
        </button>
        {original && text.trim() !== original.trim() && (
          <button type="button" className="button pill" disabled={saving} onClick={() => setText(original)}>
            Bring back the first version
          </button>
        )}
      </div>
      {error && (
        <p role="alert" className="editor-error">
          {error}
        </p>
      )}
    </form>
  );
}
