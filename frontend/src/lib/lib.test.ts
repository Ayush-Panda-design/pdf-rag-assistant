import { describe, expect, it } from "vitest";

import { ApiError } from "../api/client";
import { describeError } from "./errors";
import { validatePdf } from "./files";

function file(name: string, size: number, type = "application/pdf"): File {
  return new File([new Uint8Array(size)], name, { type });
}

describe("validatePdf", () => {
  it("accepts a normal PDF", () => {
    expect(validatePdf(file("a.pdf", 1000), 20)).toBeNull();
  });

  it("accepts a .pdf name even when the browser gives no type", () => {
    expect(validatePdf(file("A.PDF", 1000, ""), 20)).toBeNull();
  });

  it.each([
    [file("notes.txt", 10, "text/plain"), "Please choose a PDF file."],
    [file("empty.pdf", 0), "That file is empty."],
    [file("big.pdf", 2 * 1024 * 1024 + 1), "That file is larger than 2 MB."],
  ])("rejects %#", (candidate, message) => {
    expect(validatePdf(candidate, 2)).toBe(message);
  });
});

describe("describeError", () => {
  it("maps known codes to friendly text and flags retryable ones", () => {
    const busy = describeError(new ApiError(503, "LLM_BUSY", "raw", "req-1"));
    expect(busy).toMatchObject({ code: "LLM_BUSY", retryable: true, requestId: "req-1" });
    expect(busy.message).toMatch(/busy/i);

    const encrypted = describeError(new ApiError(422, "ENCRYPTED_PDF", "raw"));
    expect(encrypted.retryable).toBe(false);
    expect(encrypted.message).toMatch(/password/i);
  });

  it("explains a spent usage limit and does not offer an instant retry", () => {
    const info = describeError(new ApiError(503, "LLM_QUOTA_EXHAUSTED", "raw"));
    expect(info.retryable).toBe(false);
    expect(info.message).toMatch(/usage limit/i);
  });

  it("never shows raw server text for an unknown code", () => {
    const info = describeError(new ApiError(500, "SOMETHING_NEW", "stack trace here"));
    expect(info.message).not.toContain("stack trace");
  });

  it("handles non-API errors", () => {
    expect(describeError(new Error("boom"))).toMatchObject({ code: "UNKNOWN", retryable: true });
  });
});
