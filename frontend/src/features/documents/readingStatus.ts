import type { DocumentView } from "../../api/types";

/** The short label for a document still being read: "Reading…", "Reading… 40%" or "Paused at 40%". */
export function readingStatus({ progress }: DocumentView): string {
  if (!progress) return "Reading…";
  return progress.paused ? `Paused at ${progress.percent}%` : `Reading… ${progress.percent}%`;
}
