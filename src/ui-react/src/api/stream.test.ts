import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { askStream, askStreamOnce, resetStreamSupport, STREAM_UNSUPPORTED } from "./stream";

// ---------- fixtures (test-only) ----------
const reply = { status: "answer", answer: "Größe 300 mm – ✓ [1]", sources: [{ id: 1, file: "Sheet XY | DE | V1", page: 2 }], response_time_ms: 8000, llm_used: true, result: {} };
const lines = [
  { event: "stage", stage: "search" },
  { event: "stage", stage: "rank" },
  { event: "stage", stage: "mystery" }, // unknown stage: ignored
  { event: "ping" }, // unknown event: ignored
  { event: "stage", stage: "write" },
  { event: "delta", text: "Erste Fassung: Länge " },
  { event: "reset" },
  { event: "delta", text: "Größe 300 mm " },
  { event: "delta", text: "– ✓" },
  { event: "stage", stage: "check" },
  { event: "final", reply },
];
const ndjson = (items: unknown[], trailingNewline = true) => items.map((l) => JSON.stringify(l)).join("\n") + (trailingNewline ? "\n" : "");
const enc = new TextEncoder();

/** A Response whose body delivers `chunks` (bytes) in order. */
const streamed = (chunks: Uint8Array[], status = 200) =>
  new Response(
    new ReadableStream<Uint8Array>({
      start(c) {
        for (const ch of chunks) c.enqueue(ch);
        c.close();
      },
    }),
    { status, headers: { "Content-Type": "application/x-ndjson; charset=utf-8" } },
  );

/** A body the test feeds by hand. */
function controlled() {
  let ctrl!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({ start: (c) => void (ctrl = c) });
  return {
    response: new Response(body, { status: 200 }),
    push: (text: string) => ctrl.enqueue(enc.encode(text)),
    close: () => ctrl.close(),
    fail: (e: Error) => ctrl.error(e),
  };
}

const opts = { apiBase: "http://api.test" };
function recorder() {
  const events: string[] = [];
  return {
    events,
    cb: {
      onStage: (s: string) => events.push(`stage:${s}`),
      onDelta: (t: string) => events.push(`delta:${t}`),
      onReset: () => events.push("reset"),
    },
  };
}

beforeEach(() => resetStreamSupport());
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("askStream: reading the NDJSON stream", () => {
  const bytes = enc.encode(ndjson(lines));
  const expected = ["stage:search", "stage:rank", "stage:write", "delta:Erste Fassung: Länge ", "reset", "delta:Größe 300 mm ", "delta:– ✓", "stage:check"];

  it("gives the same events and reply for a cut at every byte position (inside characters and lines)", async () => {
    for (let cut = 0; cut <= bytes.length; cut++) {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(streamed([bytes.slice(0, cut), bytes.slice(cut)])));
      const r = recorder();
      const out = await askStreamOnce("q", "de", { ...opts, ...r.cb });
      expect(r.events, `cut at ${cut}`).toEqual(expected);
      expect(out, `cut at ${cut}`).toMatchObject({ ok: true, reply: { status: "answer", answer: reply.answer } });
    }
  });

  it("reads one byte per chunk, and a last line without a line break", async () => {
    const one = enc.encode(ndjson(lines, false));
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(streamed([...one].map((b) => new Uint8Array([b])))));
    const r = recorder();
    const out = await askStreamOnce("q", "de", { ...opts, ...r.cb });
    expect(r.events).toEqual(expected);
    expect(out).toMatchObject({ ok: true, reply: { sources: reply.sources } });
  });

  it("posts the same body as /ask to /ask/stream", async () => {
    const fetchMock = vi.fn().mockResolvedValue(streamed([bytes]));
    vi.stubGlobal("fetch", fetchMock);
    await askStreamOnce("Wie lang?", "de", opts);
    expect(fetchMock).toHaveBeenCalledWith("http://api.test/ask/stream", expect.objectContaining({ method: "POST", body: JSON.stringify({ question: "Wie lang?", language: "de" }) }));
  });

  it("turns an error line into the typed http error", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(streamed([enc.encode(ndjson([{ event: "stage", stage: "search" }, { event: "error", status: 503, detail: "gateway down" }]))])));
    const r = recorder();
    expect(await askStreamOnce("q", "de", { ...opts, ...r.cb })).toMatchObject({ ok: false, error: { kind: "http", status: 503, detail: "gateway down" } });
    expect(r.events).toEqual(["stage:search"]);
  });

  it("returns an HTTP error before the stream as for /ask", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: "The question is empty." }), { status: 422 })));
    expect(await askStreamOnce("q", "de", opts)).toMatchObject({ ok: false, error: { kind: "http", status: 422, detail: "The question is empty." } });
  });

  it.each([
    ["a line that is not JSON", [`{"event":"stage","stage":"search"}\nnot json\n`], { kind: "malformed", reason: "a stream line is not JSON" }],
    ["a stream that ends without final", [ndjson([{ event: "stage", stage: "search" }, { event: "delta", text: "x" }])], { kind: "malformed", reason: "the stream ended without a reply" }],
    ["a final with an unknown status", [ndjson([{ event: "final", reply: { ...reply, status: "maybe" } }])], { kind: "bad_status", status: "maybe" }],
    ["a final with an empty answer", [ndjson([{ event: "final", reply: { ...reply, answer: " " } }])], { kind: "malformed", reason: "empty answer text" }],
  ])("treats %s as an error", async (_name, chunks, error) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(streamed(chunks.map((c) => enc.encode(c)))));
    expect(await askStreamOnce("q", "de", opts)).toMatchObject({ ok: false, error });
  });

  it("reports a connection broken while reading as a network error", async () => {
    const c = controlled();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(c.response));
    const p = askStreamOnce("q", "de", opts);
    c.push(ndjson([{ event: "stage", stage: "search" }]));
    c.fail(new TypeError("network error"));
    expect(await p).toMatchObject({ ok: false, error: { kind: "network", message: "network error" } });
  });

  it("stops on the abort signal", async () => {
    const c = controlled();
    vi.stubGlobal("fetch", vi.fn((_u: string, init: RequestInit) => Promise.resolve(c.response).then((r) => {
      init.signal?.addEventListener("abort", () => c.fail(new DOMException("aborted", "AbortError")));
      return r;
    })));
    const ctrl = new AbortController();
    const p = askStreamOnce("q", "de", { ...opts, signal: ctrl.signal });
    c.push(ndjson([{ event: "stage", stage: "search" }]));
    await new Promise((r) => setTimeout(r, 0));
    ctrl.abort();
    expect(await p).toMatchObject({ ok: false, error: { kind: "aborted" } });
  });
});

