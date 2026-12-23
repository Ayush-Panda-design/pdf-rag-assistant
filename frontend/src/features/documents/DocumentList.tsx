import { useReadAhead } from "../../api/chat";
import { useDeleteDocument, useDocuments } from "../../api/documents";
import type { DocumentView } from "../../api/types";
import { DeleteWithCheck } from "../../components/DeleteWithCheck";
import { Icon } from "../../components/Icon";
import { LoadingLines } from "../../components/Loading";
import { when } from "../../lib/when";
import { readingStatus } from "./readingStatus";

interface Props {
  selectedId: string | null;
  onSelect: (id: string) => void;
  /** Called after a document has been deleted, so the page can stop showing it. */
  onDeleted: (id: string) => void;
}

function Row({ document, selectedId, onSelect, onDeleted }: Props & { document: DocumentView }) {
  const remove = useDeleteDocument();
  const readAhead = useReadAhead();
  const { id, filename, status } = document;
  const ahead = () => readAhead(id);
  return (
    <li className="row">
      <button
        type="button"
        className="row-open"
        aria-current={id === selectedId ? "true" : undefined}
        onPointerEnter={ahead}
        onFocus={ahead}
        onClick={() => onSelect(id)}
      >
        <Icon name={document.built_in ? "book" : "file"} />
        <span className="row-name" title={filename}>
          {filename}
        </span>
        <span className="row-about">
          {status === "processing" && <span className="badge">{readingStatus(document)}</span>}
          {status === "failed" && <span className="badge badge-alert">Couldn&apos;t be read</span>}
          {document.page_count !== null && <span>{document.page_count} pages</span>}
        </span>
        <span className="row-when">
          {document.built_in ? "Built in, for everyone" : `Added ${when(document.created_at)}`}
        </span>
      </button>
      {!document.built_in && (
        <DeleteWithCheck
          name={filename}
          question="Delete this file and its chats? This can't be undone."
          busy={remove.isPending}
          failed={remove.isError}
          onAsk={() => remove.reset()}
          onDelete={() => remove.mutate(id, { onSuccess: () => onDeleted(id) })}
        />
      )}
    </li>
  );
}

export function DocumentList(props: Props) {
  const { data, isPending, isError } = useDocuments();

  if (isPending) return <LoadingLines label="Loading documents…" lines={3} />;
  if (isError) return <p className="hint">Couldn&apos;t load your documents.</p>;
  if (data.length === 0) return <p className="hint">No documents yet.</p>;
  return (
    <ul className="rows" aria-label="Your documents">
      {data.map((document) => (
        <Row key={document.id} document={document} {...props} />
      ))}
    </ul>
  );
}
