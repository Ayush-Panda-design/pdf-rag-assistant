// These mirror the backend's response schemas (backend/src/app/schemas). Keep them in step.

export type DocumentStatus = "processing" | "ready" | "failed";

export interface DocumentView {
  id: string;
  filename: string;
  status: DocumentStatus;
  error: string | null;
  page_count: number | null;
  created_at: string;
}

export interface UploadResponse extends DocumentView {
  duplicate: boolean;
}

export interface Citation {
  source_id: string;
  chunk_id: string;
  page_start: number;
  page_end: number;
  section: string | null;
  excerpt: string;
}

/** One sentence or list item of an answer, with the ids of the sources it cites. A citation shows
 * where the sentence was taken from; it is not a check that the passage supports it. */
export interface Claim {
  kind: "fact" | "not_stated";
  text: string;
  source_ids: string[];
}

export type LetterTag = "DOC" | "USER" | "FORMAL";

export interface LetterSegment {
  tag: LetterTag;
  text: string;
  citations: Citation[];
}

export type ChatKind =
  | "answer"
  | "insufficient_context"
  | "letter_needs_info"
  | "letter_ready"
  | "letter_rejected"
  | "clarification"
  /** Small talk, help with the app, or a message that is not about the PDF. */
  | "chat";

export interface ChatRequest {
  document_id: string;
  message: string;
  conversation_id: string | null;
  /** The browser's time zone, so the server knows the user's "today". Added on send. */
  timezone?: string;
}

export interface ChatResponse {
  kind: ChatKind;
  /** The answer, the full letter, the questions to ask, or the refusal text. */
  answer: string;
  citations: Citation[];
  /** Answers: the sentences, each with its own sources. Empty for older saved answers. */
  claims: Claim[];
  /** Answers: sentences left out because they did not cite the document. */
  dropped_claims: number;
  questions: string[];
  letter: LetterSegment[] | null;
  /** Choices offered by a clarifying question, or topics offered with a chat reply. */
  options: string[];
  /** Problems with a finished letter the user should read before sending it. */
  issues: string[];
  /** How the question was understood, when it was rephrased before searching. */
  interpreted_as: string | null;
  conversation_id: string;
  message_id: string;
}

export interface AuthUser {
  id: string;
  email: string;
  name: string;
  picture_url: string | null;
  has_password: boolean;
  has_google: boolean;
  /** True when the server lists this email in ADMIN_EMAILS; it decides only whether to show the link. */
  is_admin: boolean;
}

export interface AdminUser {
  id: string;
  email: string;
  name: string;
  signs_in_with: string[];
  created_at: string;
  last_login_at: string | null;
  documents: number;
  messages: number;
  letters: number;
  last_active_at: string | null;
}

export interface AdminUsers {
  total: number;
  signed_in_ever: number;
  users: AdminUser[];
}

export interface AdminDocument {
  id: string;
  filename: string;
  status: string;
  page_count: number | null;
  created_at: string;
  error: string | null;
}

export interface AdminConversationInfo {
  id: string;
  document_id: string;
  document_filename: string;
  messages: number;
  created_at: string;
}

export interface AdminUserDetail {
  user: AdminUser;
  documents: AdminDocument[];
  conversations: AdminConversationInfo[];
}

export interface AdminChunk {
  chunk_index: number;
  page_start: number;
  page_end: number;
  section: string | null;
  text: string;
}

export interface AdminDocumentText {
  document: AdminDocument;
  chunks: AdminChunk[];
}

export interface AdminMessage {
  id: string;
  role: string;
  kind: string | null;
  content: string;
  citations: Citation[] | null;
  payload: Record<string, unknown> | null;
  created_at: string;
}

export interface AdminConversation {
  conversation: AdminConversationInfo;
  messages: AdminMessage[];
}

export interface AdminAuditEntry {
  admin_email: string;
  action: string;
  target_user_id: string;
  target_id: string | null;
  created_at: string;
}

export interface AuthConfig {
  /** "session" means people sign in; "demo" means one shared account with no sign-in. */
  mode: "session" | "demo";
  google_client_id: string | null;
  password_min_length: number;
}

export interface UsageItem {
  used: number;
  limit: number;
  resets_in_seconds: number;
}

export interface Usage {
  chat_per_minute: UsageItem;
  chat_per_day: UsageItem;
  uploads_per_day: UsageItem;
  documents: UsageItem;
}

export interface ChatHistoryItem {
  role: "user" | "assistant";
  text: string;
  /** The reply as it was first shown; set for assistant messages. */
  response: ChatResponse | null;
}

/** The latest saved chat about a document. `conversation_id` is null before the first message. */
export interface ChatHistory {
  conversation_id: string | null;
  items: ChatHistoryItem[];
}
