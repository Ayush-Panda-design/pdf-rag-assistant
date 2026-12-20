import { useEffect, useRef, useState } from "react";

import { useSendMessage } from "../../api/chat";
import type { DocumentView } from "../../api/types";
import { config } from "../../config";
import { describeError } from "../../lib/errors";
import { DocumentBanner } from "../documents/DocumentBanner";
import { Composer } from "./Composer";
import { MessageView } from "./MessageView";
import { nextItemId } from "./useChatSessions";
import type { ChatSession, UpdateSession } from "./useChatSessions";

const EXAMPLES = [
  "Summarize the key points of this document",
  "Write a letter based on this document",
];

interface Props {
  document: DocumentView;
  session: ChatSession;
  update: UpdateSession;
}

export function ChatWindow({ document, session, update }: Props) {
  const send = useSendMessage();
  const [draft, setDraft] = useState("");
  const endRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const documentId = document.id;
  const ready = document.status === "ready";

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [session.items.length, send.isPending]);

  async function submit(message: string, echo: boolean) {
    if (echo) {
      update(documentId, (s) => ({
        ...s,
        items: [...s.items, { id: nextItemId(), role: "user", text: message }],
      }));
    }
    try {
      const response = await send.mutateAsync({
        document_id: documentId,
        message,
        conversation_id: session.conversationId,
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
          { id: nextItemId(), role: "error", error: describeError(error), retryText: message },
        ],
      }));
    }
  }

  function onSubmit() {
    const message = draft.trim();
    if (!message) return;
    setDraft("");
    void submit(message, true);
  }

  function onRetry(message: string, itemId: string) {
    update(documentId, (s) => ({ ...s, items: s.items.filter((item) => item.id !== itemId) }));
    void submit(message, false);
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
      : "Ask a question or request a letter…";

  return (
    <section className="chat" aria-label={`Chat about ${document.filename}`}>
      <header className="chat-header">
        <h1>{document.filename}</h1>
        {document.page_count !== null && <span className="hint">{document.page_count} pages</span>}
      </header>
      <DocumentBanner document={document} />

      <div className="messages" role="log" aria-label="Conversation" aria-live="polite">
        {ready && session.items.length === 0 && (
          <div className="empty">
            <h2>Ask about this document</h2>
            <p className="hint">
              Answers come only from the PDF, with the pages they were found on.
            </p>
            <div className="chips">
              {EXAMPLES.map((example) => (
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
            canRetry={!send.isPending}
            isLatest={index === session.items.length - 1}
          />
        ))}
        {send.isPending && (
          <div className="turn turn-assistant" role="status">
            <p className="bubble bubble-assistant typing">Working on it…</p>
          </div>
        )}
        <div ref={endRef} />
      </div>

      <Composer
        value={draft}
        onChange={setDraft}
        onSubmit={onSubmit}
        disabled={!ready || send.isPending}
        disabledReason={ready ? undefined : "Available once the document is ready"}
        placeholder={placeholder}
        maxChars={config.maxMessageChars}
        inputRef={inputRef}
      />
    </section>
  );
}
