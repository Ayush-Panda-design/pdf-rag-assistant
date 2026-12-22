import type { PreviewBlock } from "../../api/types";

/** The draft as the Word file lays it out: the same blocks the server renders to .docx. */
export function DraftPreview({ blocks }: { blocks: PreviewBlock[] }) {
  return (
    <div className="draft-paper" aria-label="Preview of the affidavit">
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
        return (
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
          </p>
        );
      })}
    </div>
  );
}
