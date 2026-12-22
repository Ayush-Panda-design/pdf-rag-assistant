import { afterEach, describe, expect, it, vi } from "vitest";

import { chatResponse } from "../test/utils";
import { sendChat } from "./chat";

const body = { document_id: "doc-1", message: "What is the fee?", conversation_id: null };
const noWait = () => Promise.resolve();

function keysSent(fetchMock: ReturnType<typeof vi.fn>): (string | undefined)[] {
  return fetchMock.mock.calls
    .map(([, init]) => (init as RequestInit).headers as Record<string, string>)
    .map((headers) => headers["Idempotency-Key"]);
}

afterEach(() => vi.unstubAllGlobals());

describe("sendChat", () => {
  it("sends an Idempotency-Key with the message", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(chatResponse())));
    vi.stubGlobal("fetch", fetchMock);
    await sendChat(body, { sleep: noWait, newKey: () => "key-1" });
    expect(keysSent(fetchMock)).toEqual(["key-1"]);
  });

  it("resends with the same key after a dropped connection", async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce(new Response(JSON.stringify(chatResponse({ answer: "50 rupees" }))));
    vi.stubGlobal("fetch", fetchMock);
    const reply = await sendChat(body, { sleep: noWait, newKey: () => "key-2" });
    expect(reply.answer).toBe("50 rupees");
    expect(keysSent(fetchMock)).toEqual(["key-2", "key-2"]);
  });

  it("waits while the first copy is still being answered", async () => {
    const inProgress = new Response(
      JSON.stringify({ error: { code: "REQUEST_IN_PROGRESS", message: "wait", retry_after_seconds: 3 } }),
      { status: 409 },
    );
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(inProgress)
      .mockResolvedValueOnce(new Response(JSON.stringify(chatResponse())));
    vi.stubGlobal("fetch", fetchMock);
    const sleep = vi.fn(noWait);
    await sendChat(body, { sleep, newKey: () => "key-3" });
    expect(sleep).toHaveBeenCalledWith(3000);
    expect(keysSent(fetchMock)).toEqual(["key-3", "key-3"]);
  });

  it("gives up after one resend when the server stays unreachable", async () => {
    const fetchMock = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    });
    vi.stubGlobal("fetch", fetchMock);
    await expect(sendChat(body, { sleep: noWait })).rejects.toMatchObject({ code: "NETWORK_ERROR" });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("does not resend other errors", async () => {
    const fetchMock = vi.fn(
      async () => new Response(JSON.stringify({ error: { code: "LLM_BUSY", message: "busy" } }), { status: 503 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    await expect(sendChat(body, { sleep: noWait })).rejects.toMatchObject({ code: "LLM_BUSY" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("each message gets its own key", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(chatResponse())));
    vi.stubGlobal("fetch", fetchMock);
    await sendChat(body, { sleep: noWait });
    await sendChat(body, { sleep: noWait });
    const [first, second] = keysSent(fetchMock);
    expect(first).toBeTruthy();
    expect(first).not.toBe(second);
  });
});
