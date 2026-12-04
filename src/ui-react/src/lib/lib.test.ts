import { describe, expect, it } from "vitest";
import { exportRows, stamp, summarize, toCsv, toJson, type BatchRow } from "./batchExport";
import { fmtTime } from "./format";
import { detectSeparator, parseCsv, parseQuestions } from "./questions";
import { hasPage, pageLabel, srcLabel } from "./sources";
import { MAX_CODE_LENGTH, splitCodes, tokenizeAnswer } from "./text";

// v1's helpers (src/ui/app.js), as reference for the HTML they produced
const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
const v1codes = (html: string) => html.replace(/\b[A-Z][A-Za-z0-9]*(?:-[A-Za-z0-9,.×]*[A-Za-z0-9×])+/g, '<span class="nw">$&</span>');
const asHtml = (text: string) => splitCodes(text).map((t) => (t.kind === "code" ? `<span class="nw">${esc(t.text)}</span>` : t.kind === "text" ? esc(t.text) : "")).join("");

describe("fmtTime", () => {
  it("uses ms under one second and one decimal of seconds above", () => {
    expect(fmtTime(0)).toBe("0 ms");
    expect(fmtTime(999)).toBe("999 ms");
    expect(fmtTime(1000)).toBe("1.0 s");
    expect(fmtTime(1400)).toBe("1.4 s");
    expect(fmtTime(61234)).toBe("61.2 s");
  });
});

describe("source label", () => {
  it("formats file, page and section as v1", () => {
    expect(srcLabel({ file: "Sheet A | EN | V3.01", page: 2, section: "Range" }, "p.")).toBe("Sheet A | EN | V3.01, p. 2 (Range)");
    expect(srcLabel({ file: "Sheet A", page: 2 }, "S.")).toBe("Sheet A, S. 2");
    expect(srcLabel({ file: "Sheet A", page: null }, "p.")).toBe("Sheet A");
    expect(srcLabel({ file: "Sheet A", page: "" }, "p.")).toBe("Sheet A");
    expect(srcLabel({ file: "Sheet A", page: 0 }, "p.")).toBe("Sheet A, p. 0");
    expect(srcLabel({ file: "Sheet A", section: "Intro" }, "p.")).toBe("Sheet A, (Intro)");
    expect(pageLabel({ page: 3 }, "p.")).toBe("p. 3");
    expect(hasPage({ page: undefined })).toBe(false);
  });
});

describe("product codes", () => {
  const samples = [
    "Die AB-6,1×320 gibt es nicht; die längste ist AB-6,1×300.",
    "Use TX-T25-6,3 with IR2-4,8 and RP48/RP75.",
    "No code here, just words - and a dash.",
    'Quote "XY-12" & <tags> and A-B-C.',
    "Lower-case codes like ab-12 stay as they are; X- alone too.",
  ];
  it.each(samples)("wraps the same parts as v1: %s", (s) => {
    expect(asHtml(s)).toBe(v1codes(esc(s)));
  });
});

describe("long codes (E8)", () => {
  it("keeps a product code on one line but not a token longer than a code can be", () => {
    const long = "AB-" + "1".repeat(MAX_CODE_LENGTH);
    expect(splitCodes(`see ${long} and AB-6,1`)).toEqual([
      { kind: "text", text: `see ${long} and ` },
      { kind: "code", text: "AB-6,1" },
    ]);
  });
});

describe("answer marks", () => {
  it("turns [n] into a citation only when n is a source number", () => {
    const toks = tokenizeAnswer("Length 300 mm [1]. Price unknown [3]. See AB-6,1 [2]", new Set([1, 2]));
    expect(toks).toEqual([
      { kind: "text", text: "Length 300 mm " },
      { kind: "cite", n: 1 },
      { kind: "text", text: ". Price unknown [3]. See " },
      { kind: "code", text: "AB-6,1" },
      { kind: "text", text: " " },
      { kind: "cite", n: 2 },
    ]);
  });
  it("keeps every mark as text without sources", () => {
    expect(tokenizeAnswer("x [1]", new Set())).toEqual([{ kind: "text", text: "x [1]" }]);
  });
});

