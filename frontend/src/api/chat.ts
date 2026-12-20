import { useMutation, useQuery } from "@tanstack/react-query";

import { postJson, request } from "./client";
import type { ChatHistory, ChatRequest, ChatResponse } from "./types";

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
  return useMutation({
    mutationFn: (body: ChatRequest) => postJson<ChatResponse>("/chat", body),
  });
}
