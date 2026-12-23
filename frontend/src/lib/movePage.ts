import { addTransitionType, startTransition } from "react";

/** Where a change of page leads: to one beside this one, into something, or back out of it. */
export type Direction = "switch" | "open" | "back";

/**
 * Changes the page in one short movement (see Screen). It is prepared in the background, so the
 * old page stays usable until the new one is ready and the browser never stands still.
 */
export function movePage(change: () => void, direction: Direction = "switch"): void {
  startTransition(() => {
    addTransitionType(direction);
    change();
  });
}
