import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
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
  const fn = vi.fn((_url: string, init: RequestInit) => new Promise<Response>((resolve) => pending.push({ resolve, body: JSON.parse(String(init.body)) })));
  vi.stubGlobal("fetch", fn);
  return {
    fn,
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
const input = () => screen.getByLabelText("Question");

beforeEach(() => {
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
    expect($(".answer-text")?.textContent).toBe("The backend did not respond. Check that the server is running. (HTTP 503)");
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
  it("runs in order, stops, marks a failed row, and exports CSV and JSON", async () => {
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

    await user.type($("#batch-input") as HTMLElement, "One?{Enter}Two?{Enter}Three?");
    await user.click($("#batch-run") as HTMLElement);
    expect($("#batch-run")?.textContent).toBe("Stop");
    expect($("#batch-progress")?.textContent).toBe("0 of 3 done");
    expect(f.pending[0]?.body.question).toBe("One?");

    await f.reply(answerReply);
    expect($("#batch-progress")?.textContent).toBe("1 of 3 done");
    expect(csvBtn.disabled).toBe(false);
    await user.click($("#batch-run") as HTMLElement); // stop: the running question still finishes
    await f.reply({ detail: "boom" }, 500);
    expect(f.pending).toHaveLength(0);
    expect(f.fn).toHaveBeenCalledTimes(2);
    expect($("#batch-run")?.textContent).toBe("Run all →");
    expect($("#batch-progress")?.textContent).toBe("2 of 3 done");

    const rows = document.querySelectorAll("#batch-body tr");
    expect(within(rows[0] as HTMLElement).getByText("Answer found")).toBeTruthy();
    expect(rows[0]?.querySelector(".src-cell")?.textContent).toBe("Sheet XY | EN | V1, p. 2");
    expect(rows[1]?.querySelector(".status.error")?.textContent).toBe("Error");
    expect(rows[1]?.querySelector(".ans")?.textContent).toContain("(HTTP 500)");
    expect(rows[2]?.textContent).toContain("…");
    expect($("#sum-answer")?.textContent).toBe("1");
    expect($("#sum-nf")?.textContent).toBe("0");
    expect(($("#batch-summary") as HTMLElement).hidden).toBe(false);

    await user.click(csvBtn);
    await user.click(jsonBtn);
    expect(click).toHaveBeenCalledTimes(2);
    const csv = await blobs[0]!.text();
    const bytes = new Uint8Array(await blobs[0]!.arrayBuffer());
    expect([...bytes.slice(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
    expect(csv.replace(/^﻿/, "").split("\r\n")).toEqual([
      "ID,Question,Status,Answer,Sources,Response time (s)",
      `"1","One?","answer","${answerReply.answer}","Sheet XY | EN | V1, p. 2","1.4"`,
      expect.stringMatching(/^"2","Two\?","error","The backend did not respond\. Check that the server is running\. \(HTTP 500\)","","\d+(\.\d+)?"$/),
    ]);
    const data = JSON.parse(await blobs[1]!.text());
    expect(data).toHaveLength(2);
    expect(Object.keys(data[0])).toEqual(["ID", "Question", "Status", "Answer", "Sources", "Response time (s)"]);
    expect(data[1].Status).toBe("error");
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
