import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { authKeys } from "./auth";
import { postJson, request } from "./client";
import type { ChatHistory, ChatRequest, ChatResponse } from "./types";

/** e.g. "Asia/Kolkata"; undefined if the browser will not say. */
function browserTimeZone(): string | undefined {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || undefined;
  } catch {
    return undefined;
  }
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

export function useSendMessage() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ChatRequest) =>
      postJson<ChatResponse>("/chat", { ...body, timezone: browserTimeZone() }),
    // Keep the "messages left today" line in the sidebar honest.
    onSettled: () => void queryClient.invalidateQueries({ queryKey: authKeys.usage }),
  });
}
