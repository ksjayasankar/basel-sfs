import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { resetStreamSupport } from "./api/stream";
import { I18nProvider } from "./i18n/I18nProvider";

// no WebGL in jsdom: the welcome falls back to its text form (the 3D stage is tested in Welcome.test.tsx)
vi.mock("./scene/scene3d.js", () => ({
  create: () => {
    throw new Error("WebGL unavailable");
  },
}));

// ---------- fixtures (test-only) ----------
const API = "http://api.test";
const answerReply = {
  status: "answer",
  answer: "The XY-6,1 comes up to 300 mm [1]",
  sources: [{ id: 1, file: "Sheet XY | EN | V1", page: 2, url: `${API}/page-image/4/2` }],
  response_time_ms: 1400,
  llm_used: true,
  result: { status: "answer" },
};
const notFoundReply = { status: "not_found", answer: "That is not documented.", sources: [], response_time_ms: 80, llm_used: false, result: {} };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

/** fetch whose replies the test releases one by one. */
function deferredFetch() {
  const pending: { resolve: (r: Response) => void; body: { question: string; language: string } }[] = [];
  // the chat tries POST /ask/stream first: this fake server has no stream route (404), so /ask answers
  // (the streamed path is tested in components/Stream.test.tsx)
  const stub = vi.fn((url: string, init: RequestInit) => (url.endsWith("/ask/stream") ? Promise.resolve(new Response("", { status: 404 })) : fn(url, init)));
  const fn = vi.fn(
    (_url: string, init: RequestInit) =>
      new Promise<Response>((resolve, reject) => {
        const entry = { resolve, body: JSON.parse(String(init.body)) };
        pending.push(entry);
        init.signal?.addEventListener("abort", () => {
          pending.splice(pending.indexOf(entry), 1);
          reject(new DOMException("aborted", "AbortError"));
        });
      }),
  );
  vi.stubGlobal("fetch", stub);
  return {
    fn, // the /ask requests only
    pending,
    async reply(body: unknown, status = 200) {
      const next = pending.shift();
      if (!next) throw new Error("no request pending");
      await act(async () => next.resolve(json(body, status)));
    },
  };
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

const renderApp = (lang: "de" | "en" | "fr" | "it" = "en") =>
  render(
    <I18nProvider initial={lang}>
      <App apiBase={API} />
    </I18nProvider>,
  );

const $ = (sel: string) => document.querySelector(sel);
const input = () => document.querySelector("#input") as HTMLTextAreaElement;

beforeEach(() => {
  resetStreamSupport();
  vi.spyOn(console, "warn").mockImplementation(() => {});
  setMotion(true);
  history.replaceState(null, "", "/");
});
afterEach(() => vi.unstubAllGlobals());

describe("chat", () => {
  it("shows bubble and typing indicator, then status, answer, citation and source card", async () => {
    const f = deferredFetch();
    const user = userEvent.setup();
    renderApp();
    await waitFor(() => expect($("#welcome")?.classList.contains("no3d")).toBe(true));
    expect(screen.getByText("Live · http://api.test", { selector: ".top-mode" })).toBeTruthy();

    await user.type(input(), "How long is it?{Enter}");
    expect($(".turn .msg.user .bubble")?.textContent).toBe("How long is it?");
    expect($(".typing")?.textContent).toContain("Searching documents");
    expect(($("#send") as HTMLButtonElement).disabled).toBe(true);
    expect((input() as HTMLTextAreaElement).value).toBe("");
    expect(($("#welcome") as HTMLElement).hidden).toBe(true);
    expect($("#top-title")?.textContent).toBe("How long is it?");
    expect(f.pending[0]?.body).toEqual({ question: "How long is it?", language: "en" });

    await f.reply(answerReply);
    expect($(".typing")).toBeNull();
    expect($(".meta .status")?.textContent).toBe("Answer found");
    expect($(".meta .status")?.classList.contains("answer")).toBe(true);
    expect($(".meta")?.textContent).toContain("1.4 s");
    expect($(".answer-text")?.textContent).toBe("The XY-6,1 comes up to 300 mm 1");
    expect($(".answer-text .nw")?.textContent).toBe("XY-6,1");
    expect($(".answer-text .cite")?.textContent).toBe("1");
    expect($(".src .file")?.textContent).toBe("Sheet XY | EN | V1");
    expect($(".src .pg")?.textContent).toBe("p. 2");
    expect($(".src .ref")?.textContent).toBe("Sheet XY | EN | V1, p. 2");
    const link = $(".src a") as HTMLAnchorElement;
    expect(link.href).toBe(`${API}/page-image/4/2`);
    expect(link.target).toBe("_blank");
    expect(($("#send") as HTMLButtonElement).disabled).toBe(false);
  });

  it("opens, scrolls to and flashes the source card from its citation button", async () => {
    const f = deferredFetch();
    const scrolled = vi.fn();
    Element.prototype.scrollIntoView = scrolled;
    const user = userEvent.setup();
    renderApp();
    await user.type(input(), "Q{Enter}");
    await f.reply(answerReply);
    const head = $(".src-head") as HTMLButtonElement;
    expect(head.getAttribute("aria-expanded")).toBe("false");
    await user.click($(".cite") as HTMLElement);
    expect(head.getAttribute("aria-expanded")).toBe("true");
    expect($(".src")?.classList.contains("open")).toBe(true);
    expect($(".src")?.classList.contains("flash")).toBe(true);
    expect(scrolled).toHaveBeenCalledWith({ behavior: "auto", block: "nearest" });
    await user.click(head);
    expect(head.getAttribute("aria-expanded")).toBe("false");
    // @ts-expect-error clean up the stub
    delete Element.prototype.scrollIntoView;
  });

  it("shows a not_found reply with the no-sources line and the no-LLM note", async () => {
    const f = deferredFetch();
    const user = userEvent.setup();
    renderApp();
    await user.type(input(), "Price?{Enter}");
    await f.reply(notFoundReply);
    expect($(".meta .status")?.textContent).toBe("Not documented");
    expect($(".meta .status")?.classList.contains("not_found")).toBe(true);
    expect($(".meta")?.textContent).toContain("80 ms");
    expect($(".meta")?.textContent).toContain("instant – no LLM call");
    expect($(".sources .none")?.textContent).toBe("No source in the documents supports an answer.");
    expect($(".cite")).toBeNull();
  });

  it("shows an error reply without a sources block", async () => {
    const f = deferredFetch();
    const user = userEvent.setup();
    renderApp();
    await user.type(input(), "Q{Enter}");
    await f.reply({ detail: "gateway down" }, 503);
    expect($(".meta .status")?.textContent).toBe("Error");
    expect($(".meta .status")?.classList.contains("error")).toBe(true);
    expect($(".answer-text")?.textContent).toBe(
      "The service is temporarily unavailable: the language model did not answer. Please try again in a moment. (HTTP 503: gateway down)",
    );
    expect($(".sources")).toBeNull();
  });

  it("shows a reply with an unknown status as an error, not as an answer", async () => {
    const f = deferredFetch();
    const user = userEvent.setup();
    renderApp();
    await user.type(input(), "Q{Enter}");
    await f.reply({ ...answerReply, status: "maybe" });
    expect($(".meta .status")?.textContent).toBe("Error");
    expect($(".sources")).toBeNull();
  });

  it("reveals the answer word by word when motion is allowed", async () => {
    setMotion(false);
    const f = deferredFetch();
    const user = userEvent.setup();
    renderApp();
    await user.type(input(), "Q{Enter}");
    await f.reply(answerReply);
    expect($(".meta .status")?.textContent).toBe("Answer found");
    await waitFor(() => expect($(".answer-text .cite")).not.toBeNull());
    expect($(".answer-text")?.textContent).toBe("The XY-6,1 comes up to 300 mm 1");
  });

  it("ignores empty input and keeps Shift+Enter as a new line", async () => {
    const f = deferredFetch();
    const user = userEvent.setup();
    renderApp();
    await user.type(input(), "   {Enter}");
    await user.type(input(), "a{Shift>}{Enter}{/Shift}b");
    expect(f.fn).not.toHaveBeenCalled();
    expect((input() as HTMLTextAreaElement).value).toBe("   a\nb");
  });

  it("sends an example question on click", async () => {
    const f = deferredFetch();
    const user = userEvent.setup();
    renderApp();
    const first = document.querySelector(".chips .ex") as HTMLButtonElement;
    await user.click(first);
    expect(f.pending[0]?.body.question).toBe(first.dataset.q);
    expect(document.querySelectorAll(".chips .group-label")).toHaveLength(2);
  });
});

describe("language", () => {
  it("switches every text, stores the choice and sets the document language", async () => {
    const user = userEvent.setup();
    renderApp("en");
    expect(document.documentElement.lang).toBe("en");
    await user.click(screen.getByRole("button", { name: "DE" }));
    expect(document.documentElement.lang).toBe("de");
    expect(localStorage.getItem("sfs.lang")).toBe("de");
    expect(input().getAttribute("placeholder")).toMatch(/^Frage zu/);
    expect($("#send")?.getAttribute("aria-label")).toBe("Senden");
    expect($("#top-title")?.textContent).toBe("Neuer Chat");
    expect(screen.getByRole("button", { name: "DE" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "EN" }).getAttribute("aria-pressed")).toBe("false");
    expect($(".langs")?.getAttribute("aria-label")).toBe("Sprache");
  });
});

describe("history", () => {
  it("stores a chat, reopens it and deletes it", async () => {
    const f = deferredFetch();
    const user = userEvent.setup();
    renderApp();
    expect($(".h-empty")?.textContent).toBe("No chats yet");
    await user.type(input(), "First question{Enter}");
    await f.reply(answerReply);
    const stored = JSON.parse(localStorage.getItem("sfs.chats") ?? "[]");
    expect(stored).toHaveLength(1);
    expect(stored[0].title).toBe("First question");
    expect(stored[0].turns[0]).toMatchObject({ q: "First question", res: { status: "answer", answer: answerReply.answer } });
    expect(stored[0].turns[0].res.result).toBeUndefined();
    expect($(".h-item")?.classList.contains("active")).toBe(true);

    await user.click($("#new-chat") as HTMLElement);
    expect(($("#welcome") as HTMLElement).hidden).toBe(false);
    expect($(".h-item")?.classList.contains("active")).toBe(false);

    await user.click(screen.getByRole("button", { name: "First question" }));
    expect($(".turn .bubble")?.textContent).toBe("First question");
    expect($(".meta .status")?.textContent).toBe("Answer found");

    await user.click(screen.getByRole("button", { name: "Delete chat" }));
    expect($(".h-empty")?.textContent).toBe("No chats yet");
    expect(($("#welcome") as HTMLElement).hidden).toBe(false);
    expect(JSON.parse(localStorage.getItem("sfs.chats") ?? "[]")).toEqual([]);
  });

  it("reads chats stored by v1", async () => {
    localStorage.setItem(
      "sfs.chats",
      JSON.stringify([{ id: "abc", title: "Old one", turns: [{ q: "Old one", res: { status: "clarify", answer: "Which deck?", sources: [], response_time_ms: 900, llm_used: true } }] }]),
    );
    const user = userEvent.setup();
    renderApp();
    await user.click(screen.getByRole("button", { name: "Old one" }));
    expect($(".meta .status")?.textContent).toBe("Needs clarification");
  });

  it("stores a late reply in its own chat, not in the one open now", async () => {
    const f = deferredFetch();
    const user = userEvent.setup();
    renderApp();
    await user.type(input(), "Slow one{Enter}");
    await user.click($("#new-chat") as HTMLElement);
    await f.reply(answerReply);
    expect(($("#welcome") as HTMLElement).hidden).toBe(false);
    expect(($("#thread") as HTMLElement).querySelector(".turn")).toBeNull();
    const stored = JSON.parse(localStorage.getItem("sfs.chats") ?? "[]");
    expect(stored[0].turns[0].res.status).toBe("answer");
    await user.click(screen.getByRole("button", { name: "Slow one" }));
    expect($(".meta .status")?.textContent).toBe("Answer found");
  });
});

describe("addresses", () => {
  it("sends ?q= on arrival and removes it from the address", async () => {
    history.replaceState(null, "", "/?lang=en&q=Deep%20link%3F");
    const f = deferredFetch();
    renderApp();
    await waitFor(() => expect(f.fn).toHaveBeenCalledTimes(1));
    expect(f.pending[0]?.body.question).toBe("Deep link?");
    expect(location.search).toBe("?lang=en");
    expect($(".turn .bubble")?.textContent).toBe("Deep link?");
  });

  it("opens the batch view from #batch and keeps the hash in step", async () => {
    history.replaceState(null, "", "/#batch");
    const user = userEvent.setup();
    renderApp();
    expect($("#view-batch")?.classList.contains("active")).toBe(true);
    expect($("#top-title")?.textContent).toBe("Batch run");
    expect($('[data-view="batch"]')?.getAttribute("aria-current")).toBe("true");
    await user.click($('[data-view="chat"]') as HTMLElement);
    expect(location.hash).toBe("");
    expect($("#view-chat")?.classList.contains("active")).toBe(true);
  });

  it("opens and closes the drawer with the menu, the scrim and Escape", async () => {
    const user = userEvent.setup();
    renderApp();
    await user.click($("#menu") as HTMLElement);
    expect(document.body.classList.contains("nav-open")).toBe(true);
    await user.click($("#scrim") as HTMLElement);
    expect(document.body.classList.contains("nav-open")).toBe(false);
    await user.click($("#menu") as HTMLElement);
    await user.keyboard("{Escape}");
    expect(document.body.classList.contains("nav-open")).toBe(false);
  });
});

describe("batch run", () => {
  // changed in edge-case round 1 (E6): Stop aborts the question in flight; that row and the rows not reached
  // leave the table, so the table and the exports hold the same rows
  it("runs in order, marks a failed row, stops at once, and exports exactly the rows shown", async () => {
    const f = deferredFetch();
    const blobs: Blob[] = [];
    URL.createObjectURL = vi.fn((b: Blob) => {
      blobs.push(b);
      return "blob:x";
    });
    URL.revokeObjectURL = vi.fn();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const user = userEvent.setup();
    history.replaceState(null, "", "/#batch");
    renderApp();
    const csvBtn = $("#batch-csv") as HTMLButtonElement;
    const jsonBtn = $("#batch-json") as HTMLButtonElement;
    expect(csvBtn.disabled && jsonBtn.disabled).toBe(true);

    await user.type($("#batch-input") as HTMLElement, "One?{Enter}Two?{Enter}Three?{Enter}Four?");
    await user.click($("#batch-run") as HTMLElement);
    expect($("#batch-run")?.textContent).toBe("Stop");
    expect($("#batch-progress")?.textContent).toBe("0 of 4 done");
    expect(f.pending[0]?.body.question).toBe("One?");

    await f.reply(answerReply);
    expect($("#batch-progress")?.textContent).toBe("1 of 4 done");
    expect(csvBtn.disabled).toBe(true); // no export while running (E6d)
    await f.reply({ detail: "boom" }, 500);
    expect($("#batch-progress")?.textContent).toBe("2 of 4 done");
    expect(f.pending[0]?.body.question).toBe("Three?");
    await user.click($("#batch-run") as HTMLElement); // stop: the third question is aborted at once
    await waitFor(() => expect($("#batch-run")?.textContent).toBe("Run all →"));
    expect(f.pending).toHaveLength(0);
    expect(f.fn).toHaveBeenCalledTimes(3);
    expect($("#batch-progress")?.textContent).toBe("Stopped: 2 of 4 done");

    const rows = document.querySelectorAll("#batch-body tr");
    expect(rows).toHaveLength(2);
    expect(within(rows[0] as HTMLElement).getByText("Answer found")).toBeTruthy();
    expect(rows[0]?.querySelector(".src-cell")?.textContent).toBe("Sheet XY | EN | V1, p. 2");
    expect(rows[1]?.querySelector(".status.error")?.textContent).toBe("Error");
    expect(rows[1]?.querySelector(".ans")?.textContent).toBe("The server reported an error. (HTTP 500: boom)");
    expect($("#sum-answer")?.textContent).toBe("1");
    expect($("#sum-failed")?.textContent).toBe("1");
    expect($("#batch-summary")?.classList.contains("has-failed")).toBe(true);
    expect($("#sum-time")?.textContent).toBe("1.4 s"); // only the row with a reply (E6b)

    await user.click(csvBtn);
    await user.click(jsonBtn);
    expect(click).toHaveBeenCalledTimes(2);
    const csv = await blobs[0]!.text();
    const bytes = new Uint8Array(await blobs[0]!.arrayBuffer());
    expect([...bytes.slice(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
    expect(csv.replace(/^\uFEFF/, "").split("\r\n")).toEqual([
      "ID,Question,Status,Answer,Sources,Response time (s)",
      `"1","One?","answer","${answerReply.answer}","Sheet XY | EN | V1, p. 2","1.4"`,
      expect.stringMatching(/^"2","Two\?","error","The server reported an error\. \(HTTP 500: boom\)","","\d+(\.\d+)?"$/),
    ]);
    const data = JSON.parse(await blobs[1]!.text());
    expect(data).toHaveLength(2);
    expect(Object.keys(data[0])).toEqual(["ID", "Question", "Status", "Answer", "Sources", "Response time (s)"]);
    expect(data[1].Status).toBe("error");
  });

  it("cannot start a second run, and editing or loading during a run does not change it (E6e)", async () => {
    const f = deferredFetch();
    const user = userEvent.setup();
    history.replaceState(null, "", "/#batch");
    renderApp();
    await user.type($("#batch-input") as HTMLElement, "One?{Enter}Two?");
    await user.click($("#batch-run") as HTMLElement);
    await user.clear($("#batch-input") as HTMLElement);
    await user.type($("#batch-input") as HTMLElement, "Other?");
    await user.upload($("#batch-file") as HTMLInputElement, new File(["X?\nY?\nZ?"], "new.txt"));
    await waitFor(() => expect(($("#batch-input") as HTMLTextAreaElement).value).toBe("X?\nY?\nZ?"));
    await f.reply(notFoundReply);
    await f.reply(notFoundReply);
    expect(f.fn).toHaveBeenCalledTimes(2);
    expect(f.fn.mock.calls.map((c) => JSON.parse(String(c[1].body)).question)).toEqual(["One?", "Two?"]);
    expect($("#batch-progress")?.textContent).toBe("2 of 2 done");
    expect([...document.querySelectorAll("#batch-body tr td:nth-child(2)")].map((td) => td.textContent)).toEqual(["One?", "Two?"]);
  });

  it("says so when a file is empty or cannot be read (E6f)", async () => {
    const user = userEvent.setup();
    history.replaceState(null, "", "/#batch");
    renderApp();
    await user.upload($("#batch-file") as HTMLInputElement, new File(["\uFEFF \n\n"], "empty.txt"));
    expect((await screen.findByRole("alert")).textContent).toBe("The file contains no questions.");
    const broken = new File(["x"], "broken.csv");
    broken.text = () => Promise.reject(new Error("unreadable"));
    await user.upload($("#batch-file") as HTMLInputElement, broken);
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("The file could not be read."));
    await user.type($("#batch-input") as HTMLElement, "A?");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("keeps the ids of a loaded file until the text is edited", async () => {
    const f = deferredFetch();
    const user = userEvent.setup();
    history.replaceState(null, "", "/#batch");
    renderApp();
    const file = new File(['{"ID": "Q-7", "Question": "Loaded?"}\n'], "set.jsonl", { type: "application/json" });
    await user.upload($("#batch-file") as HTMLInputElement, file);
    await waitFor(() => expect(($("#batch-input") as HTMLTextAreaElement).value).toBe("Loaded?"));
    await user.click($("#batch-run") as HTMLElement);
    await f.reply(notFoundReply);
    expect(document.querySelector("#batch-body td.num")?.textContent).toBe("Q-7");
    await user.type($("#batch-input") as HTMLElement, " edited");
    await user.click($("#batch-run") as HTMLElement);
    expect(document.querySelector("#batch-body td.num")?.textContent).toBe("1");
    await f.reply(notFoundReply);
  });
});

// ---------- edge cases round 1 ----------
const storeChat = (turns: unknown[]) => localStorage.setItem("sfs.chats", JSON.stringify([{ id: "c1", title: "Stored", turns }]));

describe("interrupted turns and retry (E1, E2)", () => {
  it("shows a turn left pending by a closed page as interrupted, not as typing", async () => {
    storeChat([{ q: "Left pending", res: null }]);
    const user = userEvent.setup();
    renderApp();
    await user.click(screen.getByRole("button", { name: "Stored" }));
    expect($(".typing")).toBeNull();
    expect($(".meta .status")?.textContent).toBe("Error");
    expect($(".answer-text")?.textContent).toBe("No reply arrived: the page was closed or reloaded while the question was running. (interrupted)");
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("asks the same question again in the same turn and stores the new result", async () => {
    storeChat([{ q: "Left pending", res: null }, { q: "Second", res: null }]);
    const f = deferredFetch();
    const user = userEvent.setup();
    renderApp();
    await user.click(screen.getByRole("button", { name: "Stored" }));
    const [first] = screen.getAllByRole("button", { name: "Retry" });
    first!.focus();
    await user.keyboard("{Enter}"); // keyboard reachable
    expect(f.pending[0]?.body.question).toBe("Left pending");
    const turns = document.querySelectorAll(".turn");
    expect(turns).toHaveLength(2);
    expect(turns[0]?.querySelector(".typing")).not.toBeNull();
    // one question at a time: the other retry and the send button wait
    expect((screen.getByRole("button", { name: "Retry" }) as HTMLButtonElement).disabled).toBe(true);
    expect(($("#send") as HTMLButtonElement).disabled).toBe(true);
    await f.reply(answerReply);
    expect(turns[0]?.querySelector(".meta .status")?.textContent).toBe("Answer found");
    expect(document.querySelectorAll(".turn")).toHaveLength(2);
    expect((screen.getByRole("button", { name: "Retry" }) as HTMLButtonElement).disabled).toBe(false);
    const stored = JSON.parse(localStorage.getItem("sfs.chats") ?? "[]");
    expect(stored[0].turns).toHaveLength(2);
    expect(stored[0].turns[0].res.status).toBe("answer");
    expect(stored[0].turns[1].res.error.kind).toBe("interrupted");
  });

  it("offers retry after a failed request too", async () => {
    const f = deferredFetch();
    const user = userEvent.setup();
    renderApp();
    await user.type(input(), "Q{Enter}");
    await f.reply({ detail: "down" }, 503);
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await f.reply(notFoundReply);
    expect($(".meta .status")?.textContent).toBe("Not documented");
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });
});

describe("error wording in every language (E3, E4)", () => {
  it.each([
    ["de", "Fehler", "Frage", "Der Server ist nicht erreichbar."],
    ["en", "Error", "Question", "The server cannot be reached."],
    ["fr", "Erreur", "Question", "Le serveur est injoignable."],
    ["it", "Errore", "Domanda", "Il server non è raggiungibile."],
  ] as const)("%s", async (lang, chip, label, sentence) => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const user = userEvent.setup();
    renderApp(lang);
    expect(input().getAttribute("aria-label")).toBe(label);
    await user.type(input(), "Q{Enter}");
    await waitFor(() => expect($(".meta .status")?.textContent).toBe(chip));
    expect($(".answer-text")?.textContent).toMatch(new RegExp(`^${sentence.replace(/\./g, "\\.")}.* \\(Failed to fetch\\)$`));
  });

  it("follows a language switch for a stored error", async () => {
    storeChat([{ q: "Slow", res: { status: "error", answer: "old text", sources: [], response_time_ms: 60000, error: { kind: "timeout", timeoutMs: 60000 } } }]);
    const user = userEvent.setup();
    renderApp();
    await user.click(screen.getByRole("button", { name: "Stored" }));
    expect($(".answer-text")?.textContent).toBe("No reply within 60 seconds. Please try again. (timeout)");
    await user.click(screen.getByRole("button", { name: "DE" }));
    expect($(".answer-text")?.textContent).toBe("Keine Antwort innerhalb von 60 Sekunden. Bitte versuchen Sie es erneut. (timeout)");
  });
});

describe("empty answers (E5)", () => {
  it.each(["answer", "clarify", "not_found"])("a %s reply without text is an error, not a green chip", async (status) => {
    const f = deferredFetch();
    const user = userEvent.setup();
    renderApp();
    await user.type(input(), "Q{Enter}");
    await f.reply({ ...answerReply, status, answer: "   " });
    expect($(".meta .status")?.textContent).toBe("Error");
    expect($(".answer-text")?.textContent).toBe("The server's reply could not be read. (malformed reply: empty answer text)");
  });
});

describe("long content (E8)", () => {
  it("keeps long questions, tokens, file names and many sources inside their boxes", async () => {
    const f = deferredFetch();
    const user = userEvent.setup();
    renderApp();
    const longQ = "x".repeat(3000);
    await user.click(input());
    await user.paste(longQ);
    await user.keyboard("{Enter}");
    expect($(".bubble")?.textContent).toBe(longQ);
    expect($(".h-item")?.getAttribute("title")).toBe(longQ.slice(0, 90));
    const longToken = "AB-" + "9".repeat(200);
    const longFile = "F".repeat(300);
    const sources = Array.from({ length: 40 }, (_, i) => ({ id: i + 1, file: i === 0 ? longFile : `Doc ${i + 1}`, page: i + 1 }));
    await f.reply({ ...answerReply, answer: `See ${longToken} https://example.test/${"a".repeat(300)} [1] [40]`, sources });
    expect($(".answer-text .nw")).toBeNull(); // too long to be a product code: may wrap
    expect(document.querySelectorAll(".src")).toHaveLength(40);
    expect(document.querySelectorAll(".answer-text .cite")).toHaveLength(2);
    expect($(".src .file")?.textContent).toBe(longFile);
    expect($(".src .ref")?.textContent).toBe(`${longFile}, p. 1`);
  });

  it("has the wrapping rules in the stylesheet", async () => {
    // read from disk (vitest runs in src/ui-react); a CSS import is emptied by the test runner
    const fs = (await import(/* @vite-ignore */ "node:" + "fs")) as { readFileSync: (p: string, e: string) => string };
    const css = fs.readFileSync("src/styles.css", "utf-8");
    for (const rule of [".src-inner .ref, .src-inner > div { overflow-wrap: anywhere; }", ".table-wrap td { overflow-wrap: anywhere; }", ".bubble {", "overflow-wrap: anywhere"]) {
      expect(css).toContain(rule);
    }
  });
});

describe("copy feedback (E9)", () => {
  afterEach(() => {
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined });
    // @ts-expect-error remove the stub
    delete document.execCommand;
  });
  it.each([
    [true, "Copied"],
    [false, "Copy failed"],
  ])("without the Clipboard API, the field method %s gives '%s'", async (works, label) => {
    const f = deferredFetch();
    const user = userEvent.setup(); // installs its own clipboard: remove it after
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined });
    document.execCommand = vi.fn(() => works);
    renderApp();
    await user.type(input(), "Q{Enter}");
    await f.reply(answerReply);
    await user.click(screen.getByRole("button", { name: "Copy" }));
    await waitFor(() => expect($(".copy span")?.textContent).toBe(label));
  });
});

describe("screen readers (E10)", () => {
  it("announces the finished reply, not the typing indicator", async () => {
    const f = deferredFetch();
    const user = userEvent.setup();
    renderApp();
    await user.type(input(), "Q{Enter}");
    const live = $("#announce") as HTMLElement;
    expect(live.getAttribute("aria-live")).toBe("polite");
    expect(live.textContent).toBe("");
    expect(document.querySelector(".msg-body[aria-live]")).toBeNull();
    await f.reply(notFoundReply);
    expect(live.textContent).toBe("Not documented. That is not documented.");
    expect(screen.getByRole("button", { name: "Copy" })).toBeTruthy();
  });
});

describe("page (E11) and storage (E12)", () => {
  it("names an inline favicon, so the page requests no icon file", async () => {
    const html = (await import("../index.html?raw")).default;
    expect(html).toMatch(/<link rel="icon" href="data:image\/svg\+xml,[^"]+">/);
  });

  it("works for the session when localStorage is unavailable", async () => {
    const original = Object.getOwnPropertyDescriptor(window, "localStorage")!;
    Object.defineProperty(window, "localStorage", {
      configurable: true,
      get() {
        throw new DOMException("denied", "SecurityError");
      },
    });
    try {
      const f = deferredFetch();
      const user = userEvent.setup();
      renderApp();
      await user.type(input(), "Q{Enter}");
      await f.reply(answerReply);
      expect($(".meta .status")?.textContent).toBe("Answer found");
      expect($(".h-item")?.textContent).toBe("Q");
      await user.click(screen.getByRole("button", { name: "DE" }));
      expect($(".meta .status")?.textContent).toBe("Antwort gefunden");
    } finally {
      Object.defineProperty(window, "localStorage", original);
    }
  });

  it("keeps the newest chats when the quota is exceeded", async () => {
    const realSet = Storage.prototype.setItem;
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, k: string, v: string) {
      if (k === "sfs.chats" && JSON.parse(v).length > 1) throw new DOMException("full", "QuotaExceededError");
      realSet.call(this, k, v);
    });
    const f = deferredFetch();
    const user = userEvent.setup();
    renderApp();
    await user.type(input(), "First{Enter}");
    await f.reply(answerReply);
    await user.click($("#new-chat") as HTMLElement);
    await user.type(input(), "Second{Enter}");
    await f.reply(answerReply);
    const stored = JSON.parse(localStorage.getItem("sfs.chats") ?? "[]");
    expect(stored.map((c: { title: string }) => c.title)).toEqual(["Second"]);
    expect(document.querySelectorAll(".h-item")).toHaveLength(2); // the session keeps both
  });
});
