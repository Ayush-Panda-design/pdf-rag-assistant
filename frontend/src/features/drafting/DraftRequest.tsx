import { useState } from "react";

import { ApiError } from "../../api/client";
import type { DraftView } from "../../api/types";
import { Icon } from "../../components/Icon";
import { config } from "../../config";
import { describeError } from "../../lib/errors";
import { useKept } from "../../lib/useKept";
import { Composer } from "../chat/Composer";
import { EDITS, ruleKey } from "./useDraftForm";

export interface Changed {
  answer: string;
  /** The detail this change has put in and the officer still has to confirm, if any. */
  field: string | null;
}

interface Props {
  draft: DraftView;
  /** Sends the message and gives back the app's reply. */
  onAsk: (message: string) => Promise<Changed>;
  busy: boolean;
  /** A paragraph is being written, and would be lost. */
  blocked: boolean;
  /** Leads to one of the points to settle. */
  onShow: (point: string) => void;
}

function errorText(error: unknown): string {
  if (error instanceof ApiError && error.code === "DRAFT_CHANGED")
    return "This draft was changed somewhere else, so the latest version is shown now. Check it, then send your message again.";
  return describeError(error).message;
}

/** Asking for changes in ordinary words, right under the document they are made in. */
export function DraftRequest({ draft, onAsk, busy, blocked, onShow }: Props) {
  const [text, setText] = useKept(`${draft.id} request`, "");
  const [asked, setAsked] = useState("");
  const [reply, setReply] = useState<Changed | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    const message = text.trim();
    setText("");
    setError(null);
    setReply(null);
    setAsked(message);
    try {
      setReply(await onAsk(message));
    } catch (problem) {
      // Nothing has to be typed twice.
      setText((now) => now || message);
      setError(errorText(problem));
    }
  }

  // What the reply asks the officer to look at, until it is done.
  const toConfirm = draft.edits.some((edit) => !edit.confirmed)
    ? EDITS
    : draft.fields.find((field) => field.name === reply?.field && field.status === "check")?.name;
  const toDecide = draft.rules.find((rule) => rule.origin === "doubt");

  return (
    <section className="request" aria-label="Ask for a change">
      <div role="log" aria-label="The last change" aria-live="polite">
        {(busy || reply) && (
          <div className="request-reply">
            <p className="request-asked">{asked}</p>
            {busy || !reply ? (
              <p className="hint working">Changing the document…</p>
            ) : (
              <>
                <p className="prose">{reply.answer}</p>
                {(toConfirm || toDecide) && (
                  <div className="buttons">
                    {toConfirm && (
                      <button type="button" className="button pill" onClick={() => onShow(toConfirm)}>
                        Check and confirm the changes
                      </button>
                    )}
                    {toDecide && (
                      <button type="button" className="button pill" onClick={() => onShow(ruleKey(toDecide.key))}>
                        Decide about the rule
                      </button>
                    )}
                  </div>
                )}
                <button
                  type="button"
                  className="icon-button request-close"
                  aria-label="Close this reply"
                  onClick={() => setReply(null)}
                >
                  <Icon name="close" />
                </button>
              </>
            )}
          </div>
        )}
      </div>
      {error && (
        <p role="alert" className="message message-error">
          {error}
        </p>
      )}
      <Composer
        value={text}
        onChange={setText}
        onSubmit={() => void submit()}
        rows={1}
        disabled={blocked}
        disabledReason="Save or cancel the paragraph first"
        busy={busy}
        placeholder="Ask for a change, for example “make paragraph 5 shorter”"
        maxChars={config.maxMessageChars}
      />
    </section>
  );
}
