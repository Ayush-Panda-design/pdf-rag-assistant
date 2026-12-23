import { Activity, startTransition, useEffect, useState, ViewTransition } from "react";

import { useReadAhead } from "./api/chat";
import { ApiError } from "./api/client";
import { useDocument } from "./api/documents";
import { useReadDraftAhead } from "./api/drafts";
import type { DocumentView } from "./api/types";
import { LoadingPage } from "./components/Loading";
import { Screen } from "./components/Screen";
import { AdminUsers } from "./features/admin/AdminUsers";
import { useAuth } from "./features/auth/AuthContext";
import { ChatWindow } from "./features/chat/ChatWindow";
import { Home } from "./features/chat/Home";
import { useChatSessions } from "./features/chat/useChatSessions";
import { useMessageBox } from "./features/chat/useMessageBox";
import { DocumentsPage } from "./features/documents/DocumentsPage";
import { DraftEditor } from "./features/drafting/DraftEditor";
import { DraftsPage } from "./features/drafting/DraftsPage";
import { OpenSidebar, SidebarContext } from "./features/layout/PageHead";
import { Sidebar } from "./features/layout/Sidebar";
import type { PageName } from "./features/layout/Sidebar";
import { Onboarding } from "./features/onboarding/Onboarding";
import { useOnboarding } from "./features/onboarding/useOnboarding";
import { describeError } from "./lib/errors";
import { movePage } from "./lib/movePage";
import type { Direction } from "./lib/movePage";
import { useHistoryState } from "./lib/useHistoryState";
import { useStoredState } from "./lib/useStoredState";

/** What the page area shows. "chat" is the open document's chat, or the new-chat page without one. */
type Page = { name: PageName } | { name: "draft"; id: string; from: PageName };

/** Where the app is. The document stays open behind the other pages. */
interface Place {
  page: Page;
  documentId: string | null;
}

/** Matches the CSS breakpoint below which the sidebar covers the page instead of sitting beside it. */
const isNarrow = () => window.innerWidth <= 760;

