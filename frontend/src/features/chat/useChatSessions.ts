import { useCallback, useState } from "react";

import type { AttachedOrder, ChatHistory, ChatResponse } from "../../api/types";
import type { ErrorInfo } from "../../lib/errors";

export type ChatItem =
  | { id: string; role: "user"; text: string; order?: AttachedOrder | null }
  | { id: string; role: "assistant"; response: ChatResponse }
  | { id: string; role: "error"; error: ErrorInfo; retryText: string; retryOrder?: AttachedOrder | null };

export interface ChatSession {
  conversationId: string | null;
  items: ChatItem[];
}

export type UpdateSession = (documentId: string, change: (session: ChatSession) => ChatSession) => void;

const EMPTY: ChatSession = { conversationId: null, items: [] };

let counter = 0;
export function nextItemId(): string {
  counter += 1;
  return `item-${counter}`;
}

/** A saved chat from the server, ready to show and to carry on from. */
export function sessionFromHistory(history: ChatHistory): ChatSession {
  return {
    conversationId: history.conversation_id,
    items: history.items.map((item): ChatItem =>
      item.role === "assistant" && item.response
        ? { id: nextItemId(), role: "assistant", response: item.response }
        : { id: nextItemId(), role: "user", text: item.text, order: item.order },
    ),
  };
}

/**
 * One conversation per document, kept in memory above the chat window so switching documents
 * and back keeps the messages. The server keeps every chat; a document's saved chat is loaded
 * into here the first time it is opened (after a reload, or signing in again).
 */
export function useChatSessions() {
  const [sessions, setSessions] = useState<Record<string, ChatSession>>({});

  const get = useCallback((documentId: string) => sessions[documentId] ?? EMPTY, [sessions]);

  const update = useCallback<UpdateSession>((documentId, change) => {
    setSessions((previous) => ({
      ...previous,
      [documentId]: change(previous[documentId] ?? EMPTY),
    }));
  }, []);

  const has = useCallback((documentId: string) => documentId in sessions, [sessions]);

  /** Shows a saved chat, unless something has already been said here in the meantime. */
  const hydrate = useCallback((documentId: string, session: ChatSession) => {
    setSessions((previous) => (documentId in previous ? previous : { ...previous, [documentId]: session }));
  }, []);

  return { get, has, hydrate, update };
}
