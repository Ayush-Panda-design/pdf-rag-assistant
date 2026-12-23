import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { vi } from "vitest";

import type { ChatListItem, ChatResponse, Citation, DocumentView, DraftSummary } from "../api/types";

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

export const USAGE = {
  chat_per_minute: { used: 0, limit: 10, resets_in_seconds: 0 },
  chat_per_day: { used: 4, limit: 100, resets_in_seconds: 0 },
  uploads_per_day: { used: 0, limit: 10, resets_in_seconds: 0 },
  documents: { used: 1, limit: 20, resets_in_seconds: 0 },
};

/** Starter topics the fake backend offers for any document; set per test, cleared after each. */
export const fakeTopics: string[] = [];

/** Earlier chats the fake backend lists for any document; set per test, cleared after each. */
export const fakeChats: ChatListItem[] = [];

/** The drafts the fake backend lists; set per test, cleared after each. */
export const fakeDrafts: DraftSummary[] = [];

/** Background requests the whole app makes. With `withBackground` they are answered here. */
function ambient(path: string): Reply | null {
  if (path === "/auth/usage") return { json: USAGE };
  if (path === "/drafts") return { json: fakeDrafts };
  if (path.endsWith("/topics")) return { json: { topics: fakeTopics } };
  if (path.startsWith("/chat/conversations")) return { json: fakeChats };
  return null;
}

/** Replaces fetch with a fake backend. Paths are given without the /api/v1 prefix. */
export function installFakeApi(handler: Handler, withBackground = false): RecordedCall[] {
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
      const reply = (withBackground && call.method === "GET" && ambient(call.path)) || handler(call);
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
  progress: null,
  created_at: "2026-01-01T00:00:00Z",
  built_in: false,
};

/** A book that comes with the app. */
export const BOOK: DocumentView = {
  ...READY_DOC,
  id: "book-1",
  filename: "The Example Manual",
  page_count: 555,
  built_in: true,
};

export const CITATION: Citation = {
  source_id: "S1",
  chunk_id: "chunk-1",
  page_start: 1,
  page_end: 1,
  section: "Annual Leave",
  book: null,
  document_id: null,
  excerpt: "Every full-time employee is entitled to twenty days of paid annual leave.",
};

export function chatResponse(overrides: Partial<ChatResponse> = {}): ChatResponse {
  return {
    kind: "answer",
    answer: "Twenty days.",
    citations: [CITATION],
    claims: [],
    dropped_claims: 0,
    questions: [],
    letter: null,
    letter_revision: 0,
    letter_original: null,
    options: [],
    rule_question: null,
    issues: [],
    interpreted_as: null,
    draft: null,
    conversation_id: "conv-1",
    message_id: "msg-1",
    ...overrides,
  };
}
