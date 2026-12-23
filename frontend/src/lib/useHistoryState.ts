import { useEffect, useState } from "react";

/**
 * State that is kept in the browser's history. Its Back and Forward buttons, and the back gesture
 * of a phone, then move inside the app, and a page that is loaded again opens where it was.
 * What another person (`owner`) left behind in the same tab is not opened.
 */
export function useHistoryState<T>(owner: string, start: T) {
  function read(): T {
    const entry = window.history.state as { owner: string; value: T } | null;
    return entry?.owner === owner ? entry.value : start;
  }
  const [value, setValue] = useState(read);

  useEffect(() => {
    window.history.replaceState({ owner, value }, "");
    const onReturn = () => setValue(read());
    window.addEventListener("popstate", onReturn);
    return () => window.removeEventListener("popstate", onReturn);
  }, [owner]);

  /** Shows something else. With `replace` there is no way back to what was shown before. */
  function set(next: T, { replace = false } = {}) {
    const entry = { owner, value: next };
    const isSame = JSON.stringify(next) === JSON.stringify(value);
    if (replace || isSame) window.history.replaceState(entry, "");
    else window.history.pushState(entry, "");
    setValue(next);
  }

  return [value, set] as const;
}
