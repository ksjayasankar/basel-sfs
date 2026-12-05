// POST {api}/ask/stream: the reply as NDJSON events (stage, delta, reset, check, then final or error).
// Same outcome type as ask(); the draft text is only passed to callbacks, never part of the outcome.

import { ask, checkReply, DEFAULT_TIMEOUT_MS, errorDetail, isObject, type AskOptions } from "./ask";
import type { AskError, AskOutcome } from "./types";

export const STREAM_STAGES = ["search", "rank", "write", "check"] as const;
export type StreamStage = (typeof STREAM_STAGES)[number];

export interface StreamCallbacks {
  /** A known stage began (unknown stage names are ignored). */
  onStage?: (stage: StreamStage) => void;
  /** The next piece of the draft answer text: append it. */
  onDelta?: (text: string) => void;
  /** The draft so far is void; deltas start again from empty. */
  onReset?: () => void;
}

export type StreamOptions = AskOptions & StreamCallbacks;

/** The server has no stream route (404/405): the caller falls back to /ask. */
export const STREAM_UNSUPPORTED = "unsupported" as const;

type LineResult = { done: false } | { done: true; outcome: AskError | ReturnType<typeof checkReply> };

/**
 * POST {apiBase}/ask/stream. Never throws. The timeout is silence: the request fails when no byte arrives for
 * `timeoutMs`; a stream that keeps delivering is never cut. Errors:
 * - an `error` line, or an HTTP error before the stream: `http` with status and detail;
 * - a line that is not a JSON object, a stream that ends without `final` or `error`, or an unreadable
 *   `final.reply`: `malformed` (as for /ask);
 * - the connection breaking while reading: `network`.
 * Resolves to STREAM_UNSUPPORTED on HTTP 404 or 405.
 */
export async function askStreamOnce(question: string, language: string, opts: StreamOptions): Promise<AskOutcome | typeof STREAM_UNSUPPORTED> {
  const timeoutMs = opts.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const t0 = performance.now();
  const elapsed = () => Math.round(performance.now() - t0);
  const ctrl = new AbortController();
  let timedOut = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const arm = () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      timedOut = true;
      ctrl.abort();
    }, timeoutMs);
  };
  const onOuterAbort = () => ctrl.abort();
  if (opts.signal?.aborted) ctrl.abort();
  else opts.signal?.addEventListener("abort", onOuterAbort);
  const fail = (error: AskError): AskOutcome => ({ ok: false, error, elapsedMs: elapsed() });
  const failCaught = (e: unknown): AskOutcome => {
    if (timedOut) return fail({ kind: "timeout", timeoutMs });
    if (ctrl.signal.aborted) return fail({ kind: "aborted" });
    return fail({ kind: "network", message: e instanceof Error ? e.message : String(e) });
  };

  const handleLine = (line: string): LineResult => {
    if (!line.trim()) return { done: false };
    let ev: unknown;
    try {
      ev = JSON.parse(line);
    } catch {
      return { done: true, outcome: { kind: "malformed", reason: "a stream line is not JSON" } };
    }
    if (!isObject(ev)) return { done: true, outcome: { kind: "malformed", reason: "a stream line is not an object" } };
    switch (ev.event) {
      case "stage":
        if ((STREAM_STAGES as readonly unknown[]).includes(ev.stage)) opts.onStage?.(ev.stage as StreamStage);
        return { done: false };
      case "delta":
        if (typeof ev.text === "string" && ev.text) opts.onDelta?.(ev.text);
        return { done: false };
      case "reset":
        opts.onReset?.();
        return { done: false };
      case "final":
        return { done: true, outcome: checkReply(ev.reply, elapsed()) };
      case "error": {
        const status = typeof ev.status === "number" ? ev.status : 500;
        return { done: true, outcome: typeof ev.detail === "string" ? { kind: "http", status, detail: ev.detail } : { kind: "http", status } };
      }
      default:
        return { done: false }; // unknown event types are ignored
    }
  };

  arm();
  try {
    let r: Response;
    try {
      r = await fetch(`${opts.apiBase}/ask/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/x-ndjson" },
        body: JSON.stringify({ question, language }),
        signal: ctrl.signal,
      });
    } catch (e) {
      return failCaught(e);
    }
    arm();
    if (r.status === 404 || r.status === 405) return STREAM_UNSUPPORTED;
    if (!r.ok) {
      const detail = await errorDetail(r);
      return fail(detail === undefined ? { kind: "http", status: r.status } : { kind: "http", status: r.status, detail });
    }
    if (!r.body) return fail({ kind: "malformed", reason: "the reply has no stream" });
    const reader = r.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buf = "";
    const finish = (outcome: LineResult & { done: true }): AskOutcome => {
      void reader.cancel().catch(() => {});
      const o = outcome.outcome;
      return "kind" in o ? fail(o) : { ok: true, reply: o, elapsedMs: elapsed() };
    };
    for (;;) {
      let chunk: ReadableStreamReadResult<Uint8Array>;
      try {
        chunk = await reader.read();
      } catch (e) {
        return failCaught(e);
      }
      if (chunk.done) {
        buf += decoder.decode(); // a last line without a line break still counts
        const res = handleLine(buf);
        if (res.done) return finish(res);
        return fail({ kind: "malformed", reason: "the stream ended without a reply" });
      }
      arm();
      buf += decoder.decode(chunk.value, { stream: true });
      let nl: number;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl);
        buf = buf.slice(nl + 1);
        const res = handleLine(line);
        if (res.done) return finish(res);
      }
    }
  } finally {
    clearTimeout(timer);
    opts.signal?.removeEventListener("abort", onOuterAbort);
  }
}

// Once the server has said it has no stream route, this page session asks /ask directly.
let streamUnsupported = false;
/** For tests: forget that the stream route was missing. */
export const resetStreamSupport = (): void => {
  streamUnsupported = false;
};
export const streamSupported = (): boolean => !streamUnsupported;

/**
 * The chat's request: the stream, or /ask when the server has no stream route (404/405; remembered for the
 * page session). Any other failure is returned as it is, never retried through /ask.
 */
export async function askStream(question: string, language: string, opts: StreamOptions): Promise<AskOutcome> {
  if (!streamUnsupported) {
    const out = await askStreamOnce(question, language, opts);
    if (out !== STREAM_UNSUPPORTED) return out;
    streamUnsupported = true;
  }
  return ask(question, language, opts);
}
