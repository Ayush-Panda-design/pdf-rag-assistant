import { useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";

import { useDocuments } from "../../api/documents";
import { useAskDraft, useDownloadDraft, useDraft, useDraftSaving, useUpdateDraft } from "../../api/drafts";
import type { DraftField, DraftView, ParagraphChange, PreviewBlock } from "../../api/types";
import { Icon } from "../../components/Icon";
import { LoadingPage } from "../../components/Loading";
import { panelId, tabId, Tabs } from "../../components/Tabs";
import { describeError } from "../../lib/errors";
import { useAskBeforeClosing } from "../../lib/useAskBeforeClosing";
import { useKept } from "../../lib/useKept";
import { useMedia } from "../../lib/useMedia";
import { OpenSidebar } from "../layout/PageHead";
import { Changes } from "./Changes";
import { Details } from "./Details";
import { DraftPaper } from "./DraftPaper";
import { DraftRequest } from "./DraftRequest";
import type { Earlier, Replied } from "./DraftRequest";
import { FormatMenu } from "./FormatMenu";
import type { Writing } from "./ParagraphEditor";
import { Rules } from "./Rules";
import { LAST_STEP, pointId, ToDo } from "./ToDo";
import { useDraftForm } from "./useDraftForm";
import { usePoints } from "./usePoints";

/** "page" is the document itself. It has a tab only where it does not fit beside the others. */
type TabName = "page" | "todo" | "details" | "rules" | "changes";

interface Props {
  id: string;
  onBack: () => void;
}

/** The paragraph being written. It is kept while another page of the app is looked at. */
function useWriting({ id, preview }: DraftView): [Writing | null, (writing: Writing | null) => void] {
  const [writing, setWriting] = useKept<Writing | null>(`${id} paragraph`, null);
  const exists = preview.some((block) => block.edit !== null && block.edit.key === writing?.key);
  return [exists ? writing : null, setWriting];
}

/** Words of the document that show where a detail stands in it; "" when they could be anywhere. */
function wordsFor(field: DraftField | undefined): string {
  if (!field) return "";
  const { kind, label, value } = field;
  if (!value) return `[${label}]`;
  const start = value.split("\n")[0]?.slice(0, 40) ?? "";
  return kind === "choice" || kind === "year" || start.length < 3 ? "" : start;
}

function Editor({ draft, onBack }: { draft: DraftView; onBack: () => void }) {
  const { id } = draft;
  const wide = useMedia("(min-width: 1001px)");
  const [tab, setTab] = useState<TabName>("page");
  const current = wide && tab === "page" ? "todo" : tab;
  const form = useDraftForm(draft);
  const points = usePoints(form);
  const left = points.filter((point) => !point.done);
  // Apart from the details, so that a paragraph shows its own progress and its own error.
  const rewrite = useUpdateDraft(id);
  const ask = useAskDraft(id);
  const download = useDownloadDraft(id);
  const saving = useDraftSaving(id);
  const [writing, setWriting] = useWriting(draft);
  const unsaved = form.isUnsaved || (writing !== null && writing.text.trim() !== writing.was.trim());
  useAskBeforeClosing(unsaved || saving);
  const [atField, setAtField] = useState("");
  // The state the officer has read, and the one a request has led to with the page before it.
  // Both end with the next change.
  const [readRevision, setReadRevision] = useState<number | null>(null);
  const [asked, setAsked] = useState<{ revision: number; before: PreviewBlock[] } | null>(null);
  const read = readRevision === draft.revision && left.length === 0;
  const order = useDocuments().data?.find((document) => document.id === draft.document_id && !document.built_in);
  const heading = useRef<HTMLHeadingElement>(null);

  // The page has changed under a keyboard or a screen reader: go on from its title.
  useLayoutEffect(() => heading.current?.focus({ preventScroll: true }), []);

  /** Opens a tab and goes to a part of it. */
  function lead(to: TabName, partId: string) {
    flushSync(() => setTab(to));
    const part = document.getElementById(partId);
    part?.scrollIntoView({ block: "center" });
    part?.focus({ preventScroll: true });
  }

  function showPoint(key: string) {
    const isField = draft.fields.some((field) => field.name === key);
    if (!points.some((point) => point.key === key)) lead("details", `field-${key}`);
    else lead("todo", isField ? `field-${key}` : pointId(key));
  }

  function onGap(label: string) {
    const field = draft.fields.find((other) => other.label === label);
    const next = field?.name ?? points.find((point) => point.kind === "directions")?.key;
    if (next) showPoint(next);
    else lead("todo", LAST_STEP);
  }

  function onDownload() {
    if (writing) {
      setTab("page");
      window.setTimeout(() => window.document.querySelector<HTMLElement>(".paragraph-editor textarea")?.focus());
    } else if (left[0]) showPoint(left[0].key);
    else if (!read) lead("todo", LAST_STEP);
    else download.mutate();
  }

  async function askFor(message: string, earlier: Earlier): Promise<Replied> {
    const { was, draft: now, ...reply } = await ask.send({ message, earlier });
    if (now.revision !== was.revision) setAsked({ revision: now.revision, before: was.preview });
    const old = new Map(was.fields.map((field) => [field.name, field.value]));
    const field = now.fields.find((other) => other.status === "check" && other.value !== old.get(other.name));
    return { ...reply, field: field?.name ?? null };
  }

  function status(): string {
    if (ask.isPending) return "Working…"; // perhaps only on an answer, so nothing is being saved
    if (saving) return "Saving…";
    if (form.hasProblem || rewrite.error) return "Not saved";
    return unsaved ? "Not saved yet" : "Saved";
  }

  const saveParagraph = (change: ParagraphChange) =>
    rewrite.mutate({ paragraphs: [change] }, { onSuccess: () => setWriting(null) });
  const onAt = (field: DraftField) => setAtField(field.name);

  const panels = {
    todo: () => (
      <ToDo
        form={form}
        points={points}
        onAt={onAt}
        read={read}
        onRead={(checked) => setReadRevision(checked ? draft.revision : null)}
        onDownload={onDownload}
        downloading={download.isPending}
        downloadError={download.error ? describeError(download.error).message : null}
      />
    ),
    details: () => <Details form={form} onAt={onAt} />,
    rules: () => <Rules form={form} />,
    changes: () => <Changes form={form} />,
  };
  const tabs = (
    <Tabs<TabName>
      label="Parts of the draft"
      prefix="draft"
      current={current}
      onChange={setTab}
      tabs={[
        ...(wide ? [] : [{ id: "page" as const, label: "Document" }]),
        { id: "todo", label: "To do", count: left.length },
        { id: "details", label: "Details" },
        { id: "rules", label: "Rules" },
        { id: "changes", label: "Changes", count: draft.edits.length },
      ]}
    />
  );

  return (
    <section className="draft" aria-label={draft.title}>
      <header className="draft-top">
        <OpenSidebar />
        <button type="button" className="button pill" onClick={onBack}>
          <Icon name="back" />
          <span>Back</span>
        </button>
        <div className="draft-name">
          <h1 ref={heading} tabIndex={-1} title={draft.title}>
            {draft.title}
          </h1>
          <p className="hint">{order ? `From ${order.filename}` : "Made without a court order"}</p>
        </div>
        <p className="hint draft-saved" role="status">
          {status()}
        </p>
        <FormatMenu draft={draft} disabled={writing !== null || ask.isPending} />
        <button
          type="button"
          className="button button-primary pill"
          disabled={download.isPending}
          onClick={onDownload}
        >
          <Icon name="download" />
          <span>Download</span>
        </button>
      </header>
      {!wide && tabs}
      <div className="draft-body">
        {(wide || current === "page") && (
          <div
            className="draft-desk"
            {...(!wide && { role: "tabpanel", id: panelId("draft", "page"), "aria-labelledby": tabId("draft", "page") })}
          >
            <DraftPaper
              blocks={draft.preview}
              writing={writing}
              setWriting={(next) => {
                rewrite.reset();
                setWriting(next);
              }}
              onSave={saveParagraph}
              saving={rewrite.isPending}
              busy={ask.isPending}
              error={rewrite.error ? describeError(rewrite.error).message : null}
              before={asked?.revision === draft.revision ? asked.before : null}
              look={wordsFor(draft.fields.find((field) => field.name === atField))}
              onGap={onGap}
            />
            <DraftRequest
              draft={draft}
              onAsk={askFor}
              busy={ask.isPending}
              blocked={writing !== null}
              onShow={showPoint}
            />
          </div>
        )}
        {current !== "page" && (
          <div className="draft-side">
            {wide && tabs}
            <div
              key={current}
              className="draft-panel"
              role="tabpanel"
              id={panelId("draft", current)}
              aria-labelledby={tabId("draft", current)}
            >
              {panels[current]()}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}

/** One court document: the page itself, a box for questions and changes, and what is left to settle. */
export function DraftEditor({ id, onBack }: Props) {
  const { data: draft, error, refetch } = useDraft(id);
  // Another format has other points and paragraphs, so its page starts afresh.
  if (draft) return <Editor key={draft.template} draft={draft} onBack={onBack} />;
  return (
    <section className="draft" aria-label="Court document">
      <header className="draft-top">
        <OpenSidebar />
        <button type="button" className="button pill" onClick={onBack}>
          <Icon name="back" />
          <span>Back</span>
        </button>
      </header>
      {error ? (
        <div className="page-note" role="alert">
          <p>{describeError(error).message}</p>
          <button type="button" className="button pill" onClick={() => void refetch()}>
            Try again
          </button>
        </div>
      ) : (
        <LoadingPage label="Opening the document…" />
      )}
    </section>
  );
}
