import { useLayoutEffect, useRef, useState } from "react";

import { ApiError } from "../../api/client";
import type { DraftMessageReply, DraftMessageRequest, DraftView } from "../../api/types";
import { Icon } from "../../components/Icon";
import { config } from "../../config";
import { describeError } from "../../lib/errors";
import { useKept } from "../../lib/useKept";
import { AnswerText } from "../chat/AnswerText";
import { CitationList } from "../chat/CitationList";
import { Composer } from "../chat/Composer";
import { EDITS, ruleKey } from "./useDraftForm";

export type Earlier = NonNullable<DraftMessageRequest["earlier"]>;

export interface Replied extends Omit<DraftMessageReply, "draft"> {
  /** The detail a change has put in and the officer still has to confirm, if any. */
  field: string | null;
}

interface Exchange {
  asked: string;
  reply: Replied;
}

interface Props {
  draft: DraftView;
  /** Sends the message, with what was said just before it, and gives back the app's reply. */
  onAsk: (message: string, earlier: Earlier) => Promise<Replied>;
  busy: boolean;
  /** A paragraph is being written, and would be lost. */
  blocked: boolean;
  /** Leads to one of the points to settle. */
  onShow: (point: string) => void;
}

// What the server takes of the messages before this one: enough to understand "and for a lecturer?".
const EARLIER = 3;
const ANSWER_CHARS = 2000;

function errorText(error: unknown): string {
  if (error instanceof ApiError && error.code === "DRAFT_CHANGED")
    return "This draft was changed somewhere else, so the latest version is shown now. Check it, then send your message again.";
  return describeError(error).message;
}

/** Questions and changes in ordinary words, right under the document they are about. */
export function DraftRequest({ draft, onAsk, busy, blocked, onShow }: Props) {
  const [text, setText] = useKept(`${draft.id} request`, "");
  const [talk, setTalk] = useKept<Exchange[]>(`${draft.id} talk`, []);
  const [asked, setAsked] = useState("");
  const [error, setError] = useState<string | null>(null);
  const list = useRef<HTMLDivElement>(null);
  const reply = talk.at(-1)?.reply;

  // A long answer is read from its beginning.
  useLayoutEffect(() => {
    const last = list.current?.lastElementChild;
    if (list.current && last instanceof HTMLElement) list.current.scrollTop = last.offsetTop;
  }, [talk.length, busy]);

  async function submit() {
    const message = text.trim();
    setText("");
    setError(null);
    setAsked(message);
    const earlier = talk
      .slice(-EARLIER)
      .map((said) => ({ asked: said.asked, answer: said.reply.answer.slice(0, ANSWER_CHARS) }));
    try {
      const answered = await onAsk(message, earlier);
      setTalk((now) => [...now, { asked: message, reply: answered }]);
    } catch (problem) {
      // Nothing has to be typed twice.
      setText((now) => now || message);
      setError(errorText(problem));
    }
  }

  // What the last reply asks the officer to look at, until it is done.
  const toConfirm = draft.edits.some((edit) => !edit.confirmed)
    ? EDITS
    : draft.fields.find((field) => field.name === reply?.field && field.status === "check")?.name;
  const toDecide = draft.rules.find((rule) => rule.origin === "doubt");

  return (
    <section className="request" aria-label="Ask a question or for a change">
      <div role="log" aria-label="Replies" aria-live="polite">
        {(busy || talk.length > 0) && (
          <div className="request-reply">
            <div ref={list} className="request-list">
              {talk.map((said, index) => (
                <div key={index} className="request-said">
                  <p className="request-asked" title={said.asked}>
                    {said.asked}
                  </p>
                  <AnswerText response={said.reply} />
                  <CitationList citations={said.reply.citations} numbered={said.reply.claims.length > 0} />
                  {said.reply.interpreted_as && (
                    <p className="hint">Understood as: {said.reply.interpreted_as}</p>
                  )}
                </div>
              ))}
              {busy && (
                <div className="request-said">
                  <p className="request-asked">{asked}</p>
                  <p className="hint working">Working on it…</p>
                </div>
              )}
            </div>
            {!busy && (toConfirm || toDecide) && (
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
            {!busy && (
              <button
                type="button"
                className="icon-button request-close"
                aria-label="Close the replies"
                onClick={() => setTalk([])}
              >
                <Icon name="close" />
              </button>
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
        placeholder="Ask about a rule, or ask for a change"
        maxChars={config.maxMessageChars}
      />
    </section>
  );
}
