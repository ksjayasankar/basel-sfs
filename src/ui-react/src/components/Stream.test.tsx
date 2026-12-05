import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { resetStreamSupport } from "../api/stream";
import { I18nProvider } from "../i18n/I18nProvider";

vi.mock("../scene/scene3d.js", () => ({
  create: () => {
    throw new Error("WebGL unavailable");
  },
}));

// ---------- fixtures (test-only) ----------
const API = "http://api.test";
const finalReply = { status: "answer", answer: "Final text 300 mm [1]", sources: [{ id: 1, file: "Sheet XY | EN | V1", page: 2 }], response_time_ms: 9000, llm_used: true, result: {} };
const clarifyReply = { status: "clarify", answer: "Which deck: steel, concrete or timber?", sources: [], response_time_ms: 3000, llm_used: true, result: {} };
const enc = new TextEncoder();

/** A fake server with POST /ask/stream: each request gets a body the test writes line by line. */
function streamServer() {
  const streams: { question: string; push: (ev: unknown) => Promise<void>; finish: (reply: unknown) => Promise<void> }[] = [];
  const fn = vi.fn((url: string, init: RequestInit) => {
    if (!url.endsWith("/ask/stream")) throw new Error(`unexpected ${url}`);
    let ctrl!: ReadableStreamDefaultController<Uint8Array>;
    const body = new ReadableStream<Uint8Array>({ start: (c) => void (ctrl = c) });
    const push = async (ev: unknown) => {
      await act(async () => {
        try {
          ctrl.enqueue(enc.encode(JSON.stringify(ev) + "\n"));
        } catch {
          /* cancelled by the client */
        }
        await new Promise((r) => setTimeout(r, 0));
      });
    };
    streams.push({
      question: JSON.parse(String(init.body)).question,
      push,
      finish: async (reply) => {
        await push({ event: "final", reply });
        try {
          ctrl.close();
        } catch {
          /* the client cancels the stream after the final line */
        }
      },
    });
    return Promise.resolve(new Response(body, { status: 200, headers: { "Content-Type": "application/x-ndjson; charset=utf-8" } }));
  });
  vi.stubGlobal("fetch", fn);
  return { fn, streams, last: () => streams[streams.length - 1]! };
}

function setMotion(reduce: boolean) {
  window.matchMedia = ((q: string) => ({
    matches: q.includes("reduce") ? reduce : q.includes("pointer: fine"),
    media: q,
    onchange: null,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent: () => false,
  })) as typeof window.matchMedia;
}

const renderApp = () =>
  render(
    <I18nProvider initial="en">
      <App apiBase={API} />
    </I18nProvider>,
  );
const $ = (sel: string) => document.querySelector(sel) as HTMLElement | null;
const input = () => $("#input") as HTMLTextAreaElement;
const stored = () => JSON.parse(localStorage.getItem("sfs.chats") ?? "[]");

