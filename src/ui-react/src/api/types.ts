// The reply of POST /ask (src/sfs_assistant/api.py `_ui_reply`; answer/schema.py `AnswerResult`).

/** The three statuses the UI shows for a reply. The pipeline's not_documented and out_of_scope arrive as not_found. */
export const REPLY_STATUSES = ["answer", "clarify", "not_found"] as const;
export type ReplyStatus = (typeof REPLY_STATUSES)[number];
/** What a turn or batch row can show: a reply status, or a failed request. */
export type TurnStatus = ReplyStatus | "error";

/** One source card. `section` and `snippet` are not sent by the backend today; v1 shows them when present. */
export interface Source {
  id?: number;
  file: string;
  page?: number | string | null;
  url?: string;
  section?: string;
  snippet?: string;
}

export interface Citation {
  doc_id: number;
  title: string;
  language: string | null;
  version: string | null;
  page: number;
  text: string;
  image?: string | null;
  image_url?: string | null;
}

export interface RetrievedPage {
  doc_id: number;
  title: string;
  page: number;
  part: number;
  language: string | null;
  version: string | null;
  pool: string;
  score: number | null;
  guaranteed: boolean;
  text: string;
  image_url?: string | null;
}

/** The full pipeline result under `result` (AnswerResult.model_dump() plus image URLs). */
export interface PipelineResult {
  question: string;
  language: string;
  status: "answer" | "not_documented" | "out_of_scope" | "clarify";
  answer: string;
  citations: Citation[];
  sources: string[];
  confidence: "high" | "medium" | "low";
  unsupported_numbers: string[];
  transcribed_sources: string[];
  handoff: string | null;
  reasoning: string;
  timings: Record<string, number>;
  response_time_s: number;
  error: string | null;
  llm_calls: number;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  retrieved: RetrievedPage[];
}

/** A checked reply of POST /ask. `result` is passed through as sent (not checked field by field). */
export interface AskReply {
  status: ReplyStatus;
  answer: string;
  sources: Source[];
  response_time_ms: number;
  llm_used?: boolean;
  result?: PipelineResult;
}

/** Every way a request can fail. */
export type AskError =
  | { kind: "timeout"; timeoutMs: number }
  | { kind: "aborted" } // stopped by the user (batch run)
  | { kind: "interrupted" } // pending when the page was closed: the reply never came back
  | { kind: "network"; message: string }
  | { kind: "http"; status: number; detail?: string }
  | { kind: "bad_status"; status: unknown }
  | { kind: "malformed"; reason: string };

export type AskOutcome =
  | { ok: true; reply: AskReply; elapsedMs: number }
  | { ok: false; error: AskError; elapsedMs: number };

/**
 * What a chat turn or a batch row keeps: the v1 shape (stored in localStorage as `res`), plus the typed
 * error for a failed request. `answer` of an error holds v1's error text in the language of the moment.
 */
export interface TurnResult {
  status: TurnStatus;
  answer: string;
  sources: Source[];
  response_time_ms: number;
  llm_used?: boolean;
  error?: AskError;
}
