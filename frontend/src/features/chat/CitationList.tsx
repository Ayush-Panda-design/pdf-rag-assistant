import type { Citation } from "../../api/types";

export function pageLabel(citation: Pick<Citation, "page_start" | "page_end">): string {
  return citation.page_start === citation.page_end
    ? `p. ${citation.page_start}`
    : `pp. ${citation.page_start}–${citation.page_end}`;
}

export function CitationList({ citations }: { citations: Citation[] }) {
  if (citations.length === 0) return null;
  return (
    <div className="citations">
      <p className="citations-title">Sources</p>
      <ul>
        {citations.map((citation) => (
          <li key={citation.source_id}>
            <details>
              <summary>
                <span className="citation-page">{pageLabel(citation)}</span>{" "}
                {citation.section && <span className="citation-section">{citation.section}</span>}
              </summary>
              <blockquote>{citation.excerpt}</blockquote>
            </details>
          </li>
        ))}
      </ul>
    </div>
  );
}
