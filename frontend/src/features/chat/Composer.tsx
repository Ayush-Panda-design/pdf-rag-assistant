import { useId } from "react";
import type { FormEvent, KeyboardEvent, Ref, RefObject } from "react";

import { Icon } from "../../components/Icon";

interface Props {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  disabled: boolean;
  disabledReason?: string;
  /** A reply is on its way. The next message can be written, and sent after it. */
  busy?: boolean;
  /** Can be written in, but not sent yet for another reason. */
  hold?: boolean;
  rows?: number;
  placeholder: string;
  maxChars: number;
  inputRef?: Ref<HTMLTextAreaElement>;
  /** When set, a court order can be attached to the message. */
  attach?: AttachProps;
}

export interface AttachProps {
  input: RefObject<HTMLInputElement | null>;
  /** The order chosen for the next message, if any. */
  filename: string | null;
  /** Still being uploaded or read: the message can be sent after that. */
  reading: boolean;
  problem: string | null;
  onChoose: (file: File) => void;
  onRemove: () => void;
}

export function Composer({
  value,
  onChange,
  onSubmit,
  disabled,
  disabledReason,
  busy = false,
  hold = false,
  rows = 2,
  placeholder,
  maxChars,
  inputRef,
  attach,
}: Props) {
  const id = useId();
  const attached = Boolean(attach?.filename);
  const canSend =
    !(disabled || busy || hold || attach?.reading) &&
    (value.trim().length > 0 || attached) &&
    value.length <= maxChars;
  const tooMany = value.length - maxChars;

  function submit(event?: FormEvent) {
    event?.preventDefault();
    if (canSend) onSubmit();
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter sends, Shift+Enter adds a line. Ignore Enter while an input method is composing.
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  }

  return (
    <form className="composer" onSubmit={submit}>
      <label htmlFor={id} className="visually-hidden">
        Your message
      </label>
      {attach?.filename && (
        <p className="attached-order" role="status">
          <Icon name="file" />
          <span>
            {attach.filename}
            {attach.reading ? " (reading it…)" : ""}
          </span>
          <button
            type="button"
            className="icon-button"
            aria-label={`Remove ${attach.filename}`}
            onClick={attach.onRemove}
          >
            <Icon name="close" />
          </button>
        </p>
      )}
      {attach?.problem && (
        <p className="attach-problem" role="alert">
          {attach.problem}
        </p>
      )}
      <textarea
        id={id}
        ref={inputRef}
        rows={rows}
        value={value}
        aria-invalid={tooMany > 0 || undefined}
        aria-describedby={tooMany > 0 ? `${id}-long` : undefined}
        disabled={disabled}
        placeholder={disabled && disabledReason ? disabledReason : placeholder}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={onKeyDown}
      />
      {/* Nothing is cut off without a word: the officer decides what to leave out. */}
      {tooMany > 0 && (
        <p id={`${id}-long`} className="composer-problem" role="alert">
          This message is too long. Shorten it by {tooMany.toLocaleString("en-IN")}{" "}
          {tooMany === 1 ? "character" : "characters"}, or send the rest in a second message.
        </p>
      )}
      <div className="composer-foot">
        {attach && (
          <>
            <input
              ref={attach.input}
              type="file"
              className="visually-hidden"
              accept="application/pdf,.pdf"
              aria-label="Choose the court order (PDF)"
              tabIndex={-1}
              onChange={(event) => {
                const chosen = event.target.files?.[0];
                event.target.value = ""; // allow choosing the same file again
                if (chosen) attach.onChoose(chosen);
              }}
            />
            <button
              type="button"
              className="button pill attach"
              disabled={disabled || attach.reading}
              onClick={() => attach.input.current?.click()}
            >
              <Icon name="clip" />
              Attach court order
            </button>
          </>
        )}
        {value.length > maxChars * 0.8 ? (
          <span className="hint composer-count" aria-live="off">
            {value.length.toLocaleString("en-IN")} of {maxChars.toLocaleString("en-IN")}
          </span>
        ) : (
          // Keyboard advice means nothing on a touchscreen, so phones hide it.
          <span className="hint composer-keys">Enter to send, Shift+Enter for a new line</span>
        )}
        <button type="submit" className="send" aria-label="Send" disabled={!canSend}>
          <Icon name="send" />
        </button>
      </div>
    </form>
  );
}