beforeEach(() => {
  resetStreamSupport();
  vi.spyOn(console, "warn").mockImplementation(() => {});
  setMotion(true);
  history.replaceState(null, "", "/");
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("streamed answers", () => {
  it("shows stages, the growing draft, a reset, then the final reply at once", async () => {
    setMotion(false); // the word-by-word reveal would be on: it must not run after a draft
    const s = streamServer();
    const user = userEvent.setup();
    renderApp();
    await user.type(input(), "How long?{Enter}");
    expect($(".typing .typing-text")?.textContent).toBe("Searching documents…");
    expect($(".typing .elapsed")?.textContent).toBe("0 s");

    await s.last().push({ event: "stage", stage: "search" });
    expect($(".typing-text")?.textContent).toBe("Reading the question and searching the documents…");
    await s.last().push({ event: "stage", stage: "rank" });
    expect($(".typing-text")?.textContent).toBe("Ranking the pages found…");
    await s.last().push({ event: "stage", stage: "write" });
    expect($(".typing-text")?.textContent).toBe("Writing the answer…");

    await s.last().push({ event: "delta", text: "First draft [1] " });
    await s.last().push({ event: "delta", text: "grows" });
    expect($(".typing")).toBeNull();
    expect($(".meta .status.draft")?.textContent).toBe("Draft – sources are still being checked");
    expect($(".answer-text.draft-text")?.textContent).toBe("First draft [1] grows");
    expect($(".cite")).toBeNull(); // marks stay plain text in the draft
    expect($(".src")).toBeNull();
    expect($(".copy")).toBeNull();
    expect($(".status.answer")).toBeNull();
    // the draft is never stored and never announced
    expect(stored()[0].turns[0].res).toBeNull();
    expect(JSON.stringify(stored())).not.toContain("First draft");
    expect($("#announce")?.textContent).toBe("");

    await s.last().push({ event: "reset" });
    expect($(".draft-text")).toBeNull();
    expect($(".typing-text")?.textContent).toBe("Writing the answer…");
    await s.last().push({ event: "delta", text: "Second draft" });
    expect($(".draft-text")?.textContent).toBe("Second draft");
    await s.last().push({ event: "stage", stage: "check" });
    expect($(".meta .status.draft")).not.toBeNull();

    await s.last().finish(finalReply);
    // final text in place at once (no reveal after a streamed draft), with citation and source
    expect($(".meta .status")?.textContent).toBe("Answer found");
    expect($(".answer-text")?.textContent).toBe("Final text 300 mm 1");
    expect($(".answer-text .cite")).not.toBeNull();
    expect($(".src")).not.toBeNull();
    expect($(".draft-text")).toBeNull();
    expect(stored()[0].turns[0].res.answer).toBe(finalReply.answer);
    expect(JSON.stringify(stored())).not.toContain("Second draft");
    expect($("#announce")?.textContent).toBe(`Answer found. ${finalReply.answer}`);
  });

  it("counts the seconds since the question was sent, once per second", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "performance"] });
    const s = streamServer();
    renderApp();
    fireEvent.change(input(), { target: { value: "Q" } });
    fireEvent.submit($("#form")!);
    expect($(".elapsed")?.textContent).toBe("0 s");
    act(() => vi.advanceTimersByTime(1000));
    expect($(".elapsed")?.textContent).toBe("1 s");
    act(() => vi.advanceTimersByTime(11000));
    expect($(".elapsed")?.textContent).toBe("12 s");
    vi.useRealTimers();
    await s.last().push({ event: "delta", text: "draft" });
    expect($(".meta .elapsed")).not.toBeNull(); // the counter stays next to the draft chip
  });

  it("falls back to /ask on 404 with the waiting text and the counter, and does not try the stream again", async () => {
    const pending: ((r: Response) => void)[] = [];
    const fn = vi.fn((url: string) =>
      url.endsWith("/ask/stream") ? Promise.resolve(new Response("", { status: 404 })) : new Promise<Response>((r) => pending.push(r)),
    );
    vi.stubGlobal("fetch", fn);
    const user = userEvent.setup();
    renderApp();
    await user.type(input(), "One{Enter}");
    await waitFor(() => expect(pending).toHaveLength(1));
    expect($(".typing-text")?.textContent).toBe("Searching documents…");
    expect($(".typing .elapsed")).not.toBeNull();
    await act(async () => pending[0]!(new Response(JSON.stringify(finalReply), { status: 200 })));
    expect($(".meta .status")?.textContent).toBe("Answer found");
    await user.type(input(), "Two{Enter}");
    await waitFor(() => expect(pending).toHaveLength(2));
    expect(fn.mock.calls.map((c) => c[0])).toEqual([`${API}/ask/stream`, `${API}/ask`, `${API}/ask`]);
    await act(async () => pending[1]!(new Response(JSON.stringify(finalReply), { status: 200 })));
  });

  it("shows the current state after leaving and coming back, and stores the reply in its own chat", async () => {
    const s = streamServer();
    const user = userEvent.setup();
    renderApp();
    await user.type(input(), "Long one{Enter}");
    await s.last().push({ event: "stage", stage: "write" });
    await s.last().push({ event: "delta", text: "Half way" });
    await user.click($("#new-chat")!);
    expect($(".draft-text")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Long one" }));
    expect($(".draft-text")?.textContent).toBe("Half way");
    await user.click($("#new-chat")!);
    await s.last().finish(finalReply);
    expect(($("#welcome") as HTMLElement).hidden).toBe(false);
    expect($("#thread .turn")).toBeNull();
    expect(stored()[0].turns[0].res.status).toBe("answer");
    await user.click(screen.getByRole("button", { name: "Long one" }));
    expect($(".meta .status")?.textContent).toBe("Answer found");
  });

  it("shows a stream error line as the error state, and retries through the stream", async () => {
    const s = streamServer();
    const user = userEvent.setup();
    renderApp();
    await user.type(input(), "Q{Enter}");
    await s.last().push({ event: "delta", text: "partial" });
    await s.last().push({ event: "error", status: 503, detail: "gateway down" });
    expect($(".meta .status")?.textContent).toBe("Error");
    expect($(".answer-text")?.textContent).toContain("(HTTP 503: gateway down)");
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(s.streams).toHaveLength(2);
    expect(s.last().question).toBe("Q");
    await s.last().finish(finalReply);
    expect($(".meta .status")?.textContent).toBe("Answer found");
  });
});

