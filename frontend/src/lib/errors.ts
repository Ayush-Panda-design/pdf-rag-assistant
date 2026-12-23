import { ApiError } from "../api/client";

// Friendly wording for the backend's stable error codes (backend/src/app/core/errors.py).
const MESSAGES: Record<string, string> = {
  INVALID_PDF: "That file doesn't look like a valid PDF.",
  FILE_TOO_LARGE: "That file is larger than the upload limit.",
  TOO_MANY_PAGES: "That PDF has more pages than are supported.",
  ENCRYPTED_PDF: "Password-protected PDFs aren't supported. Remove the password and try again.",
  NO_EXTRACTABLE_TEXT:
    "No text could be read from that PDF. Scanned documents aren't supported yet.",
  DOCUMENT_NOT_READY: "The document is still being processed. Try again in a moment.",
  EMBEDDING_MISMATCH:
    "This document was processed with a different AI model. Delete it, then upload it again.",
  LLM_BUSY: "The AI service is busy right now. Please try again shortly.",
  LLM_QUOTA_EXHAUSTED:
    "The AI service's usage limit has been reached (a free plan's daily cap, for example). Trying again soon won't help; wait for the limit to reset or use a different model or key.",
  LLM_TIMEOUT: "The AI service took too long to respond. Please try again.",
  PROVIDER_ERROR: "The AI service returned an error. Please try again.",
  PROVIDER_NOT_CONFIGURED: "The AI service isn't set up on the server yet.",
  DB_UNAVAILABLE: "The server can't reach its database right now.",
  VALIDATION_ERROR: "That request wasn't valid. Check your input and try again.",
  NOT_FOUND: "That item no longer exists.",
  NETWORK_ERROR: "Couldn't reach the server. Check your connection and try again.",
  UNAUTHENTICATED: "Your session has ended. Please sign in again.",
  INVALID_CREDENTIALS: "That email and password don't match. Check them and try again.",
  EMAIL_TAKEN: "An account with this email already exists. Try signing in instead.",
  GOOGLE_AUTH_FAILED: "Google sign-in didn't work. Please try again.",
  GOOGLE_NOT_CONFIGURED: "Sign-in with Google isn't set up yet.",
  FORBIDDEN: "That request was blocked for your safety. Reload the page and try again.",
};

/** Codes whose own server wording is already written for people. */
const SERVER_WORDING = new Set([
  "LIMIT_REACHED",
  "WEAK_PASSWORD",
  "DRAFT_CHANGED",
  "DRAFT_HAS_ISSUES",
  "DOCUMENT_NEEDS_REPROCESSING",
]);

/** "45 seconds", "3 minutes", "2 hours". */
export function formatWait(seconds: number): string {
  const s = Math.max(1, Math.round(seconds));
  if (s < 60) return `${s} second${s === 1 ? "" : "s"}`;
  const minutes = Math.ceil(s / 60);
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? "" : "s"}`;
  const hours = Math.ceil(minutes / 60);
  return `${hours} hour${hours === 1 ? "" : "s"}`;
}

/** Codes where trying the same thing again may well work. */
const RETRYABLE = new Set(["LLM_BUSY", "LLM_TIMEOUT", "PROVIDER_ERROR", "NETWORK_ERROR", "DB_UNAVAILABLE"]);

export interface ErrorInfo {
  code: string;
  message: string;
  retryable: boolean;
  requestId: string | null;
  retryAfterSeconds?: number | null;
}

export function describeError(error: unknown): ErrorInfo {
  if (error instanceof ApiError) {
    if (error.code === "RATE_LIMITED") {
      const wait = error.retryAfterSeconds ? ` Try again in ${formatWait(error.retryAfterSeconds)}.` : "";
      const what = error.limit ? `the limit for ${error.limit}` : "a limit";
      return {
        code: error.code,
        message: `You've reached ${what}.${wait}`,
        retryable: true,
        requestId: error.requestId,
        retryAfterSeconds: error.retryAfterSeconds,
      };
    }
    return {
      code: error.code,
      message: SERVER_WORDING.has(error.code)
        ? error.message
        : (MESSAGES[error.code] ?? "Something went wrong. Please try again."),
      retryable: RETRYABLE.has(error.code),
      requestId: error.requestId,
    };
  }
  return {
    code: "UNKNOWN",
    message: "Something went wrong. Please try again.",
    retryable: true,
    requestId: null,
  };
}
