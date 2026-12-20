import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { vi } from "vitest";

import type { ChatResponse, Citation, DocumentView } from "../api/types";

export function renderWithClient(ui: ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

export interface RecordedCall {
  method: string;
  path: string;
  body: unknown;
}

export interface Reply {
  status?: number;
  json: unknown;
}

type Handler = (call: RecordedCall) => Reply;

/** Replaces fetch with a fake backend. Paths are given without the /api/v1 prefix. */
export function installFakeApi(handler: Handler): RecordedCall[] {
  const calls: RecordedCall[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const body = typeof init?.body === "string" ? JSON.parse(init.body) : (init?.body ?? null);
      const call = {
        method: init?.method ?? "GET",
        path: String(url).replace(/^\/api\/v1/, ""),
        body,
      };
      calls.push(call);
      const reply = handler(call);
      if (reply.status === 204) return new Response(null, { status: 204 });
      return new Response(JSON.stringify(reply.json), {
        status: reply.status ?? 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return calls;
}

export function apiError(status: number, code: string, message = "server message"): Reply {
  return { status, json: { error: { code, message, request_id: "req-123" } } };
}

export const READY_DOC: DocumentView = {
  id: "doc-1",
  filename: "policy.pdf",
  status: "ready",
  error: null,
  page_count: 3,
  created_at: "2026-01-01T00:00:00Z",
};

export const CITATION: Citation = {
  source_id: "S1",
  chunk_id: "chunk-1",
  page_start: 1,
  page_end: 1,
  section: "Annual Leave",
  excerpt: "Every full-time employee is entitled to twenty days of paid annual leave.",
};

export function chatResponse(overrides: Partial<ChatResponse> = {}): ChatResponse {
  return {
    kind: "answer",
    answer: "Twenty days.",
    citations: [CITATION],
    questions: [],
    letter: null,
    options: [],
    issues: [],
    interpreted_as: null,
    conversation_id: "conv-1",
    message_id: "msg-1",
    ...overrides,
  };
}
