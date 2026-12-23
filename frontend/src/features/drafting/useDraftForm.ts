import { useEffect, useEffectEvent, useState } from "react";

import { useUpdateDraft } from "../../api/drafts";
import type { DraftChange } from "../../api/drafts";
import type { DraftField, DraftView } from "../../api/types";
import { describeError } from "../../lib/errors";
import type { ErrorInfo } from "../../lib/errors";
import { useKept } from "../../lib/useKept";

/** The part of the draft a change belongs to: a field's name, or one of these. */
export const EDITS = "edits";
export const DIRECTIONS = "directions";
export const ruleKey = (key: string) => `rule ${key}`;

function without<T>(record: Record<string, T>, key: string): Record<string, T> {
  const { [key]: _, ...rest } = record;
  return rest;
}

/**
 * The officer's entries in a draft. Each one saves by itself when it is finished; there is no
 * button to forget. What was typed is kept until the server has it, also while the officer looks at
 * another page of the app.
 */
export function useDraftForm(draft: DraftView) {
  const update = useUpdateDraft(draft.id);
  const [typed, setTyped] = useKept<Record<string, string>>(`${draft.id} details`, {});
  // The quoted paragraphs of the order while they are being changed.
  const [quotation, setQuotation] = useKept<string[] | null>(`${draft.id} quotation`, null);
  const [problems, setProblems] = useState<Record<string, ErrorInfo>>({});
  // The parts being saved; one part twice when it was changed again meanwhile.
  const [saving, setSaving] = useState<string[]>([]);
  const [remember, setRemember] = useState(true);

  const valueOf = (field: DraftField) => typed[field.name] ?? field.value ?? "";
  const isChanged = (field: DraftField) => valueOf(field).trim() !== (field.value ?? "");
  const quoted = draft.directions.map((direction) => direction.text);

  async function send(part: string, change: DraftChange): Promise<boolean> {
    setSaving((parts) => [...parts, part]);
    setProblems((all) => without(all, part));
    try {
      await update.mutateAsync(change);
      return true;
    } catch (error) {
      setProblems((all) => ({ ...all, [part]: describeError(error) }));
      return false;
    } finally {
      setSaving((parts) => parts.filter((_, i) => i !== parts.indexOf(part)));
    }
  }

  async function save(field: DraftField, value = valueOf(field)) {
    const { name } = field;
    if (value.trim() === (field.value ?? "")) {
      setTyped((all) => without(all, name));
      setProblems((all) => without(all, name));
      return;
    }
    setTyped((all) => ({ ...all, [name]: value }));
    const saved = await send(name, { fields: { [name]: value }, save_profile: field.profile && remember });
    // Kept when it was refused, or typed on meanwhile.
    if (saved) setTyped((all) => (all[name] === value ? without(all, name) : all));
  }

  // With the browser's Back key the page goes away while the officer is still in a field.
  const saveTyped = useEffectEvent(() => {
    for (const field of draft.fields) if (isChanged(field) && !problems[field.name]) void save(field);
  });
  useEffect(() => () => saveTyped(), []);

  return {
    draft,
    quotation,
    setQuotation,
    remember,
    setRemember,
    valueOf,
    save,
    problemOf: (part: string): ErrorInfo | undefined => problems[part],
    isSaving: (part: string) => saving.includes(part),
    hasProblem: Object.keys(problems).length > 0,
    /** Something was typed that the server does not have yet. */
    isUnsaved: draft.fields.some(isChanged) || (quotation ?? quoted).join("\n") !== quoted.join("\n"),

    /** Some fields are asked for only after a certain answer, such as the date of a stay. */
    applies(field: DraftField): boolean {
      const other = draft.fields.find((f) => f.name === field.only_if_field);
      return !field.only_if_field || (other !== undefined && field.only_if_values.includes(valueOf(other)));
    },

    type(field: DraftField, value: string) {
      setTyped((all) => ({ ...all, [field.name]: value }));
      setProblems((all) => without(all, field.name));
    },

    /** The field is left: what was typed is saved, unless it was just refused as it stands. */
    leave(field: DraftField) {
      if (field.name in typed && !problems[field.name]) void save(field);
    },

    /** The proposed value is right as it is. */
    confirm(field: DraftField) {
      if (saving.includes(field.name)) return; // leaving the field has saved a new value
      if (isChanged(field)) void save(field);
      else void send(field.name, { confirm: [field.name] });
    },

    confirmPart: (part: typeof EDITS | typeof DIRECTIONS) => send(part, { confirm: [part] }),
    saveDirections: (texts: string[]) => send(DIRECTIONS, { directions: texts.filter((t) => t.trim()) }),
    undoEdit: (key: string) => send(EDITS, { undo_edits: [key] }),
    answerRule: (key: string, use: boolean) => send(ruleKey(key), { rule_answers: { [key]: use } }),
  };
}

export type DraftForm = ReturnType<typeof useDraftForm>;
