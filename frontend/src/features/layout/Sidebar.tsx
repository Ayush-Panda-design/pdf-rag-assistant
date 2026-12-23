import { useUsage } from "../../api/auth";
import { useDocuments } from "../../api/documents";
import type { DocumentView } from "../../api/types";
import { BrandMark, Icon } from "../../components/Icon";
import { LoadingLines } from "../../components/Loading";
import { useAuth } from "../auth/AuthContext";
import { UserMenu } from "../auth/UserMenu";
import { readingStatus } from "../documents/readingStatus";

export type View = "chat" | "documents" | "admin";

interface Props {
  view: View;
  selectedId: string | null;
  onNewChat: () => void;
  onShowDocuments: () => void;
  onShowAdmin: () => void;
  onWriteLetter: () => void;
  onSelect: (id: string) => void;
  onClose: () => void;
  onShowTour: () => void;
}

function byOrigin(documents: DocumentView[], builtIn: boolean): DocumentView[] {
  return documents.filter((document) => document.built_in === builtIn);
}

/** Each document has its own chat, so the list of documents is also the list of chats. */
function DocumentLinks({
  view,
  selectedId,
  onSelect,
  builtIn,
}: Pick<Props, "view" | "selectedId" | "onSelect"> & { builtIn: boolean }) {
  const { isGuest } = useAuth();
  const { data, isError } = useDocuments(!isGuest);

  if (isGuest) return <p className="side-hint">Log in to upload PDFs and find them here.</p>;
  if (isError) return <p className="side-hint">Couldn't load your documents.</p>;
  if (!data) return <LoadingLines label="Loading documents…" lines={3} />;
  const documents = byOrigin(data, builtIn);
  if (documents.length === 0) return <p className="side-hint">No documents yet.</p>;
  return (
    <ul className="side-list">
      {documents.map((document) => {
        const active = view === "chat" && document.id === selectedId;
        return (
          <li key={document.id}>
            <button
              type="button"
              className={`side-link${active ? " side-active" : ""}`}
              aria-current={active ? "page" : undefined}
              title={document.filename}
              onClick={() => onSelect(document.id)}
            >
              <span className="side-link-text">{document.filename}</span>
              {document.status !== "ready" && (
                <span className="side-status">
                  {document.status === "processing" ? readingStatus(document) : "Failed"}
                </span>
              )}
            </button>
          </li>
        );
      })}
    </ul>
  );
}

/** How many messages are left today, so the limit is never a surprise. */
function UsageNote() {
  const { data } = useUsage(true);
  if (!data) return null;
  const { used, limit } = data.chat_per_day;
  const left = Math.max(0, limit - used);
  const low = left <= limit * 0.1;
  return (
    <div className="usage-note">
      <span className={low ? "usage-low" : undefined}>
        {left} of {limit} messages left today
      </span>
      <div className="usage-bar" aria-hidden="true">
        <div className={`usage-fill${low ? " is-low" : ""}`} style={{ width: `${(left / limit) * 100}%` }} />
      </div>
    </div>
  );
}

export function Sidebar(props: Props) {
  const { user, isGuest, openSignIn } = useAuth();
  const documents = useDocuments(!isGuest).data ?? [];
  const count = documents.length;
  const hasBooks = byOrigin(documents, true).length > 0;

  return (
    <aside className="sidebar" aria-label="Sidebar">
      <div className="brand">
        <BrandMark />
        <span className="brand-name">Evidrion</span>
        <button
          type="button"
          className="icon-button"
          aria-label="Close sidebar"
          onClick={props.onClose}
        >
          <Icon name="panel" />
        </button>
      </div>

      <button type="button" className="new-chat" onClick={props.onNewChat}>
        <Icon name="plus" />
        New chat
      </button>

      <nav className="side-nav" aria-label="Main">
        <button
          type="button"
          className={`side-item${props.view === "documents" ? " side-active" : ""}`}
          aria-current={props.view === "documents" ? "page" : undefined}
          onClick={props.onShowDocuments}
        >
          <Icon name="folder" />
          Documents
          {count > 0 && <span className="side-count">{count}</span>}
        </button>
        <button type="button" className="side-item" onClick={props.onWriteLetter}>
          <Icon name="pen" />
          Write a letter
        </button>
        {user?.is_admin && (
          <button
            type="button"
            className={`side-item${props.view === "admin" ? " side-active" : ""}`}
            aria-current={props.view === "admin" ? "page" : undefined}
            onClick={props.onShowAdmin}
          >
            <Icon name="folder" />
            Admin: users
          </button>
        )}
      </nav>

      {hasBooks && (
        <nav className="side-section side-books" aria-labelledby="books-title">
          <h2 id="books-title" className="side-title">
            Rulebooks
          </h2>
          <DocumentLinks {...props} builtIn />
        </nav>
      )}

      <nav className="side-section" aria-labelledby="documents-title">
        <h2 id="documents-title" className="side-title">
          Your documents
        </h2>
        <DocumentLinks {...props} builtIn={false} />
      </nav>

      {!isGuest && <UsageNote />}

      {isGuest ? (
        <div className="guest-card">
          <p>Your PDFs and chats are visible only to you and the site administrator.</p>
          <button type="button" className="guest-login" onClick={() => openSignIn("login")}>
            Log in
          </button>
        </div>
      ) : (
        <UserMenu onShowTour={props.onShowTour} />
      )}
    </aside>
  );
}