describe("parseQuestions", () => {
  it("reads JSON lines with ID and Question", () => {
    const text = '{"ID": "Q-1", "Question": "First?"}\n{"ID": "Q-2", "Question": "Second?"}\n{"ID": "Q-3", "Question": ""}';
    expect(parseQuestions(text, "set.jsonl")).toEqual([
      { id: "Q-1", question: "First?" },
      { id: "Q-2", question: "Second?" },
    ]);
  });
  it("reads a JSON array with lower-case keys and numbers missing ids", () => {
    expect(parseQuestions('[{"id": 7, "question": "A?"}, {"question": "B?"}]', "set.json")).toEqual([
      { id: 7, question: "A?" },
      { id: 2, question: "B?" },
    ]);
  });
  it("detects JSON without a file name and falls back to lines when it does not parse", () => {
    expect(parseQuestions('{"Question": "A?"}')).toEqual([{ id: 1, question: "A?" }]);
    expect(parseQuestions("{not json\nsecond line")).toEqual([
      { id: 1, question: "{not json" },
      { id: 2, question: "second line" },
    ]);
  });
  // changed in edge-case round 1 (E7): the separator is detected from the header, so a line that uses another
  // separator than the header is one cell (v1 split every line on both comma and semicolon)
  it("reads a CSV file with a question column, quotes and the header's separator", () => {
    const csv = 'ID;Question;Note\r\nQ-1;"Size, length ""300""?";x\r\nQ-2;Plain?;y\r\n\r\nQ-3;;z';
    expect(parseQuestions(csv, "list.csv")).toEqual([
      { id: "Q-1", question: 'Size, length "300"?' },
      { id: "Q-2", question: "Plain?" },
    ]);
    expect(parseQuestions("question\nA?\nB?", "x.csv")).toEqual([
      { id: 1, question: "A?" },
      { id: 2, question: "B?" },
    ]);
  });
  it("treats a CSV without a question header and a text file as one question per line", () => {
    expect(parseQuestions("A?\nB?", "x.csv")).toEqual([
      { id: 1, question: "A?" },
      { id: 2, question: "B?" },
    ]);
    expect(parseQuestions("  first  \n\n second \r\n", "x.txt")).toEqual([
      { id: 1, question: "first" },
      { id: 2, question: "second" },
    ]);
    expect(parseQuestions("   ")).toEqual([]);
  });
  it("parses CSV records per RFC 4180 (E7)", () => {
    expect(parseCsv('a, "b;c" ,"d""e"\r\n"line\nbreak",x\n\n', ",")).toEqual([
      ["a", "b;c", 'd"e'],
      ["line\nbreak", "x"],
    ]);
  });
  it("detects comma, semicolon and tab from the header (E7)", () => {
    expect(detectSeparator("ID,Question")).toBe(",");
    expect(detectSeparator("ID;Question;Note")).toBe(";");
    expect(detectSeparator("ID\tQuestion")).toBe("\t");
    expect(detectSeparator('"ID;x",Question')).toBe(",");
    expect(detectSeparator("Question")).toBe(",");
  });
  it("reads semicolon and tab files with a BOM, CRLF and line breaks inside quotes (E7)", () => {
    const de = '\uFEFF id ; QUESTION ;Notiz\r\nQ-1;"Wie lang;\r\nwie breit?";x\r\nQ-2;Kurz?;y\r\n';
    expect(parseQuestions(de, "Liste.CSV")).toEqual([
      { id: "Q-1", question: "Wie lang; wie breit?" },
      { id: "Q-2", question: "Kurz?" },
    ]);
    expect(parseQuestions("Question\tID\nA, B?\t7\n", "t.csv")).toEqual([{ id: "7", question: "A, B?" }]);
  });
  it("strips a byte order mark before JSON and text (E7)", () => {
    expect(parseQuestions('\uFEFF{"ID": "Q-1", "Question": "A?"}', "x.jsonl")).toEqual([{ id: "Q-1", question: "A?" }]);
    expect(parseQuestions("\uFEFFA?\nB?", "x.txt")).toEqual([
      { id: 1, question: "A?" },
      { id: 2, question: "B?" },
    ]);
    expect(parseQuestions('{"Question": "two\\nlines"}', "x.jsonl")).toEqual([{ id: 1, question: "two lines" }]);
  });
});

describe("batch export", () => {
  const rows: BatchRow[] = [
    { id: "Q-1", question: 'Say "hi"', status: "answer", answer: "Line 1\nLine 2 [1]", sources: [{ id: 1, file: "Doc A | EN | V1", page: 2, url: "http://x/1" }, { id: 2, file: "Doc B", page: null, section: "S" }], response_time_ms: 1234, llm_used: true },
    { id: 2, question: "Second", status: "error", answer: "The backend did not respond. (HTTP 503)", sources: [], response_time_ms: 15 },
    { id: 3, question: "Not run" },
  ];
  it("writes the CSV with BOM, CRLF, quoted cells and ' ; ' between sources", () => {
    expect(toCsv(rows)).toBe(
      "﻿ID,Question,Status,Answer,Sources,Response time (s)\r\n" +
        '"Q-1","Say ""hi""","answer","Line 1\nLine 2 [1]","Doc A | EN | V1, p. 2 ; Doc B, (S)","1.23"\r\n' +
        '"2","Second","error","The backend did not respond. (HTTP 503)","","0.01"',
    );
  });
  it("writes the JSON with v1's keys", () => {
    expect(JSON.parse(toJson(rows))).toEqual([
      { ID: "Q-1", Question: 'Say "hi"', Status: "answer", Answer: "Line 1\nLine 2 [1]", Sources: [{ file: "Doc A | EN | V1", page: 2 }, { file: "Doc B", page: null, section: "S" }], "Response time (s)": 1.23 },
      { ID: 2, Question: "Second", Status: "error", Answer: "The backend did not respond. (HTTP 503)", Sources: [], "Response time (s)": 0.01 },
    ]);
    expect(toJson(rows)).toBe(JSON.stringify(exportRows(rows), null, 2));
  });
  it("never counts a failed request as answered, nor in the average time (E6b)", () => {
    expect(summarize(rows)).toEqual({ done: 2, answer: 1, clarify: 0, notFound: 0, failed: 1, avgMs: 1234 });
    expect(summarize([]).avgMs).toBeNull();
  });
  it("stamps file names as v1", () => {
    expect(stamp(new Date("2026-12-05T09:07:30Z"))).toBe("2026-12-05-09-07");
  });
});
