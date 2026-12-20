import { useEffect, useState } from "react";

/** Closes a dialog on Escape and gives focus back to whatever had it before the dialog opened. */
export function useDialog(onClose: () => void) {
  // Read while rendering: by the time effects run, autofocus has already moved the focus.
  const [opener] = useState(() => document.activeElement);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(
    () => () => {
      if (opener instanceof HTMLElement) opener.focus();
    },
    [opener],
  );
}
