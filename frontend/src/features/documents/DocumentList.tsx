import { useState } from "react";

import { useDeleteDocument, useDocuments } from "../../api/documents";
import type { DocumentStatus } from "../../api/types";
import { LoadingLines } from "../../components/Loading";

interface Props {
  selectedId: string | null;
  onSelect: (id: string) => void;
  /** Called after a document has been deleted, so the page can stop showing it. */
  onDeleted: (id: string) => void;
}

const STATUS_LABEL: Record<DocumentStatus, string> = {
  processing: "Processing",
  ready: "Ready",
  failed: "Failed",
};

export function DocumentList({ selectedId, onSelect, onDeleted }: Props) {
  const { data, isPending, isError } = useDocuments();
  const remove = useDeleteDocument();
  const [confirmingId, setConfirmingId] = useState<string | null>(null);

  if (isPending) return <LoadingLines label="Loading documents…" lines={3} />;
  if (isError) return <p className="hint">Couldn't load your documents.</p>;
  if (data.length === 0) return <p className="hint">No documents yet.</p>;

  const confirmDelete = (id: string) => {
    remove.mutate(id, {
      onSuccess: () => {
        setConfirmingId(null);
        onDeleted(id);
      },
    });
  };

  return (
    <nav aria-label="Your documents">
      <ul className="document-list">
        {data.map((document) => (
          <li key={document.id} className="document-row">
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
                {document.built_in && <span>Built in, for everyone</span>}
              </span>
            </button>
            {document.built_in ? null : confirmingId === document.id ? (
              <div className="document-confirm" role="group" aria-label={`Delete ${document.filename}`}>
                <p>Delete this file and its chat? This can't be undone.</p>
                {remove.isError && (
                  <p role="alert" className="document-delete-error">
                    Couldn't delete it. Please try again.
                  </p>
                )}
                <div className="document-confirm-actions">
                  <button
                    type="button"
                    className="danger"
                    disabled={remove.isPending}
                    onClick={() => confirmDelete(document.id)}
                  >
                    {remove.isPending ? "Deleting…" : "Yes, delete"}
                  </button>
                  <button
                    type="button"
                    className="secondary"
                    disabled={remove.isPending}
                    onClick={() => setConfirmingId(null)}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            ) : (
              <button
                type="button"
                className="document-delete"
                aria-label={`Delete ${document.filename}`}
                onClick={() => {
                  remove.reset();
                  setConfirmingId(document.id);
                }}
              >
                Delete
              </button>
            )}
          </li>
        ))}
      </ul>
    </nav>
  );
}
