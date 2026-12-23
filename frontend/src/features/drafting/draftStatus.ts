import type { DraftSummary } from "../../api/types";

/** Where a draft stands, in a few words. */
export function draftStatus({ to_do, exported_at }: DraftSummary): string {
  if (to_do > 0) return `${to_do} to do`;
  return exported_at ? "Downloaded" : "Ready to download";
}
