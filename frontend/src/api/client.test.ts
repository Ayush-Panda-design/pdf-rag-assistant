import { describe, expect, it, vi } from "vitest";

import { ApiError, postJson, request } from "./client";

function stubFetch(response: Response | Error) {
  const fetchMock = vi.fn(async () => {
    if (response instanceof Error) throw response;
    return response;
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("request", () => {
  it("returns parsed JSON from the versioned API path", async () => {
    const fetchMock = stubFetch(new Response(JSON.stringify({ ok: true })));
    await expect(request("/documents")).resolves.toEqual({ ok: true });
    expect(fetchMock).toHaveBeenCalledWith("/api/v1/documents", { credentials: "include" });
  });

  it("turns the backend error envelope into an ApiError", async () => {
    stubFetch(
      new Response(
        JSON.stringify({ error: { code: "LLM_BUSY", message: "busy", request_id: "req-9" } }),
        { status: 503 },
      ),
    );
    const error = await request("/chat").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 503, code: "LLM_BUSY", message: "busy", requestId: "req-9" });
  });

  it("copes with an error response that is not JSON", async () => {
    stubFetch(new Response("<html>Bad gateway</html>", { status: 502 }));
    const error = await request("/chat").catch((e: unknown) => e);
    expect(error).toMatchObject({ status: 502, code: "INTERNAL_ERROR" });
  });

  it("reports an unreachable server as NETWORK_ERROR", async () => {
    stubFetch(new TypeError("Failed to fetch"));
    const error = await request("/chat").catch((e: unknown) => e);
    expect(error).toMatchObject({ status: 0, code: "NETWORK_ERROR" });
  });
});

describe("postJson", () => {
  it("sends a JSON body with the right header", async () => {
    const fetchMock = stubFetch(new Response("{}"));
    await postJson("/chat", { message: "hi" });
    expect(fetchMock).toHaveBeenCalledWith("/api/v1/chat", {
      credentials: "include",
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: "hi" }),
    });
  });
});
