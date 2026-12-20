import { useId } from "react";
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
}: Props) {
  const id = useId();
  const canSend = !disabled && value.trim().length > 0 && value.length <= maxChars;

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
