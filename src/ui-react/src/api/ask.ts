import { REPLY_STATUSES, type AskError, type AskOutcome, type AskReply, type ReplyStatus, type Source, type TurnResult } from "./types";

export const DEFAULT_TIMEOUT_MS = 60000; // v1 APP_CONFIG.requestTimeoutMs

/** The API address: the `api` URL parameter, else this page's own origin; no trailing slash. */
export function apiBaseFrom(loc: Pick<Location, "search" | "origin"> = location): string {
  const param = new URLSearchParams(loc.search).get("api");
  return (param || loc.origin).replace(/\/$/, "");
}

export interface AskOptions {
  apiBase: string;
  timeoutMs?: number;
  /** Cancels the request from outside; the outcome is then the error `aborted`. */
  signal?: AbortSignal;
}

export const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

function checkSource(v: unknown): Source | string {
  if (!isObject(v)) return "a source is not an object";
  if (typeof v.file !== "string") return "a source has no file";
  if (v.id !== undefined && (typeof v.id !== "number" || !Number.isFinite(v.id))) return "a source id is not a number";
  if (v.url !== undefined && v.url !== null && typeof v.url !== "string") return "a source url is not a string";
  const page = v.page;
  if (page !== undefined && page !== null && typeof page !== "number" && typeof page !== "string") return "a source page is not a number";
  const s: Source = { file: v.file };
  if (typeof v.id === "number") s.id = v.id;
  if (page !== undefined) s.page = page as Source["page"];
  if (typeof v.url === "string" && v.url) s.url = v.url;
  if (typeof v.section === "string" && v.section) s.section = v.section;
  if (typeof v.snippet === "string" && v.snippet) s.snippet = v.snippet;
  return s;
}

/** Checks the shape of a reply body. Unknown status or wrong shape is an error, never an answer. */
export function checkReply(body: unknown, elapsedMs: number): AskReply | AskError {
  if (!isObject(body)) return { kind: "malformed", reason: "the reply is not an object" };
  if (!(REPLY_STATUSES as readonly unknown[]).includes(body.status)) return { kind: "bad_status", status: body.status };
  if (typeof body.answer !== "string") return { kind: "malformed", reason: "no answer text" };
  if (!body.answer.trim()) return { kind: "malformed", reason: "empty answer text" };
  if (!Array.isArray(body.sources)) return { kind: "malformed", reason: "sources is not a list" };
  const sources: Source[] = [];
  for (const raw of body.sources) {
    const s = checkSource(raw);
    if (typeof s === "string") return { kind: "malformed", reason: s };
    sources.push(s);
  }
  const ms = body.response_time_ms;
  const reply: AskReply = {
    status: body.status as ReplyStatus,
    answer: body.answer,
    sources,
    response_time_ms: typeof ms === "number" && Number.isFinite(ms) && ms >= 0 ? ms : elapsedMs,
  };
  if (typeof body.llm_used === "boolean") reply.llm_used = body.llm_used;
  if (isObject(body.result)) reply.result = body.result as unknown as AskReply["result"];
  return reply;
}

export async function errorDetail(r: Response): Promise<string | undefined> {
  try {
    const body: unknown = await r.json();
    return isObject(body) && typeof body.detail === "string" ? body.detail : undefined;
  } catch {
    return undefined;
  }
}

