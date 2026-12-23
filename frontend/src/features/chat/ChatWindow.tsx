import { useLayoutEffect, useRef, useState } from "react";
import type { ReactNode } from "react";

import { useReadAhead } from "../../api/chat";
import { useTopics } from "../../api/documents";
import type { ChatResponse, DocumentView } from "../../api/types";
import { Icon } from "../../components/Icon";
import { LoadingChat } from "../../components/Loading";
import { config } from "../../config";
import { DocumentBanner } from "../documents/DocumentBanner";
import { OpenSidebar } from "../layout/PageHead";
import { ChatMenu } from "./ChatMenu";
import { Composer } from "./Composer";
import { MessageView } from "./MessageView";
import { Thinking } from "./Thinking";
import type { ChatSession, ChatSessions } from "./useChatSessions";
import type { MessageBox } from "./useMessageBox";

const EXAMPLES = [
  "Summarize the key points of this document",
  "Write a letter based on this document",
  "Prepare the document this order needs",
];

/** A whole book is too long to summarize in one answer. */
const BOOK_EXAMPLES = ["Prepare the reply to a court case"];

interface MessagesProps {
  session: ChatSession;
  document: DocumentView;
  /** Shown while nothing has been said yet. */
  children: ReactNode;
  onRetry: (itemId: string) => void;
  onChoose: (option: string) => void;
  onOpenDraft: (id: string) => void;
  onLetterSaved: (itemId: string, response: ChatResponse) => void;
}

function Messages({ session, document, children, onRetry, onChoose, onOpenDraft, onLetterSaved }: MessagesProps) {
  const { items } = session;
  const waiting = session.state === "waiting";
  const end = useRef<HTMLDivElement>(null);
  const place = useRef("");
  // What is here when the chat is shown, or shown again, appears at once; only later ones move.
  const [earlier, setEarlier] = useState(() => new Set(items.map((item) => item.id)));

  useLayoutEffect(() => setEarlier(new Set(items.map((item) => item.id))), []);

  useLayoutEffect(() => {
    const now = `${items.length} ${waiting}`;
    if (place.current === now) return; // back from another page: stay where the reader was
    place.current = now;
    // A new reply is read from its start, so a long letter must not open at its last line.
    const reply = waiting ? null : end.current?.previousElementSibling;
    if (reply) reply.scrollIntoView({ block: "start" });
    else end.current?.scrollIntoView({ block: "end" });
  }, [items.length, waiting]);

  return (
    <div className="messages" role="log" aria-label="Conversation" aria-live="polite">
      {items.length === 0 && children}
      {items.map((item, index) => (
        <MessageView
          key={item.id}
          item={item}
          onRetry={onRetry}
          onChoose={onChoose}
          onOpenDraft={onOpenDraft}
          onLetterSaved={onLetterSaved}
          canReply={!waiting}
          isNew={!earlier.has(item.id)}
          isLatest={index === items.length - 1}
        />
      ))}
      {waiting && <Thinking source={document.built_in ? "the manual" : "your document"} />}
      <div ref={end} />
    </div>
  );
}

/** What can be asked, for a chat that has not started. */
function Starters({ document, box, onAsk }: { document: DocumentView; box: MessageBox; onAsk: (text: string) => void }) {
  const topics = useTopics(document.id, true).data?.topics ?? [];
  return (
    <div className="empty">
      <h2>Ask about this document</h2>
      <p className="hint">
        Answers come only from {document.built_in ? "this book" : "the PDF"}, with the pages they were found on.
      </p>
      <div className="chips">
        {topics.map((topic) => (
          <button key={topic} type="button" className="chip chip-topic" onClick={() => onAsk(topic)}>
            {topic}
          </button>
        ))}
        {(document.built_in ? BOOK_EXAMPLES : EXAMPLES).map((example) => (
          <button key={example} type="button" className="chip" onClick={() => box.write(example)}>
            {example}
          </button>
        ))}
      </div>
    </div>
  );
}

function placeholderFor(document: DocumentView, session: ChatSession | undefined): string {
  const last = session?.items.at(-1);
  const kind = last?.role === "assistant" ? last.response.kind : null;
  if (kind === "letter_needs_info") return "Type the details asked for above…";
  if (kind === "clarification") return "Pick an option above, or type your own answer…";
  return document.built_in
    ? "Ask about a rule, or say what letter you need…"
    : "Ask a question or request a letter…";
}

interface Props {
  document: DocumentView;
  sessions: ChatSessions;
  box: MessageBox;
  /** Opens a court document that a reply has prepared. */
  onOpenDraft: (id: string) => void;
}

/** The chat about one document. What is said in it is kept in `sessions`, above the pages. */
export function ChatWindow({ document, sessions, box, onOpenDraft }: Props) {
  const { id } = document;
  const session = sessions.get(id);
  const readAhead = useReadAhead();
  const ready = document.status === "ready";
  const waiting = session?.state === "waiting";
  const opened = session?.state === "ready" || waiting;
  // The chat that was already read when the page opened comes in with the page. Another one that
  // takes its place later fades in by itself.
  const [first] = useState(opened ? session.key : null);

  const ask = (text: string) => void sessions.ask(id, text);

  function submit() {
    const message = box.take(document.built_in);
    if (message) void sessions.ask(id, message.text, { order: message.order });
  }

  return (
    <section className="chat" aria-label={`Chat about ${document.filename}`}>
      <header className="chat-header">
        <OpenSidebar />
        <h1 title={document.filename}>{document.filename}</h1>
        {document.page_count !== null && <span className="hint">{document.page_count} pages</span>}
        <div className="chat-actions">
          <ChatMenu
            documentId={id}
            currentId={session?.conversationId ?? null}
            disabled={waiting}
            onOpen={(chatId) => void sessions.open(id, chatId)}
            onPointAt={(chatId) => readAhead(id, chatId)}
          />
          {opened && session.items.length > 0 && (
            <button
              type="button"
              className="button pill"
              disabled={waiting}
              onClick={() => {
                sessions.start(id);
                box.focus();
              }}
            >
              <Icon name="plus" />
              <span>Start a new chat</span>
            </button>
          )}
        </div>
      </header>
      <DocumentBanner document={document} />

      {session?.state === "failed" ? (
        <div className="page-note" role="status">
          <p>{session.error?.message}</p>
          <button
            type="button"
            className="button pill"
            onClick={() => void sessions.open(id, session.conversationId)}
          >
            Try again
          </button>
        </div>
      ) : (
        <>
          {opened ? (
            <div key={session.key} className={`chat-body${session.key === first ? "" : " fade-in"}`}>
              <Messages
                session={session}
                document={document}
                onRetry={(itemId) => void sessions.retry(id, itemId)}
                onChoose={ask}
                onOpenDraft={onOpenDraft}
                onLetterSaved={(itemId, response) => sessions.replaceReply(id, itemId, response)}
              >
                {ready && <Starters document={document} box={box} onAsk={ask} />}
              </Messages>
            </div>
          ) : (
            <div className="chat-body">
              <LoadingChat />
            </div>
          )}
          <Composer
            value={box.text}
            onChange={box.setText}
            onSubmit={submit}
            disabled={!ready}
            disabledReason="Available once the document is ready"
            busy={waiting}
            hold={!opened}
            placeholder={placeholderFor(document, session)}
            maxChars={config.maxMessageChars}
            inputRef={box.inputRef}
            attach={document.built_in ? box.attachment.props : undefined}
          />
        </>
      )}
    </section>
  );
}
