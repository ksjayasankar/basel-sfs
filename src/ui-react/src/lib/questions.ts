// Question lists for the batch run: v1's parsing rules for .jsonl, .json, .csv and plain text.

export interface QuestionRow {
  id: string | number;
  question: string;
}

export type Separator = "," | ";" | "\t";
const SEPARATORS: readonly Separator[] = [",", ";", "\t"];

/** Drops a byte order mark at the start. */
export const stripBom = (text: string): string => text.replace(/^\uFEFF/, "");

/** The separator of a CSV header line: the most frequent of comma, semicolon and tab outside quotes (comma on a tie). */
export function detectSeparator(header: string): Separator {
  const counts = new Map<Separator, number>(SEPARATORS.map((s) => [s, 0]));
  let quoted = false;
  for (const c of header) {
    if (c === '"') quoted = !quoted;
    else if (!quoted && counts.has(c as Separator)) counts.set(c as Separator, (counts.get(c as Separator) ?? 0) + 1);
  }
  let best: Separator = ",";
  for (const s of SEPARATORS) if ((counts.get(s) ?? 0) > (counts.get(best) ?? 0)) best = s;
  return best;
}

/**
 * CSV records per RFC 4180: quoted fields may hold the separator, doubled quotes and line breaks; records end at
 * CRLF or LF. Cells are trimmed (as v1); empty records are left out.
 */
export function parseCsv(text: string, sep: Separator): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cur = "";
  let quoted = false;
  const endRecord = () => {
    row.push(cur);
    cur = "";
    if (row.some((c) => c.trim() !== "")) rows.push(row.map((c) => c.trim()));
    row = [];
  };
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') {
        cur += '"';
        i++;
      } else if (c === '"') quoted = false;
      else cur += c;
    } else if (c === '"') quoted = true;
    else if (c === sep) {
      row.push(cur);
      cur = "";
    } else if (c === "\r" && text[i + 1] === "\n") {
      endRecord();
      i++;
    } else if (c === "\n" || c === "\r") endRecord();
    else cur += c;
  }
  endRecord();
  return rows;
}

/** One question per line in the batch field: line breaks inside a question become spaces. */
const oneLine = (q: string): string => q.replace(/\s*[\r\n]+\s*/g, " ").trim();

type Raw = Record<string, unknown>;
const field = (r: unknown, ...keys: string[]): unknown => {
  if (typeof r !== "object" || r === null) return undefined;
  for (const k of keys) if ((r as Raw)[k] !== undefined && (r as Raw)[k] !== null) return (r as Raw)[k];
  return undefined;
};

/**
 * v1 `parseQuestions`, plus: byte order mark stripped; CSV per RFC 4180 with the separator detected from the
 * header (comma, semicolon or tab; v1 split every line on both comma and semicolon); line breaks inside a
 * question become spaces, so the batch field keeps one question per line. JSON lines / a JSON array with `ID`/`id` and `Question`/`question` (file name .jsonl/.json,
 * or first line starting with `{` or `[`); a .csv file whose header names a "question" column (and maybe "id");
 * otherwise one question per non-empty line, numbered from 1. JSON that does not parse falls back to lines.
 */
export function parseQuestions(text: string, filename = ""): QuestionRow[] {
  return parseRaw(stripBom(text).trim(), filename)
    .map((r) => ({ ...r, question: oneLine(r.question) }))
    .filter((r) => r.question);
}

function parseRaw(text: string, filename: string): QuestionRow[] {
  if (!text) return [];
  const lines = text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  const first = lines[0] ?? "";
  if (/\.jsonl?$/i.test(filename) || first.startsWith("{") || first.startsWith("[")) {
    try {
      const parsed: unknown = text.startsWith("[") ? JSON.parse(text) : lines.map((l) => JSON.parse(l) as unknown);
      if (Array.isArray(parsed)) {
        return parsed
          .map((r, i) => {
            const id = field(r, "ID", "id") ?? i + 1;
            const q = field(r, "Question", "question") ?? "";
            return { id: typeof id === "number" ? id : String(id), question: String(q) };
          })
          .filter((r) => r.question);
      }
    } catch {
      /* fall through to plain lines */
    }
  }
  if (/\.csv$/i.test(filename) && /question/i.test(first)) {
    const records = parseCsv(text, detectSeparator(first));
    const head = (records[0] ?? []).map((h) => h.trim().toLowerCase());
    const qi = head.findIndex((h) => h.includes("question"));
    const ii = head.findIndex((h) => h === "id");
    return records
      .slice(1)
      .map((c, i) => ({ id: ii >= 0 ? (c[ii] ?? "") : i + 1, question: c[qi] ?? "" }))
      .filter((r) => r.question);
  }
  return lines.map((q, i) => ({ id: i + 1, question: q }));
}
