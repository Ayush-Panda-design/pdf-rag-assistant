import { useCallback, useState } from "react";

import { useAuth } from "../auth/AuthContext";

function wasSeen(key: string): boolean {
  try {
    return localStorage.getItem(key) !== null;
  } catch {
    return false;
  }
}

/** The welcome cards open once per account in this browser, and again whenever asked for. */
export function useOnboarding() {
  const { user } = useAuth();
  const key = user ? `pdfrag.welcomed.${user.id}` : null;
  const [state, setState] = useState<{ key: string | null; open: boolean }>({
    key: null,
    open: false,
  });
  if (state.key !== key) setState({ key, open: key !== null && !wasSeen(key) });

  const show = useCallback(() => setState({ key, open: true }), [key]);
  const close = useCallback(() => {
    setState({ key, open: false });
    try {
      if (key) localStorage.setItem(key, "1");
    } catch {
      // Storage is unavailable: the cards simply appear again next time.
    }
  }, [key]);

  return { open: state.open && state.key === key, show, close };
}
