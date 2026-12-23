import { useEffect, useMemo, useState } from "react";

import {
  downloadDraft,
  useAskDraft,
  useChangeFormat,
  useDraft,
  useDraftTemplates,
  useRereadDraft,
  useUpdateDraft,
} from "../../api/drafts";
import type { DraftField, DraftIssue, DraftView, ParagraphChange, PreviewBlock } from "../../api/types";
import { LoadingLines } from "../../components/Loading";
import { describeError } from "../../lib/errors";
import { DraftChat } from "./DraftChat";
import type { Changed } from "./DraftChat";
import { DraftPreview } from "./DraftPreview";
import type { Writing } from "./ParagraphEditor";
import { OpenPageButton } from "../documents/PageViewer";

const STATUS_TEXT: Record<string, string> = {
  found: "From the order",
  check: "Check this",
  entered: "Entered by you",
  profile: "Your saved details",
  default: "Usual wording",
};

function statusLine(field: DraftField): string {
  if (field.status === "found") return `From page ${field.page ?? "?"} of the order`;
  if (field.status === "check")
    return field.page ? `Check against page ${field.page} of the order` : "Check this";
  if (field.status) return STATUS_TEXT[field.status] ?? field.status;
  return field.required ? "Needed" : "Optional";
}

interface FieldProps {
  field: DraftField;
  value: string;
  confirmed: boolean;
  problem: DraftIssue | undefined;
  onChange: (value: string) => void;
  onConfirm: (checked: boolean) => void;
}

