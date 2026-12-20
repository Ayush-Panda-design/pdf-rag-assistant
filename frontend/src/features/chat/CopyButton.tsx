import { useEffect, useRef, useState } from "react";

import { Icon } from "../../components/Icon";

export function CopyButton({ text, label }: { text: string; label: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setState("copied");
    } catch {
      setState("failed");
    }
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setState("idle"), 2000);
  }

  return (
    <div className="copy-row">
      <button type="button" className="copy" onClick={() => void copy()}>
        <Icon name="copy" />
        {label}
      </button>
      <span role="status" className="hint">
        {state === "copied" && "Copied to clipboard"}
        {state === "failed" && "Couldn't copy. Select the text and copy it instead."}
      </span>
    </div>
  );
}
