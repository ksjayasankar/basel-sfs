import { Fragment, useRef, useState, type ChangeEvent } from "react";
import { ask, toTurnResult } from "../api/ask";
import { useI18n } from "../i18n/I18nProvider";
import { BATCH_PLACEHOLDER } from "../i18n/static";
import { stamp, summarize, toCsv, toJson, type BatchRow } from "../lib/batchExport";
import { download } from "../lib/browser";
import { fmtTime } from "../lib/format";
import { parseQuestions } from "../lib/questions";
import { srcLabel } from "../lib/sources";
import type { TurnResult } from "../api/types";
import { resultText, statusLabel } from "./Reply";

interface Props {
  apiBase: string;
  timeoutMs?: number;
}

/** Batch run (the final test): load or paste questions, run them in order, export with sources. */
/** The text a row shows (and exports): for a failed request, the error line in the current language. */
const rowText = (dict: Parameters<typeof resultText>[0], r: BatchRow): string =>
  r.status ? resultText(dict, { status: r.status, answer: r.answer ?? "", sources: r.sources ?? [], response_time_ms: r.response_time_ms ?? 0, error: r.error } as TurnResult) : "";

export function Batch({ apiBase, timeoutMs }: Props) {
  const { t, lang, dict } = useI18n();
  const [text, setText] = useState("");
  // ids from a loaded file, kept until the text is edited
  const [fileIds, setFileIds] = useState<(string | number)[] | null>(null);
  const [rows, setRows] = useState<BatchRow[]>([]);
  const [running, setRunning] = useState(false);
  // after "Stop": how many questions the run had (the rows not reached are dropped from the table)
  const [stoppedOf, setStoppedOf] = useState<number | null>(null);
  const [fileMessage, setFileMessage] = useState<"batchFileEmpty" | "batchFileUnreadable" | null>(null);
  const runningRef = useRef(false);
  const abort = useRef<AbortController | null>(null);

  const onFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const input = e.target;
    const f = input.files?.[0];
    if (!f) return;
    input.value = "";
    let content: string;
    try {
      content = await f.text();
    } catch {
      setFileMessage("batchFileUnreadable");
      return;
    }
    const qs = parseQuestions(content, f.name);
    if (!qs.length) {
      setFileMessage("batchFileEmpty");
      return;
    }
    setFileMessage(null);
    setText(qs.map((q) => q.question).join("\n"));
    setFileIds(qs.map((q) => q.id));
  };

  const run = async () => {
    if (runningRef.current) {
      abort.current?.abort(); // stop: the question in flight is cancelled at once
      return;
    }
    const qs = parseQuestions(text).map((q, i) => ({ ...q, id: fileIds?.[i] ?? q.id }));
    if (!qs.length) return;
    // the run works on its own copy: editing the text or loading a file meanwhile does not touch it
    let current: BatchRow[] = qs.map((q) => ({ id: q.id, question: q.question }));
    const ctrl = new AbortController();
    abort.current = ctrl;
    runningRef.current = true;
    setRows(current);
    setStoppedOf(null);
    setFileMessage(null);
    setRunning(true);
    const language = lang;
    const texts = dict;
    for (let i = 0; i < current.length; i++) {
      if (ctrl.signal.aborted) break;
      const row = current[i];
      if (!row) continue;
      const out = await ask(row.question, language, { apiBase, timeoutMs, signal: ctrl.signal });
      if (!out.ok && out.error.kind === "aborted") break; // not kept as a result
      const res = toTurnResult(out, texts);
      current = current.map((r, j) => (j === i ? { ...r, ...res } : r));
      setRows(current);
    }
    if (ctrl.signal.aborted) {
      setStoppedOf(current.length);
      setRows(current.filter((r) => r.status));
    }
    abort.current = null;
    runningRef.current = false;
    setRunning(false);
  };

  const sum = summarize(rows);
  const hasResult = sum.done > 0;
  // exports hold exactly the rows of the table, with the texts it shows
  const shown = () => rows.map((r) => (r.status ? { ...r, answer: rowText(dict, r) } : r));
  const progressText = stoppedOf != null ? t("batchStopped")(sum.done, stoppedOf) : rows.length ? t("progress")(sum.done, rows.length) : "";

  return (
    <div className="batch">
      <header className="b-head">
        <h2 className="headline">{t("batchTitle")}</h2>
        <p className="sub">{t("batchSub")}</p>
      </header>
      <ol className="b-steps">
        <li><span className="num">1</span><div><b>{t("step1T")}</b><span>{t("step1B")}</span></div></li>
        <li><span className="num">2</span><div><b>{t("step2T")}</b><span>{t("step2B")}</span></div></li>
        <li><span className="num">3</span><div><b>{t("step3T")}</b><span>{t("step3B")}</span></div></li>
      </ol>
      <div className="card">
        <p className="lede">{t("batchHint")}</p>
        <textarea
          id="batch-input"
          spellCheck={false}
          placeholder={BATCH_PLACEHOLDER}
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            setFileIds(null);
            setFileMessage(null);
          }}
        />
        <div className="row">
          <label className="btn ghost">
            <span>{t("loadFile")}</span>
            <input type="file" id="batch-file" accept=".jsonl,.txt,.csv,.json" hidden onChange={onFile} />
          </label>
          <button className="btn" id="batch-run" data-running={running ? "1" : undefined} onClick={run}>
            {running ? <span>{t("stop")}</span> : <><span>{t("run")}</span> <span aria-hidden="true">→</span></>}
          </button>
          <button className="btn ghost" id="batch-csv" disabled={!hasResult || running} onClick={() => download(`answers_${stamp()}.csv`, toCsv(shown()), "text/csv;charset=utf-8")}>
            {t("downloadCsv")}
          </button>
          <button className="btn ghost" id="batch-json" disabled={!hasResult || running} onClick={() => download(`answers_${stamp()}.json`, toJson(shown()), "application/json")}>
            {t("downloadJson")}
          </button>
          <span className="progress" id="batch-progress">{progressText}</span>
        </div>
        {fileMessage ? <p className="lede batch-msg" role="alert">{t(fileMessage)}</p> : null}
      </div>
      <div className={`b-summary${sum.failed ? " has-failed" : ""}`} id="batch-summary" hidden={!hasResult}>
        <div className="stat s-answer"><b id="sum-answer">{sum.answer}</b><span>{t("sumAnswer")}</span></div>
        <div className="stat s-clarify"><b id="sum-clarify">{sum.clarify}</b><span>{t("sumClarify")}</span></div>
        <div className="stat s-nf"><b id="sum-nf">{sum.notFound}</b><span>{t("sumNotFound")}</span></div>
        {sum.failed ? <div className="stat s-failed"><b id="sum-failed">{sum.failed}</b><span>{t("sumFailed")}</span></div> : null}
        <div className="stat s-time"><b id="sum-time">{sum.avgMs != null ? fmtTime(sum.avgMs) : "–"}</b><span>{t("sumTime")}</span></div>
      </div>
      <div className="table-wrap" id="batch-table-wrap" hidden={!rows.length}>
        <table>
          <thead>
            <tr><th>#</th><th>{t("colQuestion")}</th><th>{t("colStatus")}</th><th>{t("colAnswer")}</th><th>{t("colSources")}</th><th>{t("colTime")}</th></tr>
          </thead>
          <tbody id="batch-body">
            {rows.map((r, i) => (
              <tr key={i} data-status={r.status}>
                <td className="num">{String(r.id)}</td>
                <td>{r.question}</td>
                <td>{r.status ? <span className={`status ${r.status}`}>{statusLabel(t, r.status)}</span> : "…"}</td>
                <td className="ans">{rowText(dict, r) || (r.answer ?? "")}</td>
                <td className="src-cell">
                  {(r.sources ?? []).map((s, k) => (
                    <Fragment key={k}>{k > 0 ? <br /> : null}{srcLabel(s, t("page"))}</Fragment>
                  ))}
                </td>
                <td className="t">{r.response_time_ms != null ? fmtTime(r.response_time_ms) : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
