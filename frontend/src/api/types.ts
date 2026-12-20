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
  | "clarification";

export interface ChatRequest {
  document_id: string;
  message: string;
  conversation_id: string | null;
}

export interface ChatResponse {
  kind: ChatKind;
  /** The answer, the full letter, the questions to ask, or the refusal text. */
  answer: string;
  citations: Citation[];
  questions: string[];
  letter: LetterSegment[] | null;
  /** Choices offered by a clarifying question. */
  options: string[];
  /** Problems with a finished letter the user should read before sending it. */
  issues: string[];
  /** How the question was understood, when it was rephrased before searching. */
  interpreted_as: string | null;
  conversation_id: string;
  message_id: string;
}
