import { useDocuments } from "../../api/documents";
import type { DocumentStatus } from "../../api/types";

interface Props {
  selectedId: string | null;
  onSelect: (id: string) => void;
}

const STATUS_LABEL: Record<DocumentStatus, string> = {
  processing: "Processing",
  ready: "Ready",
  failed: "Failed",
};

export function DocumentList({ selectedId, onSelect }: Props) {
  const { data, isPending, isError } = useDocuments();

  if (isPending) return <p className="hint">Loading documents…</p>;
  if (isError) return <p className="hint">Couldn't load your documents.</p>;
  if (data.length === 0) return <p className="hint">No documents yet.</p>;

  return (
    <nav aria-label="Your documents">
      <ul className="document-list">
        {data.map((document) => (
          <li key={document.id}>
            <button
              type="button"
              className={`document-item${document.id === selectedId ? " document-item-active" : ""}`}
              aria-current={document.id === selectedId ? "true" : undefined}
              onClick={() => onSelect(document.id)}
            >
              <span className="document-name">{document.filename}</span>
              <span className="document-meta">
                <span className={`badge badge-${document.status}`}>
                  {STATUS_LABEL[document.status]}
                </span>
                {document.page_count !== null && <span>{document.page_count} pages</span>}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </nav>
  );
}
