import { Fragment } from "react";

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
}

function editLabel({ number, edit }: PreviewBlock): string {
  if (number !== null) return `Edit paragraph ${number}`;
  return `Edit the paragraph “${edit?.text.split(" ").slice(0, 5).join(" ")}…”`;
}

/** The draft as the Word file lays it out: the same blocks the server renders to .docx. */
export function DraftPreview({ blocks, writing, setWriting, onSave, saving, blocked, error }: Props) {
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
    <div className="draft-paper" aria-label="Preview of the document">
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
          <p key={i} className={`pv pv-${block.align ?? "justify"} pv-${block.style ?? "body"}${block.indent_first ? " pv-indent" : ""}`}>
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
