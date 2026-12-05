import { describe, expect, it } from "vitest";
import type { TurnResult } from "../api/types";
import { chainedQuestion, type ChainTurn } from "./chain";

const res = (status: TurnResult["status"]): TurnResult => ({ status, answer: status === "error" ? "" : "text", sources: [], response_time_ms: 1 });
const turn = (q: string, status: TurnResult["status"] | null): ChainTurn => ({ q, res: status ? res(status) : null });

describe("chainedQuestion (reply to a clarifying question)", () => {
  it("stands alone without a previous turn", () => {
    expect(chainedQuestion([], "New")).toBeNull();
  });
  it("stands alone after an answer or a not_found", () => {
    expect(chainedQuestion([turn("Q1", "answer")], "New")).toBeNull();
    expect(chainedQuestion([turn("Q1", "clarify"), turn("Q2", "not_found")], "New")).toBeNull();
  });
  it("joins the question asked back about and the reply", () => {
    expect(chainedQuestion([turn("Old", "answer"), turn("Which screw?", "clarify")], "Steel deck")).toBe("Which screw?\nSteel deck");
  });
  it("joins two ask-backs in a row, oldest first", () => {
    expect(chainedQuestion([turn("Which screw?", "clarify"), turn("Steel deck", "clarify")], "200 mm")).toBe("Which screw?\nSteel deck\n200 mm");
  });
  it("is not broken by an error turn, whose text is left out", () => {
    expect(chainedQuestion([turn("Which screw?", "clarify"), turn("Steel dek", "error")], "Steel deck")).toBe("Which screw?\nSteel deck");
    expect(chainedQuestion([turn("A", "answer"), turn("B", "error"), turn("Which screw?", "clarify")], "Steel")).toBe("Which screw?\nSteel");
  });
  it("stands alone after a pending turn", () => {
    expect(chainedQuestion([turn("Which screw?", "clarify"), turn("Running", null)], "New")).toBeNull();
  });
});
