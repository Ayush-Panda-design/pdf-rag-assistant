import { useMutation } from "@tanstack/react-query";

import { postJson } from "./client";
import type { ChatRequest, ChatResponse } from "./types";

export function useSendMessage() {
  return useMutation({
    mutationFn: (body: ChatRequest) => postJson<ChatResponse>("/chat", body),
  });
}
