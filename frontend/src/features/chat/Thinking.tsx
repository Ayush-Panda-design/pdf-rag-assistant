import { useEffect, useState } from "react";

import { Avatar } from "../../components/Icon";

/**
 * The server sends one reply at the end and no progress, so these follow the usual timing:
 * finding the passages is quick, writing takes most of the wait.
 */
const STAGES = [
  { after: 0, text: (source: string) => `Searching ${source}…` },
  { after: 2200, text: (source: string) => `Writing a reply from ${source}…` },
  { after: 14000, text: () => "Still writing. Longer replies take a little more time…" },
] as const;

/** Shown while waiting: a page that is scanned first, then written on. */
export function Thinking({ source }: { source: string }) {
  const [stage, setStage] = useState(0);

  useEffect(() => {
    const timers = STAGES.slice(1).map(({ after }, index) =>
      window.setTimeout(() => setStage(index + 1), after),
    );
    return () => timers.forEach((timer) => window.clearTimeout(timer));
  }, []);

  return (
    <div className="turn turn-assistant thinking" role="status">
      <Avatar />
      <div className={`think-page ${stage === 0 ? "is-searching" : "is-writing"}`} aria-hidden="true">
        <i />
        <i />
        <i />
        <i />
        <i />
      </div>
      <p key={stage} className="think-text">
        {STAGES[stage]?.text(source)}
      </p>
    </div>
  );
}
