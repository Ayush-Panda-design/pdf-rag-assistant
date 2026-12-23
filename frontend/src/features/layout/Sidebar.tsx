import { useUsage } from "../../api/auth";
import { useDocuments } from "../../api/documents";
import type { DocumentView } from "../../api/types";
import { BrandMark, Icon } from "../../components/Icon";
import type { IconName } from "../../components/Icon";
import { LoadingLines } from "../../components/Loading";
import { useAuth } from "../auth/AuthContext";
import { UserMenu } from "../auth/UserMenu";
import { readingStatus } from "../documents/readingStatus";

export type PageName = "chat" | "drafts" | "documents" | "admin";

interface Props {
  page: PageName;
  selectedId: string | null;
  onShow: (page: PageName) => void;
  onNewChat: () => void;
  onWriteLetter: () => void;
  onSelect: (id: string) => void;
  /** The pointer or the keyboard is on a document, so it is likely to be opened next. */
  onPointAt: (id: string) => void;
  onClose: () => void;
  onShowTour: () => void;
}

function byOrigin(documents: DocumentView[], builtIn: boolean): DocumentView[] {
  return documents.filter((document) => document.built_in === builtIn);
}

/** Each document has its own chat, so the list of documents is also the list of chats. */
function DocumentLinks({
  page,
  selectedId,
  onSelect,
  onPointAt,
  builtIn,
}: Pick<Props, "page" | "selectedId" | "onSelect" | "onPointAt"> & { builtIn: boolean }) {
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
        const active = page === "chat" && document.id === selectedId;
        return (
          <li key={document.id}>
            <button
              type="button"
              className={`side-link${active ? " side-active" : ""}`}
              aria-current={active ? "page" : undefined}
              title={document.filename}
              onPointerEnter={() => onPointAt(document.id)}
              onFocus={() => onPointAt(document.id)}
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

/** One of the app's own pages. */
function PageLink({
  to,
  icon,
  label,
  count = 0,
  page,
  onShow,
}: { to: PageName; icon: IconName; label: string; count?: number } & Pick<Props, "page" | "onShow">) {
  const active = page === to;
  return (
    <button
      type="button"
      className={`side-item${active ? " side-active" : ""}`}
      aria-current={active ? "page" : undefined}
      onClick={() => onShow(to)}
    >
      <Icon name={icon} />
      {label}
      {count > 0 && <span className="side-count">{count}</span>}
    </button>
  );
}

export function Sidebar(props: Props) {
  const { user, isGuest, openSignIn } = useAuth();
  const documents = useDocuments(!isGuest).data ?? [];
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
        <button type="button" className="side-item" onClick={props.onWriteLetter}>
          <Icon name="pen" />
          Write a letter
        </button>
        <PageLink to="drafts" icon="drafts" label="Drafts" {...props} />
        <PageLink to="documents" icon="folder" label="Documents" count={documents.length} {...props} />
        {user?.is_admin && <PageLink to="admin" icon="people" label="Admin: users" {...props} />}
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
