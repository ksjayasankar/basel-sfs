import type { Source } from "../api/types";

// Citation as in the SFS deep dive: "Product Sheet BS-6,1 | EN | V3.01, p. 2 (Product Range)".

export const hasPage = (s: Pick<Source, "page">): boolean => s.page != null && s.page !== "";

/** "p. 2 (Product Range)", "p. 2", "(Product Range)" or "". */
export function pageLabel(s: Pick<Source, "page" | "section">, p: string): string {
  return [hasPage(s) ? `${p} ${s.page}` : "", s.section ? `(${s.section})` : ""].filter(Boolean).join(" ");
}

/** "file, p. 2 (section)", or the file alone. */
export function srcLabel(s: Pick<Source, "file" | "page" | "section">, p: string): string {
  const pg = pageLabel(s, p);
  return pg ? `${s.file}, ${pg}` : s.file;
}

/** A source's number: its id, else its position from 1 (v1 `s.id ?? i + 1`). */
export const sourceNumber = (s: Source, i: number): number => s.id ?? i + 1;
