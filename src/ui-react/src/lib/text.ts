// Product codes (BS-6,1×320, TI-T25-6,3, IR2-4,8) stay on one line; answer marks [n] become citation buttons.

/** v1's regular expression for a product code. */
export const CODE_RE = /\b[A-Z][A-Za-z0-9]*(?:-[A-Za-z0-9,.×]*[A-Za-z0-9×])+/g;

export type Token = { kind: "text"; text: string } | { kind: "code"; text: string } | { kind: "cite"; n: number };

/** Longer "codes" are not kept on one line: a product code is short; a long one would run out of its box. */
export const MAX_CODE_LENGTH = 32;

/** Splits text into plain parts and product codes (rendered as `<span class="nw">`). */
export function splitCodes(text: string): Token[] {
  const out: Token[] = [];
  let last = 0;
  for (const m of text.matchAll(CODE_RE)) {
    const at = m.index ?? 0;
    if (m[0].length > MAX_CODE_LENGTH) continue;
    if (at > last) out.push({ kind: "text", text: text.slice(last, at) });
    out.push({ kind: "code", text: m[0] });
    last = at + m[0].length;
  }
  if (last < text.length) out.push({ kind: "text", text: text.slice(last) });
  return out;
}

/** Answer text as tokens: `[n]` is a citation only when n is the number of a source; otherwise it stays text. */
export function tokenizeAnswer(text: string, validIds: ReadonlySet<number>): Token[] {
  const out: Token[] = [];
  let buf = "";
  let last = 0;
  for (const m of text.matchAll(/\[(\d+)\]/g)) {
    const at = m.index ?? 0;
    const n = Number(m[1]);
    buf += text.slice(last, at);
    last = at + m[0].length;
    if (validIds.has(n)) {
      if (buf) out.push(...splitCodes(buf));
      buf = "";
      out.push({ kind: "cite", n });
    } else {
      buf += m[0];
    }
  }
  buf += text.slice(last);
  if (buf) out.push(...splitCodes(buf));
  return out;
}

/** The answer split for the word-by-word reveal (words and the white space between them). */
export const revealParts = (text: string): string[] => text.split(/(\s+)/);
