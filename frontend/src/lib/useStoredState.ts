import { useCallback, useState } from "react";

/** String state remembered in localStorage. Storage can be unavailable (private mode). */
export function useStoredState(key: string): [string | null, (value: string | null) => void] {
  const [value, setValue] = useState<string | null>(() => {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  });

  const set = useCallback(
    (next: string | null) => {
      setValue(next);
      try {
        if (next === null) localStorage.removeItem(key);
        else localStorage.setItem(key, next);
      } catch {
        // Not persisted; the in-memory value still works for this visit.
      }
    },
    [key],
  );

  return [value, set];
}
