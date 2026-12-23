import { useEffect, useRef, useState } from "react";

import { ApiError } from "./api/client";
import { useChatHistory } from "./api/chat";
import { useDocument } from "./api/documents";
import { Icon } from "./components/Icon";
import { LoadingChat } from "./components/Loading";
import { useAuth } from "./features/auth/AuthContext";
import { ChatWindow } from "./features/chat/ChatWindow";
import { Home } from "./features/chat/Home";
import { sessionFromHistory, useChatSessions } from "./features/chat/useChatSessions";
import { AdminUsers } from "./features/admin/AdminUsers";
import { DocumentList } from "./features/documents/DocumentList";
import { DraftWorkspace } from "./features/drafting/DraftWorkspace";
import { Sidebar } from "./features/layout/Sidebar";
import type { View } from "./features/layout/Sidebar";
import { Onboarding } from "./features/onboarding/Onboarding";
import { useOnboarding } from "./features/onboarding/useOnboarding";
import { describeError } from "./lib/errors";
import { useStoredState } from "./lib/useStoredState";

/** Matches the CSS breakpoint below which the sidebar covers the page instead of sitting beside it. */
const isNarrow = () => window.innerWidth <= 760;

export default function App() {
  const { user, isGuest, openSignIn } = useAuth();
  const onboarding = useOnboarding();
  const [storedId, setSelectedId] = useStoredState("pdfrag.selectedDocument");
  const selectedId = isGuest ? null : storedId;
  const document = useDocument(selectedId);
  const sessions = useChatSessions();
  // The PDF whose drafts are open in place of its chat.
  const [draftingFor, setDraftingFor] = useState<string | null>(null);
  const [draftId, setDraftId] = useState<string | null>(null);
  const opened = selectedId !== null && sessions.has(selectedId);
  const history = useChatHistory(selectedId, !isGuest && !opened);
  const { hydrate } = sessions;
  const loadedHistory = history.data;
  const [view, setView] = useState<View>("chat");
  const [draft, setDraft] = useState("");
  const [sidebarOpen, setSidebarOpen] = useState(() => !isNarrow());
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // A remembered document may have been deleted; forget it instead of showing an error.
  useEffect(() => {
    if (document.error instanceof ApiError && document.error.code === "NOT_FOUND") {
      setSelectedId(null);
    }
  }, [document.error, setSelectedId]);

  useEffect(() => {
    if (selectedId && loadedHistory) hydrate(selectedId, sessionFromHistory(loadedHistory));
  }, [selectedId, loadedHistory, hydrate]);

  function go(next: View) {
    setView(next);
    if (isNarrow()) setSidebarOpen(false);
  }

  function openChat(id: string | null) {
    setSelectedId(id);
    go("chat");
  }

  function writeLetter() {
    setDraft("Write a letter ");
    go("chat");
    window.setTimeout(() => inputRef.current?.focus());
  }

  return (
    <>
      <div className={`app${sidebarOpen ? "" : " app-wide"}`} inert={onboarding.open}>
        {sidebarOpen && (
          <>
            <Sidebar
              view={view}
              selectedId={selectedId}
              onNewChat={() => {
                setDraft("");
                openChat(null);
              }}
              onShowDocuments={() => go("documents")}
              onShowAdmin={() => go("admin")}
              onWriteLetter={writeLetter}
              onSelect={openChat}
              onClose={() => setSidebarOpen(false)}
              onShowTour={onboarding.show}
            />
            <div className="scrim" onClick={() => setSidebarOpen(false)} />
        </>
      )}
      <main className="main">
        {(!sidebarOpen || isGuest) && (
          <div className="topbar">
            {!sidebarOpen && (
              <button
                type="button"
                className="icon-button"
                aria-label="Open sidebar"
                onClick={() => setSidebarOpen(true)}
              >
                <Icon name="panel" />
              </button>
            )}
            {isGuest && (
              <div className="topbar-auth">
                <button type="button" className="button pill" onClick={() => openSignIn("login")}>
                  Log in
                </button>
                <button
                  type="button"
                  className="button button-primary pill"
                  onClick={() => openSignIn("signup")}
                >
                  Sign up
                </button>
              </div>
            )}
          </div>
        )}
        <div className="page">
          {view === "admin" && user?.is_admin ? (
            <AdminUsers />
          ) : view === "documents" ? (
            <section className="library" aria-labelledby="library-title">
              <header className="library-head">
                <h1 id="library-title">Documents</h1>
                <button type="button" className="button pill" onClick={() => openChat(null)}>
                  <Icon name="plus" />
                  Add a PDF
                </button>
              </header>
              {isGuest ? (
                <p className="hint">Log in to upload PDFs and see them here.</p>
              ) : (
                <DocumentList
                  selectedId={selectedId}
                  onSelect={openChat}
                  onDeleted={(id) => {
                    if (id === selectedId) setSelectedId(null);
                  }}
                />
              )}
            </section>
          ) : !selectedId ? (
            <Home
              draft={draft}
              setDraft={setDraft}
              onUploaded={(uploaded) => openChat(uploaded.id)}
              onOpen={openChat}
              onStart={(id) => {
                sessions.update(id, () => ({ conversationId: null, items: [] }));
                openChat(id);
              }}
              inputRef={inputRef}
            />
          ) : document.data && opened && draftingFor === document.data.id ? (
            <DraftWorkspace
              key={document.data.id}
              document={document.data}
              initialId={draftId}
              onBack={() => setDraftingFor(null)}
              onStart={() => {
                setDraftingFor(null);
                setDraft("Prepare the document this order needs");
                window.setTimeout(() => inputRef.current?.focus());
              }}
            />
          ) : document.data && opened ? (
            <ChatWindow
              onDraft={(id) => {
                setDraftId(id ?? null);
                setDraftingFor(document.data?.id ?? null);
              }}
              key={document.data.id}
              document={document.data}
              session={sessions.get(document.data.id)}
              update={sessions.update}
              draft={draft}
              setDraft={setDraft}
              inputRef={inputRef}
            />
          ) : !document.isError && !history.isError ? (
            <LoadingChat />
          ) : (
            <p className="page-note" role="status">
              {document.isError
                ? describeError(document.error).message
                : history.isError
                  ? describeError(history.error).message
                  : ""}
              {history.isError && (
                <button type="button" className="button pill" onClick={() => void history.refetch()}>
                  Try again
                </button>
              )}
            </p>
          )}
        </div>
      </main>
    </div>
    {onboarding.open && <Onboarding name={user?.name ?? ""} onClose={onboarding.close} />}
    </>
  );
}