/** POST {apiBase}/ask. Never throws: every failure comes back as a typed error. */
export async function ask(question: string, language: string, opts: AskOptions): Promise<AskOutcome> {
  const timeoutMs = opts.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const t0 = performance.now();
  const elapsed = () => Math.round(performance.now() - t0);
  const ctrl = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    ctrl.abort();
  }, timeoutMs);
  const onOuterAbort = () => ctrl.abort();
  if (opts.signal?.aborted) ctrl.abort();
  else opts.signal?.addEventListener("abort", onOuterAbort);
  const fail = (error: AskError): AskOutcome => ({ ok: false, error, elapsedMs: elapsed() });
  try {
    let r: Response;
    try {
      r = await fetch(`${opts.apiBase}/ask`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, language }),
        signal: ctrl.signal,
      });
    } catch (e) {
      if (timedOut) return fail({ kind: "timeout", timeoutMs });
      if (ctrl.signal.aborted) return fail({ kind: "aborted" });
      return fail({ kind: "network", message: e instanceof Error ? e.message : String(e) });
    }
    if (!r.ok) {
      const detail = await errorDetail(r);
      return fail(detail === undefined ? { kind: "http", status: r.status } : { kind: "http", status: r.status, detail });
    }
    let body: unknown;
    try {
      body = await r.json();
    } catch {
      if (timedOut) return fail({ kind: "timeout", timeoutMs });
      if (ctrl.signal.aborted) return fail({ kind: "aborted" });
      return fail({ kind: "malformed", reason: "the reply is not JSON" });
    }
    const checked = checkReply(body, elapsed());
    if ("kind" in checked) return fail(checked);
    return { ok: true, reply: checked, elapsedMs: elapsed() };
  } finally {
    clearTimeout(timer);
    opts.signal?.removeEventListener("abort", onOuterAbort);
  }
}

/** Longest server `detail` shown in the bracket after the status code. */
export const MAX_DETAIL = 80;

/** The technical reason in brackets after the sentence (v1 kept only this part). */
export function errorReason(error: AskError): string {
  switch (error.kind) {
    case "timeout":
      return "timeout";
    case "aborted":
      return "stopped";
    case "interrupted":
      return "interrupted";
    case "network":
      return error.message;
    case "http": {
      const d = error.detail?.replace(/\s+/g, " ").trim();
      return d && d.length <= MAX_DETAIL ? `HTTP ${error.status}: ${d}` : `HTTP ${error.status}`;
    }
    case "bad_status":
      return `unknown status ${JSON.stringify(error.status) ?? String(error.status)}`;
    case "malformed":
      return `malformed reply: ${error.reason}`;
  }
}

/** The texts the error sentences come from (a subset of the dictionary). */
export interface ErrorTexts {
  errTimeout: (seconds: number) => string;
  errNetwork: string;
  errUnavailable: string;
  errRejected: string;
  errHttp: string;
  errUnreadable: string;
  errInterrupted: string;
  errStopped: string;
}

/** The sentence for one kind of failure. */
export function errorSentence(texts: ErrorTexts, error: AskError): string {
  switch (error.kind) {
    case "timeout":
      return texts.errTimeout(Math.round(error.timeoutMs / 1000));
    case "network":
      return texts.errNetwork;
    case "http":
      return error.status === 503 ? texts.errUnavailable : error.status === 422 ? texts.errRejected : texts.errHttp;
    case "bad_status":
    case "malformed":
      return texts.errUnreadable;
    case "interrupted":
      return texts.errInterrupted;
    case "aborted":
      return texts.errStopped;
  }
}

/** The full error line: the sentence, then the technical reason in brackets. */
export const errorText = (texts: ErrorTexts, error: AskError): string => `${errorSentence(texts, error)} (${errorReason(error)})`;

/** The turn / batch-row result of an outcome (drops `result`, which is not kept in the browser). */
export function toTurnResult(outcome: AskOutcome, texts: ErrorTexts): TurnResult {
  if (outcome.ok) {
    const { status, answer, sources, response_time_ms, llm_used } = outcome.reply;
    return llm_used === undefined ? { status, answer, sources, response_time_ms } : { status, answer, sources, response_time_ms, llm_used };
  }
  return errorResult(texts, outcome.error, outcome.elapsedMs);
}

/** An error result: the stored text is the line in the language of the moment; the typed error is kept beside it. */
export function errorResult(texts: ErrorTexts, error: AskError, elapsedMs = 0): TurnResult {
  return { status: "error", answer: errorText(texts, error), sources: [], response_time_ms: elapsedMs, error };
}
