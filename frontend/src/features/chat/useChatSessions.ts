import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { savedChatQuery, useSendMessage } from "../../api/chat";
import type { AttachedOrder, ChatHistory, ChatResponse } from "../../api/types";
import { describeError } from "../../lib/errors";
import type { ErrorInfo } from "../../lib/errors";

export type ChatItem =
  | { id: string; role: "user"; text: string; order?: AttachedOrder | null }
  | { id: string; role: "assistant"; response: ChatResponse }
  | { id: string; role: "error"; error: ErrorInfo; retryText: string; retryOrder?: AttachedOrder | null };

export interface ChatSession {
  /** Tells this chat from one that takes its place later, where its late reply must not land. */
  key: string;
  /** The server's id of this chat; null before its first message. */
  conversationId: string | null;
  items: ChatItem[];
  /** "opening" while a saved chat is being read, "waiting" while a reply is on its way. */
  state: "opening" | "ready" | "waiting" | "failed";
  /** Why a saved chat could not be opened. */
  error?: ErrorInfo;
}

let counter = 0;
function nextId(): string {
  counter += 1;
  return `item-${counter}`;
}

const newChat = (): ChatSession => ({ key: nextId(), conversationId: null, items: [], state: "ready" });

function itemsOf(saved: ChatHistory): ChatItem[] {
  return saved.items.map((item): ChatItem =>
    item.role === "assistant" && item.response
      ? { id: nextId(), role: "assistant", response: item.response }
      : { id: nextId(), role: "user", text: item.text, order: item.order },
  );
}

/**
 * The open chat of each document, kept above the pages: moving between them loses nothing, and a
 * reply arrives also while another page is shown. The server keeps every chat; `open` reads one.
 */
export function useChatSessions() {
  const [sessions, setSessions] = useState<Record<string, ChatSession>>({});
  const send = useSendMessage();
  const queryClient = useQueryClient();

  function put(documentId: string, session: ChatSession) {
    setSessions((all) => ({ ...all, [documentId]: session }));
  }

  /** Changes a chat, unless another one has taken its place since. */
  function change(documentId: string, key: string, to: (session: ChatSession) => ChatSession) {
    setSessions((all) => {
      const session = all[documentId];
      return session?.key === key ? { ...all, [documentId]: to(session) } : all;
    });
  }

  async function deliver(documentId: string, chat: ChatSession, message: string, order: AttachedOrder | null) {
    let conversationId = chat.conversationId;
    let arrived: ChatItem;
    try {
      const response = await send({
        document_id: documentId,
        message,
        conversation_id: conversationId,
        ...(order ? { order_id: order.id } : {}),
      });
      conversationId = response.conversation_id;
      arrived = { id: nextId(), role: "assistant", response };
    } catch (error) {
      arrived = { id: nextId(), role: "error", error: describeError(error), retryText: message, retryOrder: order };
    }
    change(documentId, chat.key, (now) => ({
      ...now,
      conversationId,
      items: [...now.items, arrived],
      state: "ready",
    }));
  }

  return {
    /** The open chat of a document; undefined until it has been opened once. */
    get: (documentId: string): ChatSession | undefined => sessions[documentId],

    /** An empty chat in place of the open one, which stays in the list of saved chats. */
    start: (documentId: string) => put(documentId, newChat()),

    /** Reads a saved chat from the server; without an id, the one used last. */
    async open(documentId: string, chatId: string | null = null) {
      const chat: ChatSession = { ...newChat(), conversationId: chatId, state: "opening" };
      put(documentId, chat);
      const query = savedChatQuery(documentId, chatId);
      try {
        const saved = await queryClient.fetchQuery(query);
        const read = { conversationId: saved.conversation_id, items: itemsOf(saved), state: "ready" as const };
        change(documentId, chat.key, (now) => ({ ...now, ...read }));
      } catch (error) {
        change(documentId, chat.key, (now) => ({ ...now, state: "failed", error: describeError(error) }));
      }
      // It grows from here on, so what was read is never used a second time.
      queryClient.removeQueries({ queryKey: query.queryKey, exact: true });
    },

    /** Sends a message and shows it, then its reply. `fresh` starts a new chat with it. */
    async ask(documentId: string, message: string, { order = null as AttachedOrder | null, fresh = false } = {}) {
      const chat = (fresh ? undefined : sessions[documentId]) ?? newChat();
      const said: ChatItem = { id: nextId(), role: "user", text: message, order };
      put(documentId, { ...chat, items: [...chat.items, said], state: "waiting" });
      await deliver(documentId, chat, message, order);
    },

    /** Sends a message that failed once more. */
    async retry(documentId: string, itemId: string) {
      const chat = sessions[documentId];
      const failed = chat?.items.find((item) => item.id === itemId);
      if (!chat || failed?.role !== "error") return;
      put(documentId, { ...chat, items: chat.items.filter((item) => item !== failed), state: "waiting" });
      await deliver(documentId, chat, failed.retryText, failed.retryOrder ?? null);
    },

    /** Shows a letter as the officer has just saved it. */
    replaceReply(documentId: string, itemId: string, response: ChatResponse) {
      setSessions((all) => {
        const chat = all[documentId];
        if (!chat) return all;
        const items = chat.items.map((item) =>
          item.id === itemId && item.role === "assistant" ? { ...item, response } : item,
        );
        return { ...all, [documentId]: { ...chat, items } };
      });
    },
  };
}

export type ChatSessions = ReturnType<typeof useChatSessions>;
