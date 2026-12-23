import type { UploadResponse } from "../../api/types";
import { useAuth } from "../auth/AuthContext";
import { PageHead } from "../layout/PageHead";
import { DocumentList } from "./DocumentList";
import { UploadPanel } from "./UploadPanel";

interface Props {
  selectedId: string | null;
  onSelect: (id: string) => void;
  onUploaded: (document: UploadResponse) => void;
  /** Called after a document has been deleted, so the page can stop showing it. */
  onDeleted: (id: string) => void;
}

export function DocumentsPage({ selectedId, onSelect, onUploaded, onDeleted }: Props) {
  const { isGuest, openSignIn } = useAuth();
  return (
    <section className="library" aria-labelledby="library-title">
      <PageHead
        title="Documents"
        id="library-title"
        about="Open one to ask about it. Each document has its own chats."
      />
      <UploadPanel onUploaded={onUploaded} onBlocked={isGuest ? () => openSignIn() : undefined} />
      {isGuest ? (
        <p className="hint">Log in to upload PDFs and see them here.</p>
      ) : (
        <DocumentList selectedId={selectedId} onSelect={onSelect} onDeleted={onDeleted} />
      )}
    </section>
  );
}
