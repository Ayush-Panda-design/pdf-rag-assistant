import { useId, useRef } from "react";
import type { FormEvent, KeyboardEvent, Ref } from "react";

import { Icon } from "../../components/Icon";

interface Props {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  disabled: boolean;
  disabledReason?: string;
  /** A reply is on its way: the box shows it. */
  busy?: boolean;
  placeholder: string;
  maxChars: number;
  inputRef?: Ref<HTMLTextAreaElement>;
  /** When set, a court order can be attached to the message. */
  attach?: AttachProps;
}

export interface AttachProps {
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
  placeholder,
  maxChars,
  inputRef,
  attach,
}: Props) {
  const id = useId();
  const file = useRef<HTMLInputElement>(null);
  const attached = Boolean(attach?.filename);
  const canSend =
    !disabled && !attach?.reading && (value.trim().length > 0 || attached) && value.length <= maxChars;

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
    <form className={`composer${busy ? " composer-busy" : ""}`} onSubmit={submit}>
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
        rows={2}
        value={value}
        maxLength={maxChars}
        disabled={disabled}
        placeholder={disabled && disabledReason ? disabledReason : placeholder}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={onKeyDown}
      />
      <div className="composer-foot">
        {attach && (
          <>
            <input
              ref={file}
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
              onClick={() => file.current?.click()}
            >
              <Icon name="clip" />
              Attach court order
            </button>
          </>
        )}
        {value.length > maxChars * 0.8 ? (
          <span className="hint" aria-live="off">
            {value.length}/{maxChars}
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
