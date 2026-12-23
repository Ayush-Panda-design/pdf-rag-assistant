import { config } from "../config";

/** A failure from the API or the network, carrying the backend's stable error code. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  /** For a 429: how long to wait, and which allowance was used up (for example "uploads per day"). */
  readonly retryAfterSeconds: number | null;
  readonly limit: string | null;

  constructor(
    status: number,
    code: string,
    message: string,
    requestId: string | null = null,
    extra: { retryAfterSeconds?: number | null; limit?: string | null } = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.retryAfterSeconds = extra.retryAfterSeconds ?? null;
    this.limit = extra.limit ?? null;
  }
}

interface ErrorEnvelope {
  error?: {
    code?: string;
    message?: string;
    request_id?: string;
    retry_after_seconds?: number;
    limit?: string;
  };
}

async function toApiError(response: Response): Promise<ApiError> {
  let envelope: ErrorEnvelope = {};
  try {
    envelope = (await response.json()) as ErrorEnvelope;
  } catch {
    // Not JSON (a proxy error page, for example). Fall through to the generic error.
  }
  const detail = envelope.error;
  return new ApiError(
    response.status,
    detail?.code ?? "INTERNAL_ERROR",
    detail?.message ?? `The request failed (${response.status}).`,
    detail?.request_id ?? response.headers.get("X-Request-ID"),
    { retryAfterSeconds: detail?.retry_after_seconds ?? null, limit: detail?.limit || null },
  );
}

async function send(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    // The sign-in cookie travels with every call (also to an API on another origin).
    response = await fetch(`${config.apiBaseUrl}/api/v1${path}`, { credentials: "include", ...init });
  } catch {
    throw new ApiError(0, "NETWORK_ERROR", "Could not reach the server.");
  }
  if (!response.ok) throw await toApiError(response);
  return response;
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await send(path, init);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/** Saves a file from the API, under the name the server gives it. */
export async function download(path: string, fallbackName: string): Promise<void> {
  const response = await send(path);
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = /filename\*=UTF-8''([^;]+)/.exec(disposition);
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = match?.[1] ? decodeURIComponent(match[1]) : fallbackName;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export function patchJson<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function postJson<T>(path: string, body: unknown, headers: Record<string, string> = {}): Promise<T> {
  return request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...headers },
    body: JSON.stringify(body),
  });
}