describe("askStream: the timeout is silence, not total time", () => {
  function abortable(c: ReturnType<typeof controlled>) {
    return vi.fn((_u: string, init: RequestInit) => {
      init.signal?.addEventListener("abort", () => c.fail(new DOMException("aborted", "AbortError")));
      return Promise.resolve(c.response);
    });
  }

  it("fails when no byte arrives for timeoutMs", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const c = controlled();
    vi.stubGlobal("fetch", abortable(c));
    const p = askStreamOnce("q", "de", { ...opts, timeoutMs: 1000 });
    await vi.advanceTimersByTimeAsync(10);
    c.push(ndjson([{ event: "stage", stage: "search" }]));
    await vi.advanceTimersByTimeAsync(999);
    await vi.advanceTimersByTimeAsync(5);
    expect(await p).toMatchObject({ ok: false, error: { kind: "timeout", timeoutMs: 1000 } });
  });

  it("never cuts a stream that keeps delivering", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const c = controlled();
    vi.stubGlobal("fetch", abortable(c));
    const p = askStreamOnce("q", "de", { ...opts, timeoutMs: 1000 });
    for (let i = 0; i < 10; i++) {
      await vi.advanceTimersByTimeAsync(600);
      c.push(ndjson([{ event: "delta", text: "x" }]));
    }
    await vi.advanceTimersByTimeAsync(600);
    c.push(ndjson([{ event: "final", reply }]));
    expect(await p).toMatchObject({ ok: true });
  });
});

describe("askStream: fallback to /ask", () => {
  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

  it.each([404, 405])("asks /ask on %i and does not try the stream again in this page session", async (code) => {
    const fetchMock = vi.fn((url: string) => Promise.resolve(url.endsWith("/stream") ? new Response("", { status: code }) : json(reply)));
    vi.stubGlobal("fetch", fetchMock);
    expect(await askStreamOnce("q", "de", opts)).toBe(STREAM_UNSUPPORTED);
    expect(await askStream("q", "de", opts)).toMatchObject({ ok: true, reply: { status: "answer" } });
    expect(await askStream("q2", "de", opts)).toMatchObject({ ok: true });
    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual(["http://api.test/ask/stream", "http://api.test/ask/stream", "http://api.test/ask", "http://api.test/ask"]);
  });

  it("does not retry any other failure through /ask", async () => {
    const fetchMock = vi.fn().mockResolvedValue(json({ detail: "boom" }, 500));
    vi.stubGlobal("fetch", fetchMock);
    expect(await askStream("q", "de", opts)).toMatchObject({ ok: false, error: { kind: "http", status: 500 } });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
