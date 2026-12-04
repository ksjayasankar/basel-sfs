// Question lists for the batch run: v1's parsing rules for .jsonl, .json, .csv and plain text.

export interface QuestionRow {
  id: string | number;
  question: string;
}

/** One CSV line into trimmed cells; `,` and `;` both separate; "" is a quote inside quotes. */
export function splitCsv(line: string): string[] {
  const out: string[] = [];
  let cur = "";
  let quoted = false;
  for (let i = 0; i < line.length; i++) {
    const c = line[i];
    if (quoted) {
      if (c === '"' && line[i + 1] === '"') {
        cur += '"';
        i++;
      } else if (c === '"') quoted = false;
      else cur += c;
    } else if (c === '"') quoted = true;
    else if (c === "," || c === ";") {
      out.push(cur);
      cur = "";
    } else cur += c;
  }
  out.push(cur);
  return out.map((s) => s.trim());
}

type Raw = Record<string, unknown>;
const field = (r: unknown, ...keys: string[]): unknown => {
  if (typeof r !== "object" || r === null) return undefined;
  for (const k of keys) if ((r as Raw)[k] !== undefined && (r as Raw)[k] !== null) return (r as Raw)[k];
  return undefined;
};

/**
 * v1 `parseQuestions`. JSON lines / a JSON array with `ID`/`id` and `Question`/`question` (file name .jsonl/.json,
 * or first line starting with `{` or `[`); a .csv file whose header names a "question" column (and maybe "id");
 * otherwise one question per non-empty line, numbered from 1. JSON that does not parse falls back to lines.
 */
export function parseQuestions(text: string, filename = ""): QuestionRow[] {
  text = text.trim();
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
    const head = splitCsv(first).map((h) => h.toLowerCase());
    const qi = head.findIndex((h) => h.includes("question"));
    const ii = head.findIndex((h) => h === "id");
    return lines
      .slice(1)
      .map((l, i) => {
        const c = splitCsv(l);
        return { id: ii >= 0 ? (c[ii] ?? "") : i + 1, question: c[qi] ?? "" };
      })
      .filter((r) => r.question);
  }
  return lines.map((q, i) => ({ id: i + 1, question: q }));
}
