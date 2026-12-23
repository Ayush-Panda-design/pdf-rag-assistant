import { useEffect, useRef, useState } from "react";
import type { RefObject } from "react";

import { useOpenChat, useSendMessage } from "../../api/chat";
import { useTopics } from "../../api/documents";
import type { AttachedOrder, ChatResponse, DocumentView } from "../../api/types";
import { Icon } from "../../components/Icon";
import { EmptyChatArt } from "../../components/Illustrations";
import { config } from "../../config";
import { describeError } from "../../lib/errors";
import { DocumentBanner } from "../documents/DocumentBanner";
import { ChatMenu } from "./ChatMenu";
import { Composer } from "./Composer";
import { MessageView } from "./MessageView";
import { Thinking } from "./Thinking";
import { nextItemId, sessionFromHistory } from "./useChatSessions";
import { useAttachedOrder } from "./useAttachedOrder";
import type { ChatSession, UpdateSession } from "./useChatSessions";

const EXAMPLES = [
  "Summarize the key points of this document",
  "Write a letter based on this document",
];

/** A whole book is too long to summarize in one answer. */
const BOOK_EXAMPLES = ["Prepare the reply to a court case"];
/** Sent when an order is attached without a word. */
const ORDER_ONLY = "Prepare the document this order needs";

interface Props {
  document: DocumentView;
  session: ChatSession;
  update: UpdateSession;
  draft: string;
  setDraft: (text: string) => void;
  inputRef: RefObject<HTMLTextAreaElement | null>;
  /** Opens the court-document drafts for this PDF, or one of them. */
  onDraft?: (draftId?: string) => void;
}

