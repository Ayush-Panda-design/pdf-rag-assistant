import { useState } from "react";

import { useChats, useReadAhead } from "../../api/chat";
import { useDocuments } from "../../api/documents";
import { useDrafts, useReadDraftAhead } from "../../api/drafts";
import type { DocumentView, UploadResponse } from "../../api/types";
import { Icon } from "../../components/Icon";
import type { IconName } from "../../components/Icon";
import { config } from "../../config";
import { when } from "../../lib/when";
import { useAuth } from "../auth/AuthContext";
import { readingStatus } from "../documents/readingStatus";
import { UploadPanel } from "../documents/UploadPanel";
import { draftStatus } from "../drafting/draftStatus";
import { OpenSidebar } from "../layout/PageHead";
import { Composer } from "./Composer";
import type { MessageBox } from "./useMessageBox";

interface Props {
  box: MessageBox;
  /** Sends the message in the box as a new chat about this document. */
  onAsk: (document: DocumentView) => void;
  onUploaded: (document: UploadResponse) => void;
  onOpenDocument: (id: string) => void;
  onOpenChat: (documentId: string, chatId: string) => void;
  onOpenDraft: (id: string) => void;
}

/** Something from an earlier visit to go on with. */
interface Earlier {
  key: string;
  icon: IconName;
  name: string;
  about: string;
  at: string;
  open: () => void;
  readAhead: () => void;
}

const MAX_EARLIER = 5;

function documentStatus(document: DocumentView): string {
  if (document.status === "processing") return readingStatus(document);
  if (document.status === "failed") return "Couldn't be read";
  return `${document.page_count ?? 0} pages`;
}

function useEarlier(
  book: DocumentView | undefined,
  documents: DocumentView[],
  { onOpenDocument, onOpenChat, onOpenDraft }: Pick<Props, "onOpenDocument" | "onOpenChat" | "onOpenDraft">,
): Earlier[] {
  const { isGuest } = useAuth();
  const chats = useChats(book?.id ?? null).data ?? [];
  const drafts = useDrafts(!isGuest).data ?? [];
  const readAhead = useReadAhead();
  const readDraftAhead = useReadDraftAhead();
  const all: Earlier[] = [
    ...drafts.map((draft) => ({
      key: draft.id,
      icon: "file" as const,
      name: draft.title,
      about: draftStatus(draft),
      at: draft.updated_at,
      open: () => onOpenDraft(draft.id),
      readAhead: () => readDraftAhead(draft.id),
    })),
    ...(book ? chats : []).map((chat) => ({
      key: chat.id,
      icon: "chat" as const,
      name: chat.title,
      about: "Chat",
      at: chat.last_message_at,
      open: () => onOpenChat(book?.id ?? "", chat.id),
      readAhead: () => readAhead(book?.id ?? "", chat.id),
    })),
    ...documents.map((document) => ({
      key: document.id,
      icon: "folder" as const,
      name: document.filename,
      about: documentStatus(document),
      at: document.created_at,
      open: () => onOpenDocument(document.id),
      readAhead: () => readAhead(document.id),
    })),
  ];
  return all.sort((a, b) => Date.parse(b.at) - Date.parse(a.at)).slice(0, MAX_EARLIER);
}

/** Where the answers come from, or what is missing before a message can be sent. */
function sourceLine(book: DocumentView | undefined, isGuest: boolean, isLoading: boolean): string {
  if (isGuest) return "Log in to ask. You can look around first.";
  if (book?.status === "ready") return `Answers come only from ${book.filename} (${book.page_count} pages).`;
  if (book) return `${book.filename} is being prepared. This happens once and takes a minute or two.`;
  return isLoading ? "" : "Add a PDF to begin. Answers come only from it.";
}

/** A new chat. With a rule book in the app the first message goes straight to it. */
export function Home(props: Props) {
  const { box, onAsk, onUploaded } = props;
  const { isGuest, openSignIn } = useAuth();
  const [needsDocument, setNeedsDocument] = useState(false);
  const list = useDocuments(!isGuest);
  const all = list.data ?? [];
  const books = all.filter((document) => document.built_in);
  const book = books.find((document) => document.status === "ready") ?? books[0];
  const earlier = useEarlier(book, all.filter((document) => !document.built_in), props);
  const hasTasks = isGuest || book !== undefined;

  function submit() {
    if (isGuest) openSignIn();
    else if (book) onAsk(book);
    else setNeedsDocument(true);
  }

  const tasks: { icon: IconName; title: string; example: string; start: (example: string) => void }[] = [
    {
      icon: "search",
      title: "Find a rule",
      example: "What leave can a teacher of an aided college take for maternity?",
      start: (example) => box.write(example, { example: true }),
    },
    {
      icon: "pen",
      title: "Write a letter",
      example: "Write a show cause notice to a teacher who has been absent for 30 days",
      start: (example) => box.write(example, { example: true }),
    },
    {
      icon: "court",
      title: "Answer a court order",
      example: "Attach the order and the reply is prepared in the department's format",
      start: () => (isGuest ? openSignIn() : box.attachment.choose()),
    },
  ];

  return (
    <section className="home" aria-label="New chat">
      <OpenSidebar />
      <div className="home-body">
        <h1>What do you need today?</h1>
        <p className="home-lead">
          Ask in your own words. Every answer and letter shows the page it comes from.
        </p>
        <Composer
          value={box.text}
          onChange={box.setText}
          onSubmit={submit}
          disabled={false}
          hold={list.isLoading || book?.status === "processing"}
          placeholder={hasTasks ? "Ask about a rule, or say what letter you need…" : "Add a PDF, then ask anything…"}
          maxChars={config.maxMessageChars}
          inputRef={box.inputRef}
          attach={book?.status === "ready" ? box.attachment.props : undefined}
        />
        <p className="home-source">{sourceLine(book, isGuest, list.isLoading)}</p>
        {needsDocument && !book && (
          <p role="status" className="message message-info">
            Add a PDF first, then send. Your message is kept.
          </p>
        )}

        {hasTasks && (
          <ul className="tasks" aria-label="What you can do">
            {tasks.map(({ icon, title, example, start }) => (
              <li key={title}>
                <button type="button" className="task" onClick={() => start(example)}>
                  <Icon name={icon} />
                  <strong>{title}</strong>
                  <span>{example}</span>
                </button>
              </li>
            ))}
          </ul>
        )}

        {earlier.length > 0 && (
          <section className="home-part" aria-labelledby="earlier-title">
            <h2 id="earlier-title">Continue</h2>
            <ul className="rows">
              {earlier.map((item) => (
                <li key={item.key} className="row">
                  <button
                    type="button"
                    className="row-open"
                    onPointerEnter={item.readAhead}
                    onFocus={item.readAhead}
                    onClick={item.open}
                  >
                    <Icon name={item.icon} />
                    <span className="row-name" title={item.name}>
                      {item.name}
                    </span>
                    <span className="row-about">{item.about}</span>
                    <span className="row-when">{when(item.at)}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}

        <section className="home-part" aria-labelledby="own-title">
          <h2 id="own-title">Ask about your own PDF</h2>
          <UploadPanel withSample onUploaded={onUploaded} onBlocked={isGuest ? () => openSignIn() : undefined} />
          <p className="hint">Only you and the site administrator can see your files and chats.</p>
        </section>
      </div>
    </section>
  );
}
