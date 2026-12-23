import { ViewTransition } from "react";
import type { ReactNode } from "react";

const ENTER = { open: "screen-in-open", back: "screen-in-back", default: "screen-in" };
const EXIT = { open: "screen-out-open", back: "screen-out-back", default: "screen-out" };

/**
 * One page of the app. When `movePage` changes which one is shown, the old page fades out and the
 * new one fades in; opening something, and going back, also move a little to that side. The
 * browser does it on pictures of the two pages, so a long page moves as easily as a short one.
 */
export function Screen({ children }: { children: ReactNode }) {
  return (
    <ViewTransition default="none" enter={ENTER} exit={EXIT}>
      {children}
    </ViewTransition>
  );
}
