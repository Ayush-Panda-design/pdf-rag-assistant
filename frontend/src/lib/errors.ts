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
    "This document was processed with a different AI model. Upload it again to use it.",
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
};

/** Codes where trying the same thing again may well work. */
const RETRYABLE = new Set(["LLM_BUSY", "LLM_TIMEOUT", "PROVIDER_ERROR", "NETWORK_ERROR", "DB_UNAVAILABLE"]);

export interface ErrorInfo {
  code: string;
  message: string;
  retryable: boolean;
  requestId: string | null;
}

export function describeError(error: unknown): ErrorInfo {
  if (error instanceof ApiError) {
    return {
      code: error.code,
      message: MESSAGES[error.code] ?? "Something went wrong. Please try again.",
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
