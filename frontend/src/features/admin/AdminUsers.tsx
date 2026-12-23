import { useState } from "react";

import {
  useAdminAudit,
  useAdminConversation,
  useAdminDocument,
  useAdminUser,
  useAdminUsers,
} from "../../api/admin";
import { LoadingLines } from "../../components/Loading";
import { describeError } from "../../lib/errors";
import { OpenSidebar } from "../layout/PageHead";

type Page =
  | { name: "users" }
  | { name: "audit" }
  | { name: "user"; userId: string }
  | { name: "chat"; userId: string; id: string; title: string }
  | { name: "document"; userId: string; id: string; title: string };

function when(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString() : "Never";
}

function Failure({ error }: { error: unknown }) {
  return (
    <p className="page-note" role="alert">
      {describeError(error).message}
    </p>
  );
}

function Head({
  title,
  back,
  onBack,
}: {
  title: string;
  back?: string;
  onBack?: () => void;
}) {
  return (
    <header className="library-head">
      <h1>{title}</h1>
      {onBack && (
        <button type="button" className="button pill" onClick={onBack}>
          ← {back}
        </button>
      )}
    </header>
  );
}

function UsersTable({ go }: { go: (page: Page) => void }) {
  const { data, isPending, error, refetch } = useAdminUsers();
  if (isPending) return <LoadingLines label="Loading users…" lines={4} />;
  if (error) return <Failure error={error} />;
  return (
    <>
      <p className="hint">
        {data.signed_in_ever} of {data.total} accounts have signed in. Opening a
        user is recorded in the audit log.{" "}
        <button
          type="button"
          className="link-button"
          onClick={() => void refetch()}
        >
          Refresh
        </button>
      </p>
      <div className="admin-table-wrap">
        <table className="admin-table">
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Email</th>
              <th scope="col">Signs in with</th>
              <th scope="col">Documents</th>
              <th scope="col">Messages</th>
              <th scope="col">Letters</th>
              <th scope="col">Last active</th>
              <th scope="col">Last sign-in</th>
            </tr>
          </thead>
          <tbody>
            {data.users.map((user) => (
              <tr key={user.id}>
                <td>
                  <button
                    type="button"
                    className="link-button"
                    onClick={() => go({ name: "user", userId: user.id })}
                  >
                    {user.name || "—"}
                  </button>
                </td>
                <td>{user.email}</td>
                <td>{user.signs_in_with.join(", ")}</td>
                <td>{user.documents}</td>
                <td>{user.messages}</td>
                <td>{user.letters}</td>
                <td>{when(user.last_active_at)}</td>
                <td>{when(user.last_login_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function UserPage({
  userId,
  go,
}: {
  userId: string;
  go: (page: Page) => void;
}) {
  const { data, isPending, error } = useAdminUser(userId);
  if (isPending) return <LoadingLines label="Loading user…" lines={4} />;
  if (error) return <Failure error={error} />;
  const { user, documents, conversations } = data;
  return (
    <>
      <p className="hint">
        {user.email} · joined {when(user.created_at)} · last sign-in{" "}
        {when(user.last_login_at)}
      </p>
      <h2 className="admin-sub">Documents uploaded ({documents.length})</h2>
      <div className="admin-table-wrap">
        <table className="admin-table">
          <thead>
            <tr>
              <th scope="col">File</th>
              <th scope="col">Pages</th>
              <th scope="col">Status</th>
              <th scope="col">Uploaded</th>
            </tr>
          </thead>
          <tbody>
            {documents.map((document) => (
              <tr key={document.id}>
                <td>
                  <button
                    type="button"
                    className="link-button"
                    onClick={() =>
                      go({
                        name: "document",
                        userId,
                        id: document.id,
                        title: document.filename,
                      })
                    }
                  >
                    {document.filename}
                  </button>
                </td>
                <td>{document.page_count ?? "—"}</td>
                <td>{document.status}</td>
                <td>{when(document.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h2 className="admin-sub">Chats ({conversations.length})</h2>
      <div className="admin-table-wrap">
        <table className="admin-table">
          <thead>
            <tr>
              <th scope="col">About document</th>
              <th scope="col">Messages</th>
              <th scope="col">Started</th>
            </tr>
          </thead>
          <tbody>
            {conversations.map((conversation) => (
              <tr key={conversation.id}>
                <td>
                  <button
                    type="button"
                    className="link-button"
                    onClick={() =>
                      go({
                        name: "chat",
                        userId,
                        id: conversation.id,
                        title: conversation.document_filename,
                      })
                    }
                  >
                    {conversation.document_filename}
                  </button>
                </td>
                <td>{conversation.messages}</td>
                <td>{when(conversation.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function ChatPage({ userId, id }: { userId: string; id: string }) {
  const { data, isPending, error } = useAdminConversation(userId, id);
  if (isPending) return <LoadingLines label="Loading chat…" lines={4} />;
  if (error) return <Failure error={error} />;
  return (
    <ol className="admin-chat">
      {data.messages.map((message) => (
        <li key={message.id} className={`admin-msg admin-msg-${message.role}`}>
          <div className="admin-msg-meta">
            {message.role === "user" ? "User" : "Assistant"}
            {message.kind && message.kind !== "answer"
              ? ` · ${message.kind}`
              : ""}{" "}
            · {when(message.created_at)}
          </div>
          <p className="admin-msg-text">{message.content}</p>
          {message.citations && message.citations.length > 0 && (
            <div className="admin-msg-meta">
              Sources:{" "}
              {message.citations
                .map((c) =>
                  c.page_start === c.page_end
                    ? `page ${c.page_start}`
                    : `pages ${c.page_start}–${c.page_end}`,
                )
                .join(", ")}
            </div>
          )}
        </li>
      ))}
    </ol>
  );
}

function DocumentPage({ userId, id }: { userId: string; id: string }) {
  const { data, isPending, error } = useAdminDocument(userId, id);
  if (isPending) return <LoadingLines label="Loading document…" lines={4} />;
  if (error) return <Failure error={error} />;
  return (
    <>
      <p className="hint">
        {data.document.page_count ?? "?"} pages · {data.document.status} ·
        uploaded {when(data.document.created_at)}
      </p>
      {data.chunks.map((chunk) => (
        <section key={chunk.chunk_index} className="admin-chunk">
          <div className="admin-msg-meta">
            {chunk.page_start === chunk.page_end
              ? `Page ${chunk.page_start}`
              : `Pages ${chunk.page_start}–${chunk.page_end}`}
            {chunk.section ? ` · ${chunk.section}` : ""}
          </div>
          <p className="admin-msg-text">{chunk.text}</p>
        </section>
      ))}
    </>
  );
}

function AuditPage() {
  const { data, isPending, error } = useAdminAudit();
  if (isPending) return <LoadingLines label="Loading audit log…" lines={4} />;
  if (error) return <Failure error={error} />;
  if (data.length === 0)
    return <p className="hint">Nothing has been opened yet.</p>;
  return (
    <div className="admin-table-wrap">
      <table className="admin-table">
        <thead>
          <tr>
            <th scope="col">When</th>
            <th scope="col">Admin</th>
            <th scope="col">Opened</th>
            <th scope="col">User id</th>
          </tr>
        </thead>
        <tbody>
          {data.map((entry, index) => (
            <tr key={index}>
              <td>{when(entry.created_at)}</td>
              <td>{entry.admin_email}</td>
              <td>{entry.action.replace("view_", "")}</td>
              <td>{entry.target_user_id}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Admin dashboard: who has an account, and what they uploaded and chatted. Read-only. */
export function AdminUsers() {
  const [page, setPage] = useState<Page>({ name: "users" });
  const users = () => setPage({ name: "users" });

  return (
    <section className="library" aria-labelledby="admin-title">
      <header className="library-head">
        <OpenSidebar />
        <h1 id="admin-title">Admin</h1>
        <div className="admin-tabs">
          <button type="button" className="button pill" onClick={users}>
            Users
          </button>
          <button
            type="button"
            className="button pill"
            onClick={() => setPage({ name: "audit" })}
          >
            Audit log
          </button>
        </div>
      </header>
      {page.name === "users" && <UsersTable go={setPage} />}
      {page.name === "audit" && <AuditPage />}
      {page.name === "user" && (
        <>
          <Head title="User" back="All users" onBack={users} />
          <UserPage userId={page.userId} go={setPage} />
        </>
      )}
      {page.name === "chat" && (
        <>
          <Head
            title={`Chat: ${page.title}`}
            back="User"
            onBack={() => setPage({ name: "user", userId: page.userId })}
          />
          <ChatPage userId={page.userId} id={page.id} />
        </>
      )}
      {page.name === "document" && (
        <>
          <Head
            title={page.title}
            back="User"
            onBack={() => setPage({ name: "user", userId: page.userId })}
          />
          <DocumentPage userId={page.userId} id={page.id} />
        </>
      )}
    </section>
  );
}
