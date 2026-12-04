import { afterEach, describe, expect, it, vi } from "vitest";
import { DICTS } from "../i18n/dictionaries";
import { apiBaseFrom, ask, errorReason, errorSentence, errorText, MAX_DETAIL, toTurnResult } from "./ask";

const en = DICTS.en;

const good = {
  status: "answer",
  answer: "It is 300 mm [1]",
  sources: [{ id: 1, file: "Doc A | EN | V1", page: 2, url: "http://api.test/page-image/4/2" }],
  response_time_ms: 1400,
  llm_used: true,
  result: { status: "answer", answer: "It is 300 mm", citations: [], retrieved: [] },
};
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const opts = { apiBase: "http://api.test" };

afterEach(() => vi.unstubAllGlobals());

describe("ask", () => {
  it("posts the question and returns the checked reply with result", async () => {
    const fetchMock = vi.fn().mockResolvedValue(json(good));
    vi.stubGlobal("fetch", fetchMock);
    const out = await ask("How long?", "en", opts);
    expect(fetchMock).toHaveBeenCalledWith("http://api.test/ask", expect.objectContaining({ method: "POST", body: JSON.stringify({ question: "How long?", language: "en" }) }));
    expect(out.ok).toBe(true);
    if (!out.ok) return;
    expect(out.reply.status).toBe("answer");
    expect(out.reply.sources[0]).toEqual(good.sources[0]);
    expect(out.reply.response_time_ms).toBe(1400);
    expect(out.reply.result?.status).toBe("answer");
    expect(toTurnResult(out, en)).toEqual({ status: "answer", answer: good.answer, sources: good.sources, response_time_ms: 1400, llm_used: true });
  });

  it.each([422, 500, 503])("maps HTTP %i to an error with its detail", async (code) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json({ detail: "went wrong" }, code)));
    const out = await ask("q", "de", opts);
    expect(out).toMatchObject({ ok: false, error: { kind: "http", status: code, detail: "went wrong" } });
    const res = toTurnResult(out, en);
    expect(res.status).toBe("error");
    expect(res.answer).toBe(`${errorSentence(en, { kind: "http", status: code })} (HTTP ${code}: went wrong)`);
    expect(res.sources).toEqual([]);
  });

  it("times out", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((_url: string, init: RequestInit) => new Promise((_res, rej) => init.signal?.addEventListener("abort", () => rej(new DOMException("aborted", "AbortError"))))),
    );
    const out = await ask("q", "en", { ...opts, timeoutMs: 20 });
    expect(out).toMatchObject({ ok: false, error: { kind: "timeout", timeoutMs: 20 } });
    if (!out.ok) expect(errorText(en, out.error)).toBe("No reply within 0 seconds. Please try again. (timeout)");
  });

  it("reports an abort from outside as aborted", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((_url: string, init: RequestInit) => new Promise((_res, rej) => init.signal?.addEventListener("abort", () => rej(new DOMException("aborted", "AbortError"))))),
    );
    const ctrl = new AbortController();
    const p = ask("q", "en", { ...opts, signal: ctrl.signal });
    ctrl.abort();
    expect(await p).toMatchObject({ ok: false, error: { kind: "aborted" } });
  });

  it("maps a network failure", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const out = await ask("q", "en", opts);
    expect(out).toMatchObject({ ok: false, error: { kind: "network", message: "Failed to fetch" } });
    expect(toTurnResult(out, en).answer).toBe(`${en.errNetwork} (Failed to fetch)`);
  });

  it("treats an unknown status as an error, never as an answer", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json({ ...good, status: "maybe" })));
    const out = await ask("q", "en", opts);
    expect(out).toMatchObject({ ok: false, error: { kind: "bad_status", status: "maybe" } });
    expect(toTurnResult(out, en).status).toBe("error");
  });

  it.each([
    ["no answer", { ...good, answer: undefined }],
    ["sources not a list", { ...good, sources: "none" }],
    ["a source without file", { ...good, sources: [{ id: 1, page: 2 }] }],
    ["not an object", ["answer"]],
    ["empty answer text (E5)", { ...good, answer: "  \n " }],
    ["empty clarify text (E5)", { ...good, status: "clarify", answer: "" }],
    ["empty not_found text (E5)", { ...good, status: "not_found", answer: " " }],
  ])("treats a malformed reply as an error: %s", async (_name, body) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(body)));
    expect(await ask("q", "en", opts)).toMatchObject({ ok: false, error: { kind: "malformed" } });
  });

  it("treats a body that is not JSON as malformed", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("<html>", { status: 200 })));
    expect(await ask("q", "en", opts)).toMatchObject({ ok: false, error: { kind: "malformed", reason: "the reply is not JSON" } });
  });

  it("takes the API address from ?api=, else the page origin", () => {
    expect(apiBaseFrom({ search: "?api=http://h:8780/", origin: "http://o" })).toBe("http://h:8780");
    expect(apiBaseFrom({ search: "?lang=de", origin: "http://o:1" })).toBe("http://o:1");
  });
});

describe("error sentences (E3)", () => {
  const cases: [Parameters<typeof errorSentence>[1], string, string][] = [
    [{ kind: "timeout", timeoutMs: 60000 }, "No reply within 60 seconds. Please try again.", "timeout"],
    [{ kind: "network", message: "Failed to fetch" }, en.errNetwork, "Failed to fetch"],
    [{ kind: "http", status: 503, detail: "The model service did not answer." }, en.errUnavailable, "HTTP 503: The model service did not answer."],
    [{ kind: "http", status: 422, detail: "The question is empty." }, en.errRejected, "HTTP 422: The question is empty."],
    [{ kind: "http", status: 500 }, en.errHttp, "HTTP 500"],
    [{ kind: "bad_status", status: "maybe" }, en.errUnreadable, 'unknown status "maybe"'],
    [{ kind: "malformed", reason: "empty answer text" }, en.errUnreadable, "malformed reply: empty answer text"],
    [{ kind: "interrupted" }, en.errInterrupted, "interrupted"],
    [{ kind: "aborted" }, en.errStopped, "stopped"],
  ];
  it.each(cases)("%j has its own sentence and keeps the reason in brackets", (error, sentence, reason) => {
    expect(errorSentence(en, error)).toBe(sentence);
    expect(errorReason(error)).toBe(reason);
    expect(errorText(en, error)).toBe(`${sentence} (${reason})`);
  });
  it("gives every kind a different sentence, in every language", () => {
    for (const dict of Object.values(DICTS)) {
      const sentences = new Set(cases.map(([e]) => errorSentence(dict, e)).filter((_x, i) => i !== 6)); // bad_status and malformed share one
      expect(sentences.size).toBe(cases.length - 1);
    }
    expect(errorSentence(DICTS.de, { kind: "timeout", timeoutMs: 60000 })).toContain("60 Sekunden");
  });
  it("keeps a long server detail out of the bracket", () => {
    expect(errorReason({ kind: "http", status: 500, detail: "x".repeat(MAX_DETAIL + 1) })).toBe("HTTP 500");
  });
});