export function ChatWindow({ document, session, update, draft, setDraft, inputRef, onDraft }: Props) {
  const documentId = document.id;
  const send = useSendMessage();
  const endRef = useRef<HTMLDivElement>(null);
  // Messages already here when the chat is opened again appear at once; only later ones animate.
  const [earlier, setEarlier] = useState(() => new Set(session.items.map((item) => item.id)));
  const openChat = useOpenChat(documentId);
  // Counts the chats shown one after another, so each one fades in as a whole.
  const [shown, setShown] = useState(0);
  const ready = document.status === "ready";
  const attachment = useAttachedOrder();
  const topics = useTopics(documentId, ready).data?.topics ?? [];

  useEffect(() => {
    const end = endRef.current;
    // A new reply is read from its start, so a long letter must not open at its last line.
    const reply = send.isPending ? null : end?.previousElementSibling;
    if (reply) reply.scrollIntoView({ block: "start" });
    else end?.scrollIntoView({ block: "end" });
  }, [session.items.length, send.isPending]);

  async function submit(message: string, echo: boolean, order: AttachedOrder | null = null) {
    if (echo) {
      update(documentId, (s) => ({
        ...s,
        items: [...s.items, { id: nextItemId(), role: "user", text: message, order }],
      }));
    }
    try {
      const response = await send.mutateAsync({
        document_id: documentId,
        message,
        conversation_id: session.conversationId,
        ...(order ? { order_id: order.id } : {}),
      });
      update(documentId, (s) => ({
        conversationId: response.conversation_id,
        items: [...s.items, { id: nextItemId(), role: "assistant", response }],
      }));
    } catch (error) {
      update(documentId, (s) => ({
        ...s,
        items: [
          ...s.items,
          { id: nextItemId(), role: "error", error: describeError(error), retryText: message, retryOrder: order },
        ],
      }));
    }
  }

  function onSubmit() {
    const order = document.built_in ? attachment.order : null;
    const message = draft.trim() || (order ? ORDER_ONLY : "");
    if (!message) return;
    setDraft("");
    attachment.clear();
    void submit(message, true, order);
  }

  function onRetry(message: string, itemId: string) {
    const failed = session.items.find((item) => item.id === itemId);
    update(documentId, (s) => ({ ...s, items: s.items.filter((item) => item.id !== itemId) }));
    void submit(message, false, failed?.role === "error" ? failed.retryOrder : null);
  }

  function onLetterSaved(itemId: string, response: ChatResponse) {
    update(documentId, (s) => ({
      ...s,
      items: s.items.map((item) =>
        item.id === itemId && item.role === "assistant" ? { ...item, response } : item,
      ),
    }));
  }

  function show(next: ChatSession) {
    setEarlier(new Set(next.items.map((item) => item.id)));
    setShown((count) => count + 1);
    attachment.clear();
    update(documentId, () => next);
    inputRef.current?.focus();
  }

  function onChoose(option: string) {
    void submit(option, true);
  }

  const lastAssistant = [...session.items].reverse().find((item) => item.role === "assistant");
  const awaitingDetails =
    lastAssistant?.role === "assistant" && lastAssistant.response.kind === "letter_needs_info";
  const awaitingChoice =
    lastAssistant?.role === "assistant" && lastAssistant.response.kind === "clarification";
  const placeholder = awaitingDetails
    ? "Type the details asked for above…"
    : awaitingChoice
      ? "Pick an option above, or type your own answer…"
      : document.built_in
        ? "Ask about a rule, or say what letter you need. You can attach the court order…"
        : "Ask a question or request a letter…";

  return (
    <section className="chat" aria-label={`Chat about ${document.filename}`}>
      <header className="chat-header">
        <h1>{document.filename}</h1>
        {document.page_count !== null && <span className="hint">{document.page_count} pages</span>}
        {onDraft && ready && !document.built_in && (
          <button type="button" className="button pill chat-draft" onClick={() => onDraft()}>
            <Icon name="file" />
            Court documents
          </button>
        )}
        <div className="chat-actions">
          <ChatMenu
            documentId={documentId}
            currentId={session.conversationId}
            disabled={send.isPending || openChat.isPending}
            onOpen={(chatId) =>
              openChat.mutate(chatId, { onSuccess: (saved) => show(sessionFromHistory(saved)) })
            }
          />
          {session.items.length > 0 && (
            <button
              type="button"
              className="button pill"
              disabled={send.isPending}
              onClick={() => show({ conversationId: null, items: [] })}
            >
              <Icon name="plus" />
              Start a new chat
            </button>
          )}
        </div>
      </header>
      {openChat.isError && (
        <p role="alert" className="banner banner-error">
          {describeError(openChat.error).message}
        </p>
      )}
      <DocumentBanner document={document} />

      <div key={shown} className={`messages${shown ? " messages-swapped" : ""}`} role="log" aria-label="Conversation" aria-live="polite">
        {ready && session.items.length === 0 && (
          <div className="empty">
            <EmptyChatArt />
            <h2>Ask about this document</h2>
            <p className="hint">
              Answers come only from {document.built_in ? "this book" : "the PDF"}, with the pages they were found on.
            </p>
            <div className="chips">
              {topics.map((topic) => (
                <button
                  key={topic}
                  type="button"
                  className="chip chip-topic"
                  disabled={send.isPending}
                  onClick={() => onChoose(topic)}
                >
                  {topic}
                </button>
              ))}
              {(document.built_in ? BOOK_EXAMPLES : EXAMPLES).map((example) => (
                <button
                  key={example}
                  type="button"
                  className="chip"
                  onClick={() => {
                    setDraft(example);
                    inputRef.current?.focus();
                  }}
                >
                  {example}
                </button>
              ))}
            </div>
          </div>
        )}
        {session.items.map((item, index) => (
          <MessageView
            key={item.id}
            item={item}
            onRetry={onRetry}
            onChoose={onChoose}
            onOpenDraft={onDraft}
            onLetterSaved={onLetterSaved}
            canRetry={!send.isPending}
            isNew={!earlier.has(item.id)}
            isLatest={index === session.items.length - 1}
          />
        ))}
        {send.isPending && <Thinking />}
        <div ref={endRef} />
      </div>

      <Composer
        value={draft}
        onChange={setDraft}
        onSubmit={onSubmit}
        disabled={!ready || send.isPending}
        disabledReason={ready ? undefined : "Available once the document is ready"}
        busy={send.isPending}
        placeholder={placeholder}
        maxChars={config.maxMessageChars}
        inputRef={inputRef}
        attach={document.built_in ? attachment.props : undefined}
      />
    </section>
  );
}
