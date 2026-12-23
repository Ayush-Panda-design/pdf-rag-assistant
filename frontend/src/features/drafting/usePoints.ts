import { useState } from "react";

import type { DraftEdit, DraftRule, DraftView } from "../../api/types";
import { DIRECTIONS, EDITS, ruleKey } from "./useDraftForm";
import type { DraftForm } from "./useDraftForm";

/** One thing only the officer can settle before the document may be downloaded. */
export type Point = { key: string } & (
  | { kind: "rule"; rule: DraftRule }
  | { kind: "field"; name: string }
  | { kind: "directions" }
  | { kind: "edits"; edits: DraftEdit[] }
  /** Details that contradict each other. */
  | { kind: "mismatch"; message: string; names: string[] }
);

const ORDER = { rule: 0, field: 1, directions: 2, edits: 3, mismatch: 4 } as const;

/** What still stops the download, one point for each issue the server counts. */
export function openPoints(draft: DraftView): Point[] {
  const points: Point[] = draft.rules
    .filter((rule) => rule.origin === "doubt")
    .map((rule) => ({ key: ruleKey(rule.key), kind: "rule", rule }));
  for (const { code, severity, message, fields } of draft.issues) {
    const [name = ""] = fields;
    if (severity !== "blocking" || code === "rule_in_doubt") continue;
    if (name === DIRECTIONS) points.push({ key: DIRECTIONS, kind: "directions" });
    else if (name === EDITS)
      points.push({ key: EDITS, kind: "edits", edits: draft.edits.filter((edit) => !edit.confirmed) });
    else if (code === "missing" || code === "unconfirmed") points.push({ key: name, kind: "field", name });
    else points.push({ key: code, kind: "mismatch", message, names: fields });
  }
  return points;
}

/**
 * The points of this visit, in the order of the form. One that is settled stays in its place with
 * a tick: the list does not move under the officer's hands, and shows how far they have come.
 */
export function usePoints({ draft, applies, isSaving, problemOf }: DraftForm): (Point & { done: boolean })[] {
  const open = openPoints(draft);
  const isOpen = (point: Point) => open.some((other) => other.key === point.key);
  const [seen, setSeen] = useState({ revision: draft.revision, points: open });
  if (seen.revision !== draft.revision) {
    const settled = seen.points.filter((point) => !isOpen(point));
    setSeen({ revision: draft.revision, points: [...settled, ...open] });
  }

  const fields = new Map(draft.fields.map((field, place) => [field.name, { field, place }]));
  const placeOf = (point: Point) => (point.kind === "field" ? (fields.get(point.name)?.place ?? 0) : 0);
  return seen.points
    .filter((point) => {
      const field = point.kind === "field" ? fields.get(point.name)?.field : undefined;
      return point.kind !== "field" || (field !== undefined && applies(field));
    })
    .sort((a, b) => ORDER[a.kind] - ORDER[b.kind] || placeOf(a) - placeOf(b))
    .map((point) => {
      // A click counts at once; if it could not be saved, the point is open again.
      const answered = point.kind !== "field" && point.kind !== "mismatch" && isSaving(point.key);
      return { ...point, done: !problemOf(point.key) && (answered || !isOpen(point)) };
    });
}
