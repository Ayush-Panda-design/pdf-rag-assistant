import { useState } from "react";
import type { RefObject } from "react";

import { useDocuments } from "../../api/documents";
import type { DocumentView, UploadResponse } from "../../api/types";
import { HeroArt } from "../../components/Illustrations";
import { Icon } from "../../components/Icon";
import type { IconName } from "../../components/Icon";
import { config } from "../../config";
import { useAuth } from "../auth/AuthContext";
import { readingStatus } from "../documents/readingStatus";
import { UploadPanel } from "../documents/UploadPanel";
import { Composer } from "./Composer";

interface Props {
  draft: string;
  setDraft: (text: string) => void;
  onUploaded: (document: UploadResponse) => void;
  onOpen: (id: string) => void;
  /** Starts a new chat about a rulebook. Its earlier chats stay in the list there. */
  onStart: (id: string) => void;
  inputRef: RefObject<HTMLTextAreaElement | null>;
}

const FEATURES: { icon: IconName; title: string; text: string }[] = [
  { icon: "chat", title: "Ask questions", text: "Plain answers from your document." },
  { icon: "pen", title: "Write a letter", text: "Drafted from the facts it contains." },
  { icon: "file", title: "See the sources", text: "Every answer shows its page." },
];

function statusText(document: DocumentView): string {
  if (document.status === "processing") return readingStatus(document);
  if (document.status === "failed") return "Couldn't be read";
  return document.page_count === null ? "Ready" : `${document.page_count} pages`;
}

/** Books that come with the app: nothing to upload, just ask. */
function Books({ books, onOpen }: { books: DocumentView[]; onOpen: (id: string) => void }) {
  return (
    <section className="recent" aria-label="Rulebooks">
      <h2 className="recent-title">Ask a rulebook, no upload needed</h2>
      <ul className="recent-list">
        {books.map((book) => (
          <li key={book.id}>
            <button type="button" className="recent-card" onClick={() => onOpen(book.id)}>
              <Icon name="file" />
              <span className="recent-name" title={book.filename}>
                {book.filename}
              </span>
              <span className="recent-meta">
                {book.status === "processing" ? "Being set up…" : `${book.page_count} pages`}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The last few documents, so a returning visitor can pick up where they stopped. */
function RecentDocuments({ documents, onOpen }: { documents: DocumentView[]; onOpen: (id: string) => void }) {
  return (
    <section className="recent" aria-label="Recent documents">
      <h2 className="recent-title">Pick up where you left off</h2>
      <ul className="recent-list">
        {documents.slice(0, 3).map((document) => (
          <li key={document.id}>
            <button type="button" className="recent-card" onClick={() => onOpen(document.id)}>
              <Icon name="file" />
              <span className="recent-name" title={document.filename}>
                {document.filename}
              </span>
              <span className="recent-meta">{statusText(document)}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Features() {
  return (
    <ul className="features" aria-label="What you can do">
      {FEATURES.map((feature) => (
        <li key={feature.title} className="feature">
          <Icon name={feature.icon} />
          <strong>{feature.title}</strong>
          <span>{feature.text}</span>
        </li>
      ))}
    </ul>
  );
}

/** A new chat with no document yet. Whatever is typed here is kept for the chat that follows. */
export function Home({ draft, setDraft, onUploaded, onOpen, onStart, inputRef }: Props) {
  const { isGuest, openSignIn } = useAuth();
  const [needsDocument, setNeedsDocument] = useState(false);
  const all = useDocuments(!isGuest).data ?? [];
  const books = all.filter((document) => document.built_in);
  const documents = all.filter((document) => !document.built_in);

  return (
    <section className="home" aria-label="New chat">
      <div className="home-body">
        <HeroArt />
        <p className="home-tagline">Evidrion · Every answer, backed by evidence</p>
        <h1>Chat with your PDF</h1>
        <p className="home-lead">
          Add a PDF, then ask questions or draft letters. Every answer comes only from your
          document.
        </p>
        <Composer
          value={draft}
          onChange={setDraft}
          onSubmit={() => (isGuest ? openSignIn() : setNeedsDocument(true))}
          disabled={false}
          placeholder="Add a PDF, then ask anything…"
          maxChars={config.maxMessageChars}
          inputRef={inputRef}
        />
        {needsDocument && (
          <p role="status" className="message message-info">
            {books.length > 0 ? "Choose a rulebook below or add a PDF" : "Add a PDF"} first, then send.
            Your message is kept.
          </p>
        )}
        {books.length > 0 && <Books books={books} onOpen={onStart} />}
        <UploadPanel
          withSample
          onUploaded={onUploaded}
          onBlocked={isGuest ? () => openSignIn() : undefined}
        />
        <p className="trust">
          <Icon name="lock" />
          Answers come only from your PDF · Only you and the site administrator can see your files and chats
        </p>
        {documents.length > 0 ? (
          <RecentDocuments documents={documents} onOpen={onOpen} />
        ) : (
          <Features />
        )}
      </div>
    </section>
  );
}
