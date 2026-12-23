import { MutationObserver, queryOptions, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import { authKeys } from "./auth";
import { documentQuery } from "./documents";
import { draftKeys, draftQuery } from "./drafts";
import { ApiError, download, patchJson, postJson, request } from "./client";
import type {
  ChatHistory,
  ChatListItem,
  ChatRequest,
  ChatResponse,
  UpdateLetterRequest,
} from "./types";

/** e.g. "Asia/Kolkata"; undefined if the browser will not say. */
function browserTimeZone(): string | undefined {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || undefined;
  } catch {
    return undefined;
  }
}

/** Downloads a finished letter as a Word file. */
export function downloadLetter(messageId: string): Promise<void> {
  return download(`/chat/messages/${messageId}/letter.docx`, "Letter.docx");
}

/** Saves the officer's own changes to a finished letter. 409 if another window saved first. */
export function saveLetter(messageId: string, body: UpdateLetterRequest): Promise<ChatResponse> {
  return patchJson<ChatResponse>(`/chat/messages/${messageId}/letter`, body);
}

/** One saved chat about a document; without an id, the one used last. */
export function savedChatQuery(documentId: string, chatId: string | null) {
  const which = chatId ? `&conversation_id=${chatId}` : "";
  return queryOptions({
    queryKey: ["chat-history", documentId, chatId] as const,
    staleTime: 60_000, // read ahead, it is used if it is opened soon
    gcTime: 60_000,
    queryFn: () => request<ChatHistory>(`/chat/history?document_id=${documentId}${which}`),
  });
}

/** Starts reading a chat that is about to be opened, while the pointer is still on its way. */
export function useReadAhead() {
  const queryClient = useQueryClient();
  return useCallback(
    (documentId: string, chatId: string | null = null) => {
      void queryClient.prefetchQuery(savedChatQuery(documentId, chatId));
      if (!chatId) void queryClient.prefetchQuery({ ...documentQuery(documentId), staleTime: 60_000 });
    },
    [queryClient],
  );
}

const chatListKey = (documentId: string) => ["chats", documentId] as const;

/** Every saved chat about a document, the one used last first. */
export function useChats(documentId: string | null) {
  return useQuery({
    queryKey: chatListKey(documentId ?? ""),
    enabled: documentId !== null,
    queryFn: () => request<ChatListItem[]>(`/chat/conversations?document_id=${documentId}`),
  });
}

// A dropped connection is resent once (a server that is down should be reported quickly); a
// copy still being answered is waited for a few times.
const MAX_NETWORK_RESENDS = 1;
const MAX_IN_PROGRESS_WAITS = 5;

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

interface SendOptions {
  sleep?: (ms: number) => Promise<void>;
  newKey?: () => string;
}

/**
 * Send one chat message. The message gets one Idempotency-Key, and if the connection drops (or
 * the server says the first copy is still being answered) it is sent again with the same key, so
 * the server answers it once: no second AI call, no second charge against the daily limit.
 */
export async function sendChat(
  body: ChatRequest,
  { sleep = wait, newKey = () => crypto.randomUUID() }: SendOptions = {},
): Promise<ChatResponse> {
  const key = newKey();
  let networkResends = 0;
  let waits = 0;
  for (;;) {
    try {
      return await postJson<ChatResponse>("/chat", body, { "Idempotency-Key": key });
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (error.code === "NETWORK_ERROR" && networkResends < MAX_NETWORK_RESENDS) {
        networkResends += 1;
        await sleep(1000);
      } else if (error.code === "REQUEST_IN_PROGRESS" && waits < MAX_IN_PROGRESS_WAITS) {
        waits += 1;
        await sleep(Math.min(10, error.retryAfterSeconds ?? 2) * 1000);
      } else {
        throw error;
      }
    }
  }
}

/**
 * Sends one message. The chat keeps track of it (useChatSessions), so nothing here redraws the
 * page: that would cut short its movement when a message opens a chat.
 */
export function useSendMessage(): (body: ChatRequest) => Promise<ChatResponse> {
  const queryClient = useQueryClient();
  return useCallback(
    (body) =>
      new MutationObserver(queryClient, {
        mutationFn: (sent: ChatRequest) => sendChat({ ...sent, timezone: browserTimeZone() }),
        onSuccess: (response: ChatResponse, sent) => {
          void queryClient.invalidateQueries({ queryKey: chatListKey(sent.document_id) });
          if (response.draft) {
            // The message has made this court document, or changed one that was opened before.
            // It is what the officer opens next, so it is fetched already.
            void queryClient.prefetchQuery(draftQuery(response.draft.id));
            void queryClient.invalidateQueries({ queryKey: draftKeys.list });
          }
        },
        // Keep the "messages left today" line in the sidebar honest.
        onSettled: () => void queryClient.invalidateQueries({ queryKey: authKeys.usage }),
      }).mutate(body),
    [queryClient],
  );
}
