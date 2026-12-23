import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { authKeys } from "./auth";
import { draftKeys } from "./drafts";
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

/** The saved chat for a document. It is read once; after that the open chat is the truth. */
export function useChatHistory(documentId: string | null, enabled: boolean) {
  return useQuery({
    queryKey: ["chat-history", documentId],
    enabled: enabled && documentId !== null,
    staleTime: Infinity,
    gcTime: 0,
    queryFn: () => request<ChatHistory>(`/chat/history?document_id=${documentId}`),
  });
}

const chatListKey = (documentId: string) => ["chats", documentId] as const;

/** Every saved chat about a document, the one used last first. */
export function useChats(documentId: string) {
  return useQuery({
    queryKey: chatListKey(documentId),
    queryFn: () => request<ChatListItem[]>(`/chat/conversations?document_id=${documentId}`),
  });
}

/** Reads one saved chat, to show it in place of the open one. */
export function useOpenChat(documentId: string) {
  return useMutation({
    mutationFn: (chatId: string) =>
      request<ChatHistory>(`/chat/history?document_id=${documentId}&conversation_id=${chatId}`),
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

export function useSendMessage() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ChatRequest) => sendChat({ ...body, timezone: browserTimeZone() }),
    // Keep the "messages left today" line in the sidebar honest.
    onSuccess: (response, sent) => {
      void queryClient.invalidateQueries({ queryKey: chatListKey(sent.document_id) });
      // The message may have changed a court document that was opened before.
      if (response.draft) {
        void queryClient.invalidateQueries({ queryKey: draftKeys.one(response.draft.id) });
      }
    },
    onSettled: () => void queryClient.invalidateQueries({ queryKey: authKeys.usage }),
  });
}