export default function App() {
  const { user, isGuest, openSignIn } = useAuth();
  const onboarding = useOnboarding();
  const [lastId, setLastId] = useStoredState("pdfrag.selectedDocument");
  const [place, setPlace] = useHistoryState<Place>(user?.id ?? "", {
    page: { name: "chat" },
    documentId: isGuest ? null : lastId,
  });
  const { page, documentId: selectedId } = place;
  const document = useDocument(selectedId);
  const sessions = useChatSessions();
  const box = useMessageBox();
  const [sidebarOpen, setSidebarOpen] = useState(() => !isNarrow());
  const readAhead = useReadAhead();
  const readDraftAhead = useReadDraftAhead();

  const closeDocument = () => setPlace({ page, documentId: null }, { replace: true });

  // A remembered document may have been deleted; forget it instead of showing an error.
  useEffect(() => {
    if (document.error instanceof ApiError && document.error.code === "NOT_FOUND") closeDocument();
  }, [document.error]);

  // The next visit starts with this document. Its chat is read here after a reload or a step back;
  // when it is opened now, `openDocument` has done so.
  useEffect(() => {
    if (!isGuest) setLastId(selectedId);
    if (selectedId && !sessions.get(selectedId)) void sessions.open(selectedId);
  }, [selectedId]);

  /** Shows another page. On a phone the sidebar, which lies over the page, closes with it. */
  function go(
    next: Page,
    { documentId = selectedId, change = () => {}, direction = "switch" as Direction } = {},
  ) {
    movePage(() => {
      change();
      setPlace({ page: next, documentId });
      if (isNarrow()) setSidebarOpen(false);
    }, direction);
  }

  function openDocument(id: string) {
    const change = () => {
      if (!sessions.get(id)) void sessions.open(id);
    };
    go({ name: "chat" }, { documentId: id, change });
  }

  function openSavedChat(documentId: string, chatId: string) {
    const change = () => {
      const isOpen = sessions.get(documentId)?.conversationId === chatId;
      if (!isOpen) void sessions.open(documentId, chatId);
    };
    go({ name: "chat" }, { documentId, change, direction: "open" });
  }

  function newChat() {
    go({ name: "chat" }, { documentId: null, change: box.clear });
    box.focus();
  }

  /** Sends what is in the box as the first message of a new chat about a document. */
  function askIn({ id, built_in }: DocumentView) {
    const message = box.take(built_in);
    if (!message) return;
    const change = () => void sessions.ask(id, message.text, { order: message.order, fresh: true });
    go({ name: "chat" }, { documentId: id, change, direction: "open" });
  }

  function openDraft(id: string) {
    readDraftAhead(id);
    const from = page.name === "draft" ? page.from : page.name;
    go({ name: "draft", id, from }, { direction: "open" });
  }

  const toggleSidebar = (open: boolean) => startTransition(() => setSidebarOpen(open));
  const showSidebar = sidebarOpen ? null : () => toggleSidebar(true);

  return (
    <>
      <div className={`app${sidebarOpen ? "" : " app-wide"}`} inert={onboarding.open}>
        {sidebarOpen && (
          <>
            <ViewTransition default="none" enter="sidebar-in" exit="sidebar-out">
              <Sidebar
                page={page.name === "draft" ? "drafts" : page.name}
                selectedId={selectedId}
                onShow={(name) => go({ name })}
                onNewChat={newChat}
                onWriteLetter={() => {
                  go({ name: "chat" });
                  box.write("Write a letter ");
                }}
                onSelect={openDocument}
                onPointAt={(id) => {
                  if (!sessions.get(id)) readAhead(id);
                }}
                onClose={() => toggleSidebar(false)}
                onShowTour={onboarding.show}
              />
            </ViewTransition>
            <ViewTransition default="none" enter="fade-in" exit="fade-out">
              <div className="scrim" onClick={() => toggleSidebar(false)} />
            </ViewTransition>
          </>
        )}
        <main className="main">
          {isGuest && (
            <div className="topbar">
              <SidebarContext value={showSidebar}>
                <OpenSidebar />
              </SidebarContext>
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
          <SidebarContext value={isGuest ? null : showSidebar}>
            <div className="page">
              {/* The chat stays as it was behind the other pages: the place in it, what was typed. */}
              <Activity mode={page.name === "chat" ? "visible" : "hidden"}>
                <Screen key={selectedId ?? "new"}>
                  {!selectedId ? (
                    <Home
                      box={box}
                      onAsk={askIn}
                      onUploaded={(uploaded) => openDocument(uploaded.id)}
                      onOpenDocument={openDocument}
                      onOpenChat={openSavedChat}
                      onOpenDraft={openDraft}
                    />
                  ) : document.data ? (
                    <ChatWindow
                      document={document.data}
                      sessions={sessions}
                      box={box}
                      onOpenDraft={openDraft}
                    />
                  ) : (
                    <div className="chat">
                      <header className="chat-header">
                        <OpenSidebar />
                      </header>
                      {document.isError ? (
                        <div className="page-note" role="status">
                          <p>{describeError(document.error).message}</p>
                          <button type="button" className="button pill" onClick={() => void document.refetch()}>
                            Try again
                          </button>
                        </div>
                      ) : (
                        <LoadingPage label="Opening your chat…" />
                      )}
                    </div>
                  )}
                </Screen>
              </Activity>
              {page.name === "draft" ? (
                <Screen key={page.id}>
                  <DraftEditor id={page.id} onBack={() => go({ name: page.from }, { direction: "back" })} />
                </Screen>
              ) : page.name === "drafts" ? (
                <Screen key="drafts">
                  <DraftsPage onOpen={openDraft} onPointAt={readDraftAhead} onNew={newChat} />
                </Screen>
              ) : page.name === "documents" ? (
                <Screen key="documents">
                  <DocumentsPage
                    selectedId={selectedId}
                    onSelect={openDocument}
                    onUploaded={(uploaded) => openDocument(uploaded.id)}
                    onDeleted={(id) => {
                      if (id === selectedId) closeDocument();
                    }}
                  />
                </Screen>
              ) : page.name === "admin" && user?.is_admin ? (
                <Screen key="admin">
                  <AdminUsers />
                </Screen>
              ) : null}
            </div>
          </SidebarContext>
        </main>
      </div>
      {onboarding.open && <Onboarding name={user?.name ?? ""} onClose={onboarding.close} />}
    </>
  );
}
