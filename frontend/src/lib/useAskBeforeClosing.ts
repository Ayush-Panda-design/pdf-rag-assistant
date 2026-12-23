import { useEffect } from "react";

/** Lets the browser ask before it closes or reloads a page on which something would be lost. */
export function useAskBeforeClosing(unsaved: boolean) {
  useEffect(() => {
    if (!unsaved) return;
    const ask = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", ask);
    return () => window.removeEventListener("beforeunload", ask);
  }, [unsaved]);
}
