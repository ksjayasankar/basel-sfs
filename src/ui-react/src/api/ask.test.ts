import { afterEach, describe, expect, it, vi } from "vitest";
import { apiBaseFrom, ask, errorText, toTurnResult } from "./ask";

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
    expect(toTurnResult(out, "x")).toEqual({ status: "answer", answer: good.answer, sources: good.sources, response_time_ms: 1400, llm_used: true });
  });

  it.each([422, 500, 503])("maps HTTP %i to an error with its detail", async (code) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json({ detail: "went wrong" }, code)));
    const out = await ask("q", "de", opts);
    expect(out).toMatchObject({ ok: false, error: { kind: "http", status: code, detail: "went wrong" } });
    const res = toTurnResult(out, "Backend down.");
    expect(res.status).toBe("error");
    expect(res.answer).toBe(`Backend down. (HTTP ${code})`);
    expect(res.sources).toEqual([]);
  });

  it("times out", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((_url: string, init: RequestInit) => new Promise((_res, rej) => init.signal?.addEventListener("abort", () => rej(new DOMException("aborted", "AbortError"))))),
    );
    const out = await ask("q", "en", { ...opts, timeoutMs: 20 });
    expect(out).toMatchObject({ ok: false, error: { kind: "timeout", timeoutMs: 20 } });
    if (!out.ok) expect(errorText("Down.", out.error)).toBe("Down. (timeout)");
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
    expect(toTurnResult(out, "Down.").answer).toBe("Down. (Failed to fetch)");
  });

  it("treats an unknown status as an error, never as an answer", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json({ ...good, status: "maybe" })));
    const out = await ask("q", "en", opts);
    expect(out).toMatchObject({ ok: false, error: { kind: "bad_status", status: "maybe" } });
    expect(toTurnResult(out, "Down.").status).toBe("error");
  });

  it.each([
    ["no answer", { ...good, answer: undefined }],
    ["sources not a list", { ...good, sources: "none" }],
    ["a source without file", { ...good, sources: [{ id: 1, page: 2 }] }],
    ["not an object", ["answer"]],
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
