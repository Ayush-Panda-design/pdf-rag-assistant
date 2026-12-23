import { useId, useState } from "react";

import type { Citation } from "../../api/types";
import { Icon } from "../../components/Icon";
import { OpenPageButton } from "../documents/PageViewer";

export function pageLabel(citation: Pick<Citation, "page_start" | "page_end">): string {
  return citation.page_start === citation.page_end
    ? `p. ${citation.page_start}`
    : `pp. ${citation.page_start}–${citation.page_end}`;
}

/** One passage the answer came from: where it stands, and its words when it is opened. */
function Source({ citation, number }: { citation: Citation; number?: number }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <li className="source">
      <div className="source-line">
        <button type="button" className="source-toggle" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
          {number !== undefined && <span className="source-number">{number}</span>}
          <span className="source-title">{citation.section ?? "Document text"}</span>
          <span className="source-page">{pageLabel(citation)}</span>
          <Icon name="down" />
        </button>
        <OpenPageButton
          documentId={citation.document_id}
          book={citation.book}
          page={citation.page_start}
          excerpt={citation.excerpt}
        />
      </div>
      {open && (
        <div id={id} className="source-words">
          {citation.book && <p className="hint">{citation.book}</p>}
          <p>{citation.excerpt}</p>
        </div>
      )}
    </li>
  );
}

interface ListProps {
  citations: Citation[];
  /** Number the passages, to match the numbers shown after each sentence of an answer. */
  numbered?: boolean;
}

export function CitationList({ citations, numbered = false }: ListProps) {
  if (citations.length === 0) return null;
  return (
    <div className="citations">
      <p className="bubble-label">Sources</p>
      {numbered && (
        <p className="hint">The numbers match the sentences above. Open a source to compare the words.</p>
      )}
      <ul className="sources">
        {citations.map((citation, index) => (
          <Source key={citation.source_id} citation={citation} number={numbered ? index + 1 : undefined} />
        ))}
      </ul>
    </div>
  );
}
