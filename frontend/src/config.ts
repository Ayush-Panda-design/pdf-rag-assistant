// Every tunable value comes from the environment (see .env.example); nothing is hardcoded here
// except safe fallbacks that match the backend's defaults.

function number(value: unknown, fallback: number): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : fallback;
}

const env = import.meta.env;

export const config = {
  /** Empty means "same origin", which the dev proxy or a reverse proxy then forwards. */
  apiBaseUrl: String(env.VITE_API_BASE_URL ?? "").replace(/\/+$/, ""),
  maxUploadMb: number(env.VITE_MAX_UPLOAD_MB, 20),
  /** The server's own limit (MAX_MESSAGE_CHARS in backend/src/app/schemas/text.py). */
  maxMessageChars: 8000,
  pollIntervalMs: number(env.VITE_POLL_INTERVAL_MS, 2000),
  /** Google's sign-in library. Only loaded when the server has a Google client id. */
  googleScriptUrl: String(env.VITE_GOOGLE_SCRIPT_URL || "https://accounts.google.com/gsi/client"),
};
