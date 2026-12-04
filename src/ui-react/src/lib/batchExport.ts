import type { AskError, Source, TurnStatus } from "../api/types";
import { srcLabel } from "./sources";

/** One row of the batch table: the question, and the result once it has come back. */
export interface BatchRow {
  id: string | number;
  question: string;
  status?: TurnStatus;
  answer?: string;
  sources?: Source[];
  response_time_ms?: number;
  llm_used?: boolean;
  error?: AskError;
}

export interface ExportRow {
  ID: string | number;
  Question: string;
  Status: TurnStatus;
  Answer: string;
  Sources: { file: string; page: Source["page"]; section?: string }[];
  "Response time (s)": number;
}

/** v1 `exportRows`: the rows that have a result (failed requests included, with status "error"). */
export function exportRows(rows: readonly BatchRow[]): ExportRow[] {
  return rows
    .filter((r): r is BatchRow & { status: TurnStatus } => !!r.status)
    .map((r) => ({
      ID: r.id,
      Question: r.question,
      Status: r.status,
      Answer: r.answer ?? "",
      Sources: (r.sources ?? []).map((s) => ({ file: s.file, page: s.page, ...(s.section ? { section: s.section } : {}) })),
      "Response time (s)": +((r.response_time_ms ?? 0) / 1000).toFixed(2),
    }));
}

/** JSON export, indented by two spaces. */
export const toJson = (rows: readonly BatchRow[]): string => JSON.stringify(exportRows(rows), null, 2);

const quote = (v: unknown): string => `"${String(v ?? "").replace(/"/g, '""')}"`;

/** CSV export: byte order mark, CRLF, every cell quoted, sources joined by " ; " with "p." pages. */
export function toCsv(rows: readonly BatchRow[]): string {
  const lines = exportRows(rows).map((r) =>
    [r.ID, r.Question, r.Status, r.Answer, r.Sources.map((s) => srcLabel(s, "p.")).join(" ; "), r["Response time (s)"]]
      .map(quote)
      .join(","),
  );
  return "﻿" + ["ID,Question,Status,Answer,Sources,Response time (s)", ...lines].join("\r\n");
}

/** File name stamp: "2026-12-05-10-30" from the UTC time. */
export const stamp = (d: Date = new Date()): string => d.toISOString().slice(0, 16).replace(/[:T]/g, "-");

export interface BatchSummary {
  done: number;
  answer: number;
  clarify: number;
  notFound: number;
  failed: number;
  avgMs: number | null;
}

/** Counts for the summary cards. A failed request is never "answered"; the average counts only rows with a reply. */
export function summarize(rows: readonly BatchRow[]): BatchSummary {
  const done = rows.filter((r) => r.status);
  const count = (s: TurnStatus) => done.filter((r) => r.status === s).length;
  const times = done.filter((r) => r.status !== "error").map((r) => r.response_time_ms).filter((x): x is number => x != null);
  return {
    done: done.length,
    answer: count("answer"),
    clarify: count("clarify"),
    notFound: count("not_found"),
    failed: count("error"),
    avgMs: times.length ? Math.round(times.reduce((a, b) => a + b, 0) / times.length) : null,
  };
}
