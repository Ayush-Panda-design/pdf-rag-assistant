// The API's types, named for the frontend. The shapes are generated from the backend's schemas
// (schema.gen.ts, by backend/scripts/generate_api_types.py), so they cannot drift from it; only
// the names and the explanations live here.

import type * as Api from "./schema.gen";

export type DocumentView = Api.DocumentView;
export type DocumentStatus = DocumentView["status"];
export type UploadResponse = Api.UploadResponse;
export type DocumentPage = Api.PageView;
/** The court order sent with a message in the chat of the manual. */
export type AttachedOrder = Api.AttachedOrder;

export type Citation = Api.CitationView;

/** One sentence or list item of an answer, with the ids of the sources it cites. A citation shows
 * where the sentence was taken from; it is not a check that the passage supports it. */
export type Claim = Api.ClaimView;

export type LetterSegment = Api.LetterSegmentView;
export type LetterTag = LetterSegment["tag"];

/** "chat" is small talk, help with the app, or a message that is not about the PDF. */
export type ChatKind = ChatResponse["kind"];

/** `timezone` is the browser's time zone, so the server knows the user's "today". Added on send. */
export type ChatRequest = Api.ChatRequest;

/** `revision` is the letter's `letter_revision` the changes were made to. */
export type UpdateLetterRequest = Api.UpdateLetterRequest;

/**
 * `answer` is the answer, the full letter, the questions to ask, or the refusal text. For answers,
 * `claims` are the sentences, each with its own sources (empty for older saved answers), and
 * `dropped_claims` counts sentences left out because they did not cite the document. `options`
 * are choices offered by a clarifying question, or topics offered with a chat reply; `issues` are
 * problems with a finished letter, and `letter_original` is its first text once the officer has
 * changed it; `interpreted_as` is how the question was understood, when it
 * was rephrased before searching.
 */
export type ChatResponse = Api.ChatResponse;

/** `is_admin` is true when the server lists this email in ADMIN_EMAILS; it decides only whether
 * to show the link. */
export type AuthUser = Api.UserView;

export type AdminUser = Api.AdminUserView;
export type AdminUsers = Api.AdminUsersView;
export type AdminDocument = Api.AdminDocumentView;
export type AdminConversationInfo = Api.AdminConversationView;
export type AdminUserDetail = Api.AdminUserDetail;
export type AdminChunk = Api.AdminChunkView;
export type AdminDocumentText = Api.AdminDocumentText;
export type AdminMessage = Api.AdminMessageView;
export type AdminConversation = Api.AdminConversationDetail;
export type AdminAuditEntry = Api.AdminAuditEntry;

/** `mode` "session" means people sign in; "demo" means one shared account with no sign-in. */
export type AuthConfig = Api.AuthConfig;

export type UsageItem = Api.UsageItem;
export type Usage = Api.UsageView;

/** `response` is the reply as it was first shown; set for assistant messages. */
export type ChatHistoryItem = Api.ChatHistoryItem;

/** One saved chat about a document, named by its first message. */
export type ChatListItem = Api.ChatListItem;

/** A saved chat about a document. `conversation_id` is null before the first message. */
export type ChatHistory = Api.ChatHistory;

/**
 * A court document being drafted from an uploaded order. Each field says where its value came
 * from: `found` (read from the order and checked against the PDF, with `page` and `quote`),
 * `check` (proposed from the order but not confirmed; blocks the download until the officer
 * confirms or corrects it), `entered` (typed or confirmed by the officer), `profile` (the
 * officer's saved details) or `default` (the department's usual wording). `can_export` is
 * false while any `issues` entry is blocking.
 */
export type DraftView = Api.DraftView;
export type DraftField = Api.FieldView;
export type DraftFieldStatus = NonNullable<DraftField["status"]>;
export type DraftIssue = Api.IssueView;
export type DraftDirection = Api.DirectionView;
export type DraftRule = Api.RuleView;
export type DraftEdit = Api.EditView;
export type DraftSummary = Api.DraftSummary;
export type DraftTemplate = Api.TemplateView;
export type PreviewBlock = Api.PreviewBlock;
export type UpdateDraftRequest = Api.UpdateDraftRequest;
export type ParagraphChange = Api.ParagraphChange;
export type DraftMessageReply = Api.DraftMessageReply;
export type DraftMessageRequest = Api.DraftMessageRequest;
