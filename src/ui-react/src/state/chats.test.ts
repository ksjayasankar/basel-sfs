import { describe, expect, it } from "vitest";
import { CHATS_KEY, MAX_CHATS, parseChats, saveChats, type Chat } from "./chats";

const chat = (id: string, size = 10): Chat => ({ id, title: id, turns: [{ q: "q".repeat(size), res: { status: "not_found", answer: "No.", sources: [], response_time_ms: 5 } }] });

describe("stored chats", () => {
  it("turns a turn stored without result into the error 'interrupted' (E1)", () => {
    const [c] = parseChats(JSON.stringify([{ id: "a", title: "A", turns: [{ q: "A", res: null }, { q: "B" }] }]));
    expect(c?.turns.map((t) => t.res)).toEqual([
      { status: "error", answer: "", sources: [], response_time_ms: 0, error: { kind: "interrupted" } },
      { status: "error", answer: "", sources: [], response_time_ms: 0, error: { kind: "interrupted" } },
    ]);
  });
  it("treats a stored answer with empty text as unreadable (E5)", () => {
    const [c] = parseChats(JSON.stringify([{ id: "a", title: "A", turns: [{ q: "A", res: { status: "answer", answer: " ", sources: [] } }] }]));
    expect(c?.turns[0]?.res).toMatchObject({ status: "error", error: { kind: "malformed" } });
  });
});

describe("saving under the quota (E12)", () => {
  it("drops the oldest chats until the rest fits", () => {
    const chats = Array.from({ length: 5 }, (_, i) => chat(`c${i}`, 100));
    const saved: Record<string, string> = {};
    const limit = JSON.stringify(chats.slice(0, 3)).length;
    const set = (k: string, v: string) => {
      if (v.length > limit) return false;
      saved[k] = v;
      return true;
    };
    expect(saveChats(chats, set)).toBe(3);
    expect(JSON.parse(saved[CHATS_KEY] ?? "").map((c: Chat) => c.id)).toEqual(["c0", "c1", "c2"]);
  });
  it("stores at most the newest 20 and reports 0 when storage refuses everything", () => {
    const chats = Array.from({ length: 25 }, (_, i) => chat(`c${i}`));
    let stored = "";
    expect(saveChats(chats, (_k, v) => ((stored = v), true))).toBe(MAX_CHATS);
    expect(JSON.parse(stored)).toHaveLength(MAX_CHATS);
    expect(saveChats(chats, () => false)).toBe(0);
  });
});