describe("scroll while streaming", () => {
  it("follows the growing draft only at the bottom and does not move on the final reply", async () => {
    const s = streamServer();
    const user = userEvent.setup();
    renderApp();
    const sc = $("#scroll")!;
    let height = 2000;
    Object.defineProperty(sc, "scrollHeight", { configurable: true, get: () => height });
    Object.defineProperty(sc, "clientHeight", { configurable: true, value: 500 });
    await user.type(input(), "Q{Enter}");
    sc.scrollTop = 1500; // at the bottom
    fireEvent.scroll(sc);
    height = 2100;
    await s.last().push({ event: "delta", text: "grows" });
    expect(sc.scrollTop).toBe(2100); // followed
    sc.scrollTop = 300; // the user scrolls up to read
    fireEvent.scroll(sc);
    height = 2400;
    await s.last().push({ event: "delta", text: " more" });
    expect(sc.scrollTop).toBe(300); // left where the user is
    sc.scrollTop = 1900;
    fireEvent.scroll(sc);
    height = 2600;
    await s.last().finish(finalReply);
    expect(sc.scrollTop).toBe(1900); // the final reply replaces the draft without a jump
  });
});

describe("reply to a clarifying question", () => {
  it("sends the chain, shows only the typed text with a note, stores the sent text, and retry sends the same", async () => {
    const s = streamServer();
    const user = userEvent.setup();
    const view = renderApp();
    await user.type(input(), "Which screw?{Enter}");
    expect(s.last().question).toBe("Which screw?");
    await s.last().finish(clarifyReply);
    expect($(".meta .status")?.textContent).toBe("Needs clarification");

    await user.type(input(), "Steel deck{Enter}");
    expect(s.last().question).toBe("Which screw?\nSteel deck");
    const bubbles = document.querySelectorAll(".turn .bubble");
    expect(bubbles[1]?.textContent).toBe("Steel deck");
    expect(document.querySelectorAll(".sent-note")).toHaveLength(1);
    expect($(".turn:nth-child(2) .sent-note")?.textContent).toBe("Sent together with the previous question");
    expect(stored()[0].turns[1]).toMatchObject({ q: "Steel deck", sent: "Which screw?\nSteel deck" });
    expect(stored()[0].turns[0].sent).toBeUndefined();
    await s.last().push({ event: "error", status: 500 });

    // after a failed reply the chain still holds; retry sends exactly the stored text
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(s.last().question).toBe("Which screw?\nSteel deck");
    await s.last().finish(finalReply);

    // after an answer the next input stands alone again
    await user.type(input(), "Something else{Enter}");
    expect(s.last().question).toBe("Something else");
    await s.last().finish(finalReply);
    expect(document.querySelectorAll(".sent-note")).toHaveLength(1);

    // the note survives a reload
    view.unmount();
    renderApp();
    await user.click(screen.getByRole("button", { name: "Which screw?" }));
    expect(document.querySelectorAll(".sent-note")).toHaveLength(1);
  });

  it("keeps stored chats without the sent field as before", async () => {
    localStorage.setItem("sfs.chats", JSON.stringify([{ id: "a", title: "Old", turns: [{ q: "Old", res: { ...clarifyReply } }] }]));
    const s = streamServer();
    const user = userEvent.setup();
    renderApp();
    await user.click(screen.getByRole("button", { name: "Old" }));
    expect($(".sent-note")).toBeNull();
    await user.type(input(), "Steel{Enter}");
    expect(s.last().question).toBe("Old\nSteel");
    await s.last().finish(finalReply);
  });

  it("never chains in the batch run", async () => {
    const fn = vi.fn((url: string, init: RequestInit) => {
      void init;
      return Promise.resolve(new Response(JSON.stringify(url.endsWith("/ask") ? clarifyReply : {}), { status: 200 }));
    });
    vi.stubGlobal("fetch", fn);
    const user = userEvent.setup();
    history.replaceState(null, "", "/#batch");
    renderApp();
    await user.type($("#batch-input")!, "One?{Enter}Two?");
    await user.click($("#batch-run")!);
    await waitFor(() => expect($("#batch-progress")?.textContent).toBe("2 of 2 done"));
    expect(fn.mock.calls.map((c) => [c[0], JSON.parse(String(c[1].body)).question])).toEqual([
      [`${API}/ask`, "One?"],
      [`${API}/ask`, "Two?"],
    ]);
  });
});
