import { useEffect } from "react";

import { ApiError } from "./api/client";
import { useDocument } from "./api/documents";
import { DocumentList } from "./features/documents/DocumentList";
import { UserMenu } from "./features/auth/UserMenu";
import { UploadPanel } from "./features/documents/UploadPanel";
import { ChatWindow } from "./features/chat/ChatWindow";
import { useChatSessions } from "./features/chat/useChatSessions";
import { useStoredState } from "./lib/useStoredState";

export default function App() {
  const [selectedId, setSelectedId] = useStoredState("pdfrag.selectedDocument");
  const document = useDocument(selectedId);
  const sessions = useChatSessions();

  // A remembered document may have been deleted; forget it instead of showing an error.
  useEffect(() => {
    if (document.error instanceof ApiError && document.error.code === "NOT_FOUND") {
      setSelectedId(null);
    }
  }, [document.error, setSelectedId]);

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">PDF Assistant</div>
        <UploadPanel onUploaded={(uploaded) => setSelectedId(uploaded.id)} />
        <section aria-labelledby="documents-title">
          <h2 id="documents-title" className="section-title">
            Your documents
          </h2>
          <DocumentList
            selectedId={selectedId}
            onSelect={setSelectedId}
            onDeleted={(id) => {
              if (id === selectedId) setSelectedId(null);
            }}
          />
        </section>
        <UserMenu />
      </aside>
      <main className="main">
        {selectedId && document.data ? (
          <ChatWindow
            key={document.data.id}
            document={document.data}
            session={sessions.get(document.data.id)}
            update={sessions.update}
          />
        ) : (
          <div className="empty empty-page">
            <h1>Chat with your PDF</h1>
            <p className="hint">
              {selectedId && document.isPending
                ? "Loading your document…"
                : "Upload a PDF to ask questions or draft letters, with answers taken only from the document."}
            </p>
          </div>
        )}
      </main>
    </div>
  );
}
