import type { TurnResult } from "../api/types";

// A reply to a clarifying question (status "clarify") is sent together with the question it answers.

export interface ChainTurn {
  /** What the user typed. */
  q: string;
  res: TurnResult | null;
}

/**
 * The text to send for `input` in a chat with these turns, or null when the input stands alone.
 *
 * Walking back from the last turn: error turns are skipped (a failed reply to an ask-back does not end the
 * question, and its text is left out: the new input takes its place); each `clarify` turn adds its typed
 * question; the walk stops at the first answer or not_found, and at a pending turn. When at least one `clarify`
 * turn was found, the result is those questions oldest first, then `input`, joined by a line break.
 */
export function chainedQuestion(turns: readonly ChainTurn[], input: string): string | null {
  const chain: string[] = [];
  for (let i = turns.length - 1; i >= 0; i--) {
    const res = turns[i]?.res;
    if (!res) break; // pending: its outcome is unknown
    if (res.status === "error") continue;
    if (res.status !== "clarify") break;
    chain.unshift(turns[i]!.q);
  }
  return chain.length ? [...chain, input].join("\n") : null;
}
