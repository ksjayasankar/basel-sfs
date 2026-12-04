import { useCallback, useEffect, useRef, useState } from "react";
import type { TurnResult } from "../api/types";
import { store } from "./storage";

// Chat history in this browser only: localStorage "sfs.chats", the last 20 chats, newest first (v1 shape).

export const CHATS_KEY = "sfs.chats";
export const MAX_CHATS = 20;
export const TITLE_LENGTH = 90;

export interface ChatTurn {
  q: string;
  /** null while the reply is pending (or when the page was closed before it came). */
  res: TurnResult | null;
}

export interface Chat {
  id: string;
  title: string;
  turns: ChatTurn[];
}

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

function sanitizeResult(v: unknown): TurnResult | null {
  if (v === null || v === undefined) return null;
  if (isObject(v) && typeof v.answer === "string" && Array.isArray(v.sources) && typeof v.status === "string") {
    const ok = ["answer", "clarify", "not_found", "error"].includes(v.status);
    if (ok) {
      return {
        ...(v as unknown as TurnResult),
        sources: v.sources.filter((s): s is TurnResult["sources"][number] => isObject(s) && typeof s.file === "string"),
        response_time_ms: typeof v.response_time_ms === "number" ? v.response_time_ms : 0,
      };
    }
  }
  return {
    status: "error",
    answer: "",
    sources: [],
    response_time_ms: 0,
    error: { kind: "malformed", reason: "stored reply unreadable" },
  };
}

/** Stored chats, keeping what can be read; anything else in the storage gives an empty list (as v1). */
export function parseChats(raw: string | null): Chat[] {
  let data: unknown;
  try {
    data = JSON.parse(raw || "[]");
  } catch {
    return [];
  }
  if (!Array.isArray(data)) return [];
  return data
    .filter((c): c is Record<string, unknown> => isObject(c) && typeof c.id === "string" && Array.isArray(c.turns))
    .map((c) => ({
      id: c.id as string,
      title: typeof c.title === "string" ? c.title : "",
      turns: (c.turns as unknown[])
        .filter((t): t is Record<string, unknown> => isObject(t) && typeof t.q === "string")
        .map((t) => ({ q: t.q as string, res: sanitizeResult(t.res) })),
    }));
}

export const loadChats = (): Chat[] => parseChats(store.get(CHATS_KEY));
export const saveChats = (chats: readonly Chat[]): void => store.set(CHATS_KEY, JSON.stringify(chats.slice(0, MAX_CHATS)));

/** Adds `turn` to chat `id` (created with the question as title when missing) and moves that chat to the top. */
export function addTurn(chats: readonly Chat[], id: string, turn: ChatTurn): Chat[] {
  const existing = chats.find((c) => c.id === id);
  const chat: Chat = existing
    ? { ...existing, turns: [...existing.turns, turn] }
    : { id, title: turn.q.slice(0, TITLE_LENGTH), turns: [turn] };
  return [chat, ...chats.filter((c) => c.id !== id)].slice(0, MAX_CHATS);
}

/** Puts the result into the turn object `turn` of chat `id`; nothing happens if the chat was deleted meanwhile. */
export function setTurnResult(chats: readonly Chat[], id: string, turn: ChatTurn, res: TurnResult): Chat[] {
  return chats.map((c) => (c.id === id ? { ...c, turns: c.turns.map((t) => (t === turn ? { ...t, res } : t)) } : c));
}

export const removeChat = (chats: readonly Chat[], id: string): Chat[] => chats.filter((c) => c.id !== id);

/** The chat list, stored on every change. */
export function useChats() {
  const [chats, setChats] = useState<Chat[]>(loadChats);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    saveChats(chats);
  }, [chats]);
  const update = useCallback((fn: (prev: Chat[]) => Chat[]) => setChats((prev) => fn(prev).slice(0, MAX_CHATS)), []);
  return { chats, update };
}