function FieldRow({ field, value, confirmed, problem, onChange, onConfirm }: FieldProps) {
  const id = `field-${field.name}`;
  const status = field.status ?? (field.required ? "missing" : "empty");
  const input =
    field.kind === "choice" ? (
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Choose…</option>
        {field.options.map((option) => (
          <option key={option} value={option}>
            {option === "yes" ? "Yes" : option === "no" ? "No" : option}
          </option>
        ))}
      </select>
    ) : field.kind === "longtext" ? (
      <textarea id={id} rows={value.length > 400 ? 12 : 3} value={value} onChange={(e) => onChange(e.target.value)} />
    ) : (
      <input
        id={id}
        type="text"
        inputMode={field.kind === "date" ? "text" : field.kind === "text" ? "text" : "numeric"}
        placeholder={field.kind === "date" ? "DD.MM.YYYY" : undefined}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  return (
    <div className={`draft-field draft-${status}${problem ? " draft-problem" : ""}`}>
      <label htmlFor={id}>
        {field.label}
        {!field.required && <span className="hint"> (optional)</span>}
      </label>
      {input}
      <div className="draft-source">
        <span className={`draft-badge badge-${status}`}>{statusLine(field)}</span>
        {field.quote && (
          <details>
            <summary>Words in the order</summary>
            <q>{field.quote}</q>
          </details>
        )}
        {field.status === "check" && (
          <label className="draft-confirm">
            <input type="checkbox" checked={confirmed} onChange={(e) => onConfirm(e.target.checked)} />
            {field.page ? "I have checked it against the order" : "I have checked it for this case"}
          </label>
        )}
      </div>
      {field.help && <p className="hint draft-help">{field.help}</p>}
      {problem && problem.code !== "unconfirmed" && problem.code !== "missing" && (
        <p className="draft-error">{problem.message}</p>
      )}
    </div>
  );
}

function Issues({ issues }: { issues: DraftIssue[] }) {
  const order = { blocking: 0, warning: 1, info: 2 } as const;
  const sorted = [...issues].sort((a, b) => order[a.severity] - order[b.severity]);
  const blocking = issues.filter((i) => i.severity === "blocking").length;
  return (
    <section className="draft-issues" aria-label="Checks">
      <h2>
        {blocking === 0
          ? "Nothing blocks the download"
          : `${blocking} thing${blocking === 1 ? "" : "s"} to fix before downloading`}
      </h2>
      <ul>
        {sorted.map((issue, i) => (
          <li key={i} className={`issue-${issue.severity}`}>
            {issue.fields[0] && issue.fields[0] !== "directions" ? (
              <a
                href={`#field-${issue.fields[0]}`}
                onClick={(e) => {
                  e.preventDefault();
                  document.getElementById(`field-${issue.fields[0]}`)?.focus();
                }}
              >
                {issue.message}
              </a>
            ) : (
              issue.message
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

function Rules({
  rules,
  busy,
  onAnswer,
}: {
  rules: DraftView["rules"];
  busy: boolean;
  onAnswer: (key: string, use: boolean) => void;
}) {
  if (rules.length === 0) return null;
  return (
    <section className="draft-group draft-rules" aria-labelledby="draft-rules-title">
      <h2 id="draft-rules-title">Rules from the manual on this claim</h2>
      <p className="hint">
        Found by the AI in the scanned manual. Compare each one with the page before you rely on it;
        whether it applies to the petitioner is your decision.
      </p>
      <ul>
        {rules.map((rule, i) => (
          <li key={i}>
            <strong>{rule.provision ? `${rule.provision}, ${rule.law}` : rule.law}</strong>{" "}
            <span className="source-page">p. {rule.page}</span>
            {rule.states ? (
              <p>It provides that {rule.states}.</p>
            ) : rule.origin === "usual" ? (
              <p>Named in the department&apos;s standard wording. This is where it starts.</p>
            ) : (
              <p>Used in wording you asked for in the chat.</p>
            )}
            {rule.origin === "doubt" && (
              <div className="rule-question">
                <p>
                  <strong>Your decision is needed:</strong> {rule.question}
                </p>
                <div className="draft-row">
                  <button type="button" className="button pill" disabled={busy} onClick={() => onAnswer(rule.key, true)}>
                    Yes, use this rule
                  </button>
                  <button type="button" className="button pill" disabled={busy} onClick={() => onAnswer(rule.key, false)}>
                    No, leave it out
                  </button>
                </div>
              </div>
            )}
            <details>
              <summary>Read the passage</summary>
              <p className="draft-quote">{rule.excerpt}</p>
            </details>
            <OpenPageButton book={rule.book} page={rule.page} excerpt={rule.excerpt} />
          </li>
        ))}
      </ul>
    </section>
  );
}

const EDIT_LABEL = { remove: "Removed", replace: "Changed", add: "Added" } as const;

/** What the officer changed in the format: each can be undone, and what the AI changed for them in
 * the chat is confirmed. */
function Edits({
  edits,
  busy,
  confirmed,
  setConfirmed,
  onUndo,
}: {
  edits: DraftView["edits"];
  busy: boolean;
  confirmed: boolean;
  setConfirmed: (value: boolean) => void;
  onUndo: (key: string) => void;
}) {
  if (edits.length === 0) {
    return (
      <p className="hint">
        To change, remove or add a paragraph, use the pencil beside it on the page. You can also ask
        for the change in the box under the page.
      </p>
    );
  }
  return (
    <section className="draft-group draft-rules" aria-labelledby="draft-edits-title">
      <h2 id="draft-edits-title">Your changes to the format</h2>
      <ul>
        {edits.map((edit) => (
          <li key={edit.key}>
            <strong>{EDIT_LABEL[edit.action]}</strong>
            <p className="draft-quote">
              {edit.action === "remove" ? edit.was : [edit.heading, edit.text].filter(Boolean).join(": ")}
            </p>
            <button type="button" className="button pill" disabled={busy} onClick={() => onUndo(edit.key)}>
              Undo
            </button>
          </li>
        ))}
      </ul>
      {edits.some((edit) => !edit.confirmed) && (
        <label className="draft-confirm">
          <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
          I have read these changes and they are right
        </label>
      )}
    </section>
  );
}

function Directions({
  draft,
  editing,
  setEditing,
  confirmed,
  setConfirmed,
}: {
  draft: DraftView;
  editing: string[] | null;
  setEditing: (value: string[] | null) => void;
  confirmed: boolean;
  setConfirmed: (value: boolean) => void;
}) {
  const doubtful = draft.directions.some((d) => d.status === "check");
  return (
    <fieldset className="draft-group">
      <legend>The court's direction, quoted word for word</legend>
      {editing === null ? (
        <>
          {draft.directions.length === 0 && (
            <p className="draft-error">No paragraph of the order was found. Add it below.</p>
          )}
          {draft.directions.map((d, i) => (
            <blockquote key={i} className={`draft-quote draft-${d.status}`}>
              <p>{d.text}</p>
              <span className={`draft-badge badge-${d.status}`}>
                {d.status === "found"
                  ? `Found word for word on page ${d.page}`
                  : d.status === "check"
                    ? `Not found word for word${d.page ? ` (said to be on page ${d.page})` : ""}`
                    : "Entered by you"}
              </span>
            </blockquote>
          ))}
          {doubtful && (
            <label className="draft-confirm">
              <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
              I have checked these paragraphs against the order
            </label>
          )}
          <button
            type="button"
            className="button pill"
            onClick={() => setEditing(draft.directions.map((d) => d.text).concat(draft.directions.length ? [] : [""]))}
          >
            Edit the quoted paragraphs
          </button>
        </>
      ) : (
        <>
          {editing.map((text, i) => (
            <textarea
              key={i}
              aria-label={`Paragraph ${i + 1}`}
              rows={4}
              value={text}
              onChange={(e) => setEditing(editing.map((t, j) => (j === i ? e.target.value : t)))}
            />
          ))}
          <div className="draft-row">
            <button type="button" className="button pill" onClick={() => setEditing([...editing, ""])}>
              Add a paragraph
            </button>
            <button type="button" className="button pill" onClick={() => setEditing(null)}>
              Cancel
            </button>
          </div>
          <p className="hint">Copy each paragraph exactly as the order writes it, with its number.</p>
        </>
      )}
    </fieldset>
  );
}

export function DraftEditor({ id, onBack }: { id: string; onBack: () => void }) {
  const query = useDraft(id);
  const update = useUpdateDraft(id);
  // Apart from `update`, so that a paragraph shows its own progress and its own error.
  const rewrite = useUpdateDraft(id);
  const reread = useRereadDraft(id);
  const ask = useAskDraft(id);
  const templates = useDraftTemplates().data ?? [];
  const changeFormat = useChangeFormat(id);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [confirm, setConfirm] = useState<Set<string>>(new Set());
  const [directions, setDirections] = useState<string[] | null>(null);
  const [saveProfile, setSaveProfile] = useState(true);
  const [writing, setWriting] = useState<Writing | null>(null);
  const [reviewed, setReviewed] = useState(false);
  const [before, setBefore] = useState<PreviewBlock[] | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const draft = query.data;

  // A saved draft is the new starting point: forget what was just sent.
  useEffect(() => {
    setEdits({});
    setConfirm(new Set());
    setDirections(null);
  }, [draft?.revision]);

  const groups = useMemo(() => {
    const out = new Map<string, DraftField[]>();
    for (const field of draft?.fields ?? []) out.set(field.group, [...(out.get(field.group) ?? []), field]);
    return [...out.entries()];
  }, [draft]);

  if (query.isError && !draft) return <p className="page-note">{describeError(query.error).message}</p>;
  if (!draft) return <LoadingLines label="Opening the draft…" lines={6} />;

  const valueOf = (field: DraftField) => edits[field.name] ?? field.value ?? "";
  /** Some fields are asked for only after a certain answer, such as the date of a stay. */
  const applies = (field: DraftField) => {
    if (!field.only_if_field) return true;
    const other = draft.fields.find((f) => f.name === field.only_if_field);
    return other !== undefined && field.only_if_values.includes(valueOf(other));
  };
  const dirty = Object.keys(edits).length > 0 || confirm.size > 0 || directions !== null;
  const problems = new Map<string, DraftIssue>();
  for (const issue of draft.issues) for (const name of issue.fields) if (!problems.has(name)) problems.set(name, issue);
  const saveError = update.error ?? reread.error ?? changeFormat.error;

  function save() {
    if (!draft) return;
    setBefore(null);
    update.mutate({
      revision: draft.revision,
      fields: edits,
      confirm: [...confirm],
      directions: directions?.filter((t) => t.trim()) ?? undefined,
      save_profile: saveProfile && Object.keys(edits).some((n) => draft.fields.find((f) => f.name === n)?.profile),
    });
  }

  function saveParagraph(change: ParagraphChange) {
    if (!draft) return;
    setBefore(null);
    rewrite.mutate(
      { revision: draft.revision, paragraphs: [change] },
      {
        onSuccess: () => {
          setWriting(null);
          setReviewed(false);
        },
      },
    );
  }

  async function askFor(message: string): Promise<Changed> {
    if (!draft) return { answer: "", field: null };
    setBefore(null);
    const reply = await ask.mutateAsync({ revision: draft.revision, message });
    if (reply.draft.revision !== draft.revision) {
      setBefore(draft.preview);
      setReviewed(false);
    }
    const was = new Map(draft.fields.map((f) => [f.name, f.value]));
    const field = reply.draft.fields.find((f) => f.status === "check" && f.value !== was.get(f.name));
    return { answer: reply.answer, field: field?.name ?? null };
  }

  async function download() {
    setDownloadError(null);
    setDownloading(true);
    try {
      await downloadDraft(id);
    } catch (error) {
      setDownloadError(describeError(error).message);
    } finally {
      setDownloading(false);
    }
  }

  return (
    <section className="draft" aria-label={draft.title}>
      <header className="draft-header">
        <button type="button" className="button pill" onClick={onBack}>
          Back
        </button>
        <h1>{draft.title}</h1>
        {draft.pages_total !== null && (
          <span className="hint">
            Read {draft.pages_read} of {draft.pages_total} pages of the order
          </span>
        )}
      </header>
      <p className="banner banner-info">
        {draft.pages_total === null
          ? "This draft was made without a court order: the facts are only what you gave. "
          : "The facts are copied from the order. "}
        The rules come from the manual and the wording is the
        department's format. Every value shows where it came from. Read the whole draft before it is sworn or signed.
      </p>
      {templates.length > 1 && (
        <div className="draft-format">
          <label htmlFor="draft-format">Format</label>
          <select
            id="draft-format"
            value={draft.template}
            disabled={dirty || changeFormat.isPending || ask.isPending}
            onChange={(e) => changeFormat.mutate({ revision: draft.revision, template: e.target.value })}
          >
            {templates.map((t) => (
              <option key={t.id} value={t.id}>
                {t.title}
              </option>
            ))}
          </select>
          <p className="hint">
            {dirty
              ? "Save your changes before changing the format."
              : `${templates.find((t) => t.id === draft.template)?.when ?? ""} If this does not fit the case, pick another: what you entered is kept.`}
          </p>
        </div>
      )}
      <Issues issues={draft.issues} />

      <div className="draft-columns">
        <form
          className="draft-form"
          // What is typed here while the draft is being changed would be lost.
          inert={ask.isPending}
          onSubmit={(e) => {
            e.preventDefault();
            save();
          }}
        >
          <Rules
            rules={draft.rules}
            busy={dirty || update.isPending}
            onAnswer={(key, use) => update.mutate({ revision: draft.revision, rule_answers: { [key]: use } })}
          />
          <Edits
            edits={draft.edits}
            busy={dirty || update.isPending}
            confirmed={confirm.has("edits")}
            setConfirmed={(checked) => {
              const next = new Set(confirm);
              if (checked) next.add("edits");
              else next.delete("edits");
              setConfirm(next);
            }}
            onUndo={(key) => update.mutate({ revision: draft.revision, undo_edits: [key] })}
          />
          {groups.map(([group, fields]) => (
            <fieldset key={group} className="draft-group">
              <legend>{group}</legend>
              {fields
                .filter(applies)
                .map((field) => (
                  <FieldRow
                    key={field.name}
                    field={field}
                    value={valueOf(field)}
                    confirmed={confirm.has(field.name)}
                    problem={problems.get(field.name)}
                    onChange={(value) => setEdits({ ...edits, [field.name]: value })}
                    onConfirm={(checked) => {
                      const next = new Set(confirm);
                      if (checked) next.add(field.name);
                      else next.delete(field.name);
                      setConfirm(next);
                    }}
                  />
                ))}
              {fields.some((f) => f.profile) && (
                <label className="draft-confirm">
                  <input type="checkbox" checked={saveProfile} onChange={(e) => setSaveProfile(e.target.checked)} />
                  Remember these details for my next draft
                </label>
              )}
            </fieldset>
          ))}
          <Directions
            draft={draft}
            editing={directions}
            setEditing={setDirections}
            confirmed={confirm.has("directions")}
            setConfirmed={(checked) => {
              const next = new Set(confirm);
              if (checked) next.add("directions");
              else next.delete("directions");
              setConfirm(next);
            }}
          />
          <div className="draft-actions">
            <button type="submit" className="button button-primary pill" disabled={!dirty || update.isPending}>
              {update.isPending ? "Saving…" : "Save changes"}
            </button>
            {draft.pages_total !== null && <button
              type="button"
              className="button pill"
              disabled={dirty || reread.isPending}
              title="Read the order again with the AI. What you entered or confirmed is kept."
              onClick={() => reread.mutate(draft.revision)}
            >
              {reread.isPending ? "Reading the order…" : "Read the order again"}
            </button>}
          </div>
          {saveError && (
            <p role="alert" className="draft-error">
              {describeError(saveError).message}
            </p>
          )}
        </form>

        <div className="draft-side">
          <DraftPreview
            blocks={draft.preview}
            writing={writing}
            setWriting={(next) => {
              rewrite.reset();
              setWriting(next);
            }}
            onSave={saveParagraph}
            saving={rewrite.isPending || ask.isPending}
            blocked={dirty || update.isPending}
            error={rewrite.error ? describeError(rewrite.error).message : null}
            before={before}
          />
          <DraftChat
            draft={draft}
            onAsk={askFor}
            busy={ask.isPending}
            blocked={
              dirty ||
              writing !== null ||
              update.isPending ||
              rewrite.isPending ||
              reread.isPending ||
              changeFormat.isPending
            }
          />
          <div className="draft-download">
            <label className="draft-confirm">
              <input type="checkbox" checked={reviewed} onChange={(e) => setReviewed(e.target.checked)} />
              I have read the whole draft and checked its facts against the order
            </label>
            <button
              type="button"
              className="button button-primary pill"
              disabled={!draft.can_export || dirty || writing !== null || ask.isPending || !reviewed || downloading}
              onClick={() => void download()}
            >
              {downloading ? "Preparing…" : "Download Word file"}
            </button>
            {(dirty || writing !== null) && <p className="hint">Save your changes first.</p>}
            {!draft.can_export && !dirty && writing === null && <p className="hint">Fix the points marked above first.</p>}
            {downloadError && (
              <p role="alert" className="draft-error">
                {downloadError}
              </p>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
