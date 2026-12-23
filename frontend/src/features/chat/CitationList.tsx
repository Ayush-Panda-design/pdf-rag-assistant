import { useState } from "react";

import type { Citation } from "../../api/types";
import { OpenPageButton } from "../documents/PageViewer";

export function pageLabel(citation: Pick<Citation, "page_start" | "page_end">): string {
  return citation.page_start === citation.page_end
    ? `p. ${citation.page_start}`
    : `pp. ${citation.page_start}–${citation.page_end}`;
}

/** One passage the answer came from. The excerpt is shortened until the card is opened. */
function SourceCard({ citation, number }: { citation: Citation; number?: number }) {
  const [open, setOpen] = useState(false);
  return (
    <li className={`source${open ? " source-open" : ""}`}>
      <button type="button" aria-expanded={open} onClick={() => setOpen((value) => !value)}>
        <span className="source-head">
          <span className="source-title">
            {number !== undefined && <span className="source-number">{number}</span>}
            {citation.section ?? "Document text"}
          </span>
          <span className="source-page">{pageLabel(citation)}</span>
        </span>
        {citation.book && <span className="source-book">From {citation.book}</span>}
        <span className="source-excerpt">{citation.excerpt}</span>
        <span className="source-more">{open ? "Show less" : "Read excerpt"}</span>
      </button>
      <OpenPageButton
        documentId={citation.document_id}
        book={citation.book}
        page={citation.page_start}
        excerpt={citation.excerpt}
      />
    </li>
  );
}

interface ListProps {
  citations: Citation[];
  /** Number the cards, to match the numbers shown after each sentence of an answer. */
  numbered?: boolean;
}

export function CitationList({ citations, numbered = false }: ListProps) {
  if (citations.length === 0) return null;
  return (
    <div className="citations">
      <p className="bubble-label">Sources</p>
      {numbered && (
        <p className="hint">
          The numbers show which passage each sentence was taken from. Open a passage to check
          that it says the same.
        </p>
      )}
      <ul className="sources">
        {citations.map((citation, index) => (
          <SourceCard
            key={citation.source_id}
            citation={citation}
            number={numbered ? index + 1 : undefined}
          />
        ))}
      </ul>
    </div>
  );
}
