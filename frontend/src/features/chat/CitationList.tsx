import { useState } from "react";

import type { Citation } from "../../api/types";

export function pageLabel(citation: Pick<Citation, "page_start" | "page_end">): string {
  return citation.page_start === citation.page_end
    ? `p. ${citation.page_start}`
    : `pp. ${citation.page_start}–${citation.page_end}`;
}

/** One passage the answer came from. The excerpt is shortened until the card is opened. */
function SourceCard({ citation }: { citation: Citation }) {
  const [open, setOpen] = useState(false);
  return (
    <li className={`source${open ? " source-open" : ""}`}>
      <button type="button" aria-expanded={open} onClick={() => setOpen((value) => !value)}>
        <span className="source-head">
          <span className="source-title">{citation.section ?? "Document text"}</span>
          <span className="source-page">{pageLabel(citation)}</span>
        </span>
        <span className="source-excerpt">{citation.excerpt}</span>
        <span className="source-more">{open ? "Show less" : "Read excerpt"}</span>
      </button>
    </li>
  );
}

export function CitationList({ citations }: { citations: Citation[] }) {
  if (citations.length === 0) return null;
  return (
    <div className="citations">
      <p className="bubble-label">Sources</p>
      <ul className="sources">
        {citations.map((citation) => (
          <SourceCard key={citation.source_id} citation={citation} />
        ))}
      </ul>
    </div>
  );
}
