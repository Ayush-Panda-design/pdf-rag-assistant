import { Fragment, useLayoutEffect, useMemo, useRef } from "react";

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
  /** The document is being changed by a request, so nothing can be opened to write in. */
  busy: boolean;
  error: string | null;
  /** The page before the last change asked for, to show what is different now. */
  before: PreviewBlock[] | null;
  /** Words to bring into view: the value of the detail the officer is at. */
  look: string;
  /** A red gap was pressed; it is named like the detail that is missing. */
  onGap: (label: string) => void;
}

const GAP = /(\[[^\]]+\])/;
const textOf = (block: PreviewBlock) =>
  [block.runs.map((run) => run.text).join(""), ...block.rows.flat()].join("\n");

/** The words of a block without its number: a paragraph that only moved down is not a new one. */
const wording = (block: PreviewBlock) => textOf(block).replace(/^\(\d+\)\s*/, "");

function editLabel({ number, edit }: PreviewBlock): string {
  if (number !== null) return `Edit paragraph ${number}`;
  return `Edit the paragraph “${edit?.text.split(" ").slice(0, 5).join(" ")}…”`;
}

/** The blocks of each sheet, with their place in the whole document. */
function sheetsOf(blocks: PreviewBlock[]): { block: PreviewBlock; place: number }[][] {
  const sheets: { block: PreviewBlock; place: number }[][] = [[]];
  blocks.forEach((block, place) => {
    if (block.type === "page_break") sheets.push([]);
    else sheets.at(-1)?.push({ block, place });
  });
  return sheets;
}

function Table({ rows: [head = [], ...rows] }: { rows: string[][] }) {
  return (
    <table className="pv-table">
      <thead>
        <tr>
          {head.map((cell) => (
            <th key={cell}>{cell}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, r) => (
          <tr key={r}>
            {row.map((cell, c) => (
              <td key={c}>
                {cell.split("\n").map((line, l) => (
                  <div key={l}>{line}</div>
                ))}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Words({ block, onGap }: { block: PreviewBlock; onGap: (label: string) => void }) {
  return block.runs.map((run, r) => (
    <span
      key={r}
      className={
        [run.bold && "pv-bold", run.underline && "pv-under", run.italic && "pv-italic"].filter(Boolean).join(" ") ||
        undefined
      }
    >
      {/* What still has to be filled in shows as [Label]. */}
      {run.text.split(GAP).map((part, p) =>
        GAP.test(part) ? (
          <button
            key={p}
            type="button"
            className="pv-gap"
            title="Fill this in"
            onClick={(e) => {
              e.stopPropagation();
              onGap(part.slice(1, -1));
            }}
          >
            {part}
          </button>
        ) : (
          part
        ),
      )}
    </span>
  ));
}

/** The document as the Word file lays it out: the same blocks the server renders to .docx. A
 * paragraph is pressed to change it in its place. */
export function DraftPaper(props: Props) {
  const { blocks, writing, setWriting, onSave, saving, busy, error, before, look, onGap } = props;
  const scroller = useRef<HTMLDivElement>(null);
  const sheets = useMemo(() => sheetsOf(blocks), [blocks]);
  const old = useMemo(() => new Set(before?.map(wording)), [before]);
  const looked = look ? blocks.findIndex((block) => textOf(block).includes(look)) : -1;
  const canWrite = writing === null && !busy;

  /** Brings a block near the top of the window, if it is not in view already. */
  function show(place: number) {
    const paper = scroller.current;
    const block = paper?.querySelector(`[data-place="${place}"]`);
    if (!paper || !block) return;
    const window = paper.getBoundingClientRect();
    const { top, bottom } = block.getBoundingClientRect();
    if (top < window.top || bottom > window.bottom) paper.scrollTop += top - window.top - window.height / 4;
  }

  // The place of the last change: the first block that is not as it was.
  useLayoutEffect(() => {
    if (before) show(blocks.findIndex((block, i) => !before[i] || wording(block) !== wording(before[i])));
    // Only when a new change arrives, not when the officer edits the page afterwards.
  }, [before]);

  useLayoutEffect(() => {
    if (looked >= 0) show(looked);
  }, [look]);

  // The editor has closed: the keyboard goes on from the paragraph it was in.
  const written = useRef("");
  useLayoutEffect(() => {
    const place = blocks.findIndex((block) => block.edit?.key === written.current);
    if (!writing && place >= 0)
      scroller.current
        ?.querySelector<HTMLElement>(`[data-place="${place}"] .pv-edit`)
        ?.focus({ preventScroll: true });
    written.current = writing?.key ?? "";
  }, [writing?.key]);

  const write = ({ edit }: PreviewBlock) =>
    edit && setWriting({ key: edit.key, action: "replace", text: edit.text, was: edit.text });

  function paragraph(block: PreviewBlock, place: number) {
    const { edit } = block;
    const isNew = before !== null && !old.has(wording(block));
    const names = [
      "pv",
      `pv-${block.align ?? "justify"}`,
      `pv-${block.style ?? "body"}`,
      block.indent_first && "pv-indent",
      edit && canWrite && "pv-can-edit",
      isNew && "pv-new",
      place === looked && "pv-look",
    ];
    return (
      <p
        className={names.filter(Boolean).join(" ")}
        data-place={place}
        onClick={() => {
          // Not after marking words to copy them.
          if (canWrite && window.getSelection()?.isCollapsed !== false) write(block);
        }}
      >
        {block.number !== null && <span className="pv-num">{block.number}.</span>}
        <Words block={block} onGap={onGap} />
        {edit && (
          <button
            type="button"
            className="pv-edit"
            aria-label={editLabel(block)}
            title="Edit this paragraph"
            disabled={!canWrite}
            onClick={(e) => {
              e.stopPropagation();
              write(block);
            }}
          >
            <Icon name="pen" />
          </button>
        )}
      </p>
    );
  }

  return (
    <div ref={scroller} className="paper" role="region" aria-label="The document">
      {sheets.map((sheet, s) => (
        <div key={s} className="sheet">
          {sheet.map(({ block, place }) => {
            const open = block.edit !== null && writing?.key === block.edit.key;
            return (
              <Fragment key={place}>
                {block.type === "table" ? (
                  <Table rows={block.rows} />
                ) : open && writing.action === "replace" ? null : (
                  paragraph(block, place)
                )}
                {open && (
                  <ParagraphEditor
                    writing={writing}
                    setWriting={setWriting}
                    onSave={onSave}
                    saving={saving}
                    error={error}
                  />
                )}
              </Fragment>
            );
          })}
        </div>
      ))}
    </div>
  );
}
