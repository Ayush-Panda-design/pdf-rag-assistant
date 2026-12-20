import { useCallback, useState } from "react";

import type { ChatResponse } from "../../api/types";
import type { ErrorInfo } from "../../lib/errors";

export type ChatItem =
  | { id: string; role: "user"; text: string }
  | { id: string; role: "assistant"; response: ChatResponse }
  | { id: string; role: "error"; error: ErrorInfo; retryText: string };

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

/**
 * One conversation per document, kept in memory above the chat window so switching documents
 * and back keeps the messages. The server has no endpoint for reading history back yet, so a
 * page reload starts fresh.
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

  return { get, update };
}
