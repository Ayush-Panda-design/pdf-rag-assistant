import { useEffect, useRef, useState } from "react";

import { ApiError } from "../../api/client";
import type { DraftView } from "../../api/types";
import { Avatar } from "../../components/Icon";
import { config } from "../../config";
import { describeError } from "../../lib/errors";
import { Composer } from "../chat/Composer";

export interface Changed {
  answer: string;
  /** The detail this change has put in and the officer still has to confirm, if any. */
  field: string | null;
}

interface Said extends Changed {
  asked: string;
}

interface Props {
  draft: DraftView;
  /** Sends the message and gives back the app's reply. */
  onAsk: (message: string) => Promise<Changed>;
  busy: boolean;
  /** Something typed on the page is not saved yet, and would be lost. */
  blocked: boolean;
}

function errorText(error: unknown): string {
  if (error instanceof ApiError && error.code === "DRAFT_CHANGED")
    return "This draft was changed somewhere else, so the latest version is shown now. Check it, then send your message again.";
  return describeError(error).message;
}

/** Asking for changes in ordinary words, beside the page they are made on. */
export function DraftChat({ draft, onAsk, busy, blocked }: Props) {
  const [text, setText] = useState("");
  const [asking, setAsking] = useState("");
  const [said, setSaid] = useState<Said[]>([]);
  const [error, setError] = useState<string | null>(null);
  const log = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const last = log.current?.lastElementChild;
    if (!log.current || !last) return;
    // A long reply is read from its start; its request is just above.
    const start = last.querySelector(".turn-assistant") ?? last;
    log.current.scrollTop += start.getBoundingClientRect().top - log.current.getBoundingClientRect().top;
  }, [said, busy]);

  async function submit() {
    const message = text.trim();
    setText("");
    setError(null);
    setAsking(message);
    try {
      const changed = await onAsk(message);
      setSaid((before) => [...before, { asked: message, ...changed }]);
    } catch (problem) {
      setText(message); // nothing has to be typed twice
      setError(errorText(problem));
    }
  }

  // What the last answer asks the officer to confirm, until it is done.
  const last = said.at(-1)?.field;
  const toConfirm = draft.edits.some((edit) => !edit.confirmed)
    ? "draft-edits-title"
    : draft.fields.some((field) => field.name === last && field.status === "check")
      ? `field-${last}`
      : null;
  const toDecide = draft.rules.some((rule) => rule.origin === "doubt");
  const show = (id: string) => document.getElementById(id)?.scrollIntoView({ block: "center" });

  return (
    <section className="draft-chat" aria-labelledby="draft-chat-title">
      <h2 id="draft-chat-title">Ask for a change</h2>
      {said.length === 0 && !busy && (
        <p className="hint">
          For example &ldquo;make paragraph 5 shorter&rdquo;, &ldquo;remove paragraph 3&rdquo; or
          &ldquo;the file number is 123&rdquo;.
        </p>
      )}
      <div ref={log} className="draft-chat-log" role="log" aria-label="Changes asked for" aria-live="polite">
        {said.map((turn, i) => (
          <div key={i} className="draft-chat-turn turn-new">
            <div className="bubble bubble-user">
              <p className="prose">{turn.asked}</p>
            </div>
            <div className="turn turn-assistant">
              <Avatar />
              <p className="prose">{turn.answer}</p>
            </div>
          </div>
        ))}
        {busy && asking && (
          <div className="draft-chat-turn turn-new">
            <div className="bubble bubble-user">
              <p className="prose">{asking}</p>
            </div>
            <p className="hint draft-chat-wait">Changing the draft…</p>
          </div>
        )}
      </div>
      {said.length > 0 && !busy && (toConfirm || toDecide) && (
        <div className="draft-row">
          {toConfirm && (
            <button type="button" className="button pill" onClick={() => show(toConfirm)}>
              Check and confirm the changes
            </button>
          )}
          {toDecide && (
            <button type="button" className="button pill" onClick={() => show("draft-rules-title")}>
              Decide about the rule
            </button>
          )}
        </div>
      )}
      {error && (
        <p role="alert" className="draft-error">
          {error}
        </p>
      )}
      <Composer
        value={text}
        onChange={setText}
        onSubmit={() => void submit()}
        disabled={blocked || busy}
        disabledReason={busy ? "Changing the draft…" : "Save your other changes first"}
        busy={busy}
        placeholder="Say what to change in this draft…"
        maxChars={config.maxMessageChars}
      />
    </section>
  );
}
