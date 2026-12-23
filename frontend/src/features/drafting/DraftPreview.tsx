import { Fragment, useEffect, useRef } from "react";

import type { ParagraphChange, PreviewBlock } from "../../api/types";
import { Icon } from "../../components/Icon";
import { ParagraphEditor } from "./ParagraphEditor";
import type { Writing } from "./ParagraphEditor";

interface Props {
  blocks: PreviewBlock[];
  writing: Writing | null;
  setWriting: (writing: Writing | null) => void;
  onSave: (change: ParagraphChange) => void;
  saving: boolean;
  /** Something else on the draft is not saved yet, and would be lost. */
  blocked: boolean;
  error: string | null;
  /** The page before the last change asked for in the chat, to show what is different now. */
  before?: PreviewBlock[] | null;
}

/** The words of a block without its number: a paragraph that only moved down is not a new one. */
function wording(block: PreviewBlock): string {
  const text = [block.runs.map((run) => run.text).join(""), ...block.rows.flat()].join("\n");
  return text.replace(/^\(\d+\)\s*/, "");
}

function editLabel({ number, edit }: PreviewBlock): string {
  if (number !== null) return `Edit paragraph ${number}`;
  return `Edit the paragraph “${edit?.text.split(" ").slice(0, 5).join(" ")}…”`;
}

/** The draft as the Word file lays it out: the same blocks the server renders to .docx. */
export function DraftPreview({ blocks, writing, setWriting, onSave, saving, blocked, error, before }: Props) {
  const paper = useRef<HTMLDivElement>(null);
  const old = new Set(before?.map(wording));
  const isNew = (block: PreviewBlock) => Boolean(before) && block.type === "paragraph" && !old.has(wording(block));

  // Bring the place of the change into view: the first block that is not as it was.
  useEffect(() => {
    if (!before || !paper.current) return;
    const place = blocks.findIndex((block, i) => !before[i] || wording(block) !== wording(before[i]));
    const block = paper.current.children[place];
    if (!block) return;
    const page = paper.current;
    // After the reply has been written beside it: the page gives way to it and gets shorter.
    const later = window.setTimeout(() => {
      const down = block.getBoundingClientRect().top - page.getBoundingClientRect().top;
      page.scrollTop += down - 24;
    }, 60);
    return () => window.clearTimeout(later);
    // Only when a new change arrives, not when the officer edits the page afterwards.
  }, [before]);

  const editor = writing && (
    <ParagraphEditor
      writing={writing}
      setWriting={setWriting}
      onSave={onSave}
      saving={saving}
      blocked={blocked}
      error={error}
    />
  );
  return (
    <div ref={paper} className="draft-paper" aria-label="Preview of the document">
      {blocks.map((block, i) => {
        if (block.type === "page_break") return <hr key={i} className="pv-break" aria-label="New page" />;
        if (block.type === "table") {
          const [head = [], ...rows] = block.rows;
          return (
            <table key={i} className="pv-table">
              <thead>
                <tr>{head.map((cell) => <th key={cell}>{cell}</th>)}</tr>
              </thead>
              <tbody>
                {rows.map((row, r) => (
                  <tr key={r}>
                    {row.map((cell, c) => (
                      <td key={c}>
                        {cell.split("\n").map((line, l) => <div key={l}>{line}</div>)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          );
        }
        const { edit } = block;
        const open = edit && writing?.key === edit.key;
        if (open && writing.action === "replace") return <Fragment key={i}>{editor}</Fragment>;
        const paragraph = (
          <p key={i} className={`pv pv-${block.align ?? "justify"} pv-${block.style ?? "body"}${block.indent_first ? " pv-indent" : ""}${isNew(block) ? " pv-new" : ""}`}>
            {block.number !== null && <span className="pv-num">{block.number}.</span>}
            {block.runs.map((run, r) => {
              // Gaps the officer still has to fill show as [Label]; mark them so they stand out.
              const parts = run.text.split(/(\[[^\]]+\])/);
              return (
                <span
                  key={r}
                  className={[run.bold && "pv-bold", run.underline && "pv-under", run.italic && "pv-italic"].filter(Boolean).join(" ") || undefined}
                >
                  {parts.map((part, p) =>
                    /^\[[^\]]+\]$/.test(part) ? <mark key={p} className="pv-gap">{part}</mark> : part,
                  )}
                </span>
              );
            })}
            {edit && (
              <button
                type="button"
                className="pv-edit"
                aria-label={editLabel(block)}
                title={blocked ? "Save your other changes first" : "Edit this paragraph"}
                disabled={blocked || saving || writing !== null}
                onClick={() => setWriting({ key: edit.key, action: "replace", text: edit.text, was: edit.text })}
              >
                <Icon name="pen" />
              </button>
            )}
          </p>
        );
        return open ? <Fragment key={i}>{paragraph}{editor}</Fragment> : paragraph;
      })}
    </div>
  );
}
