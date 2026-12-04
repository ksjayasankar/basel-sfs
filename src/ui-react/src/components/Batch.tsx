import { Fragment, useRef, useState, type ChangeEvent } from "react";
import { ask, toTurnResult } from "../api/ask";
import { useI18n } from "../i18n/I18nProvider";
import { BATCH_PLACEHOLDER } from "../i18n/static";
import { stamp, summarize, toCsv, toJson, type BatchRow } from "../lib/batchExport";
import { download } from "../lib/browser";
import { fmtTime } from "../lib/format";
import { parseQuestions } from "../lib/questions";
import { srcLabel } from "../lib/sources";
import { statusLabel } from "./Reply";

interface Props {
  apiBase: string;
  timeoutMs?: number;
}

/** Batch run (the final test): load or paste questions, run them in order, export with sources. */
export function Batch({ apiBase, timeoutMs }: Props) {
  const { t, lang } = useI18n();
  const [text, setText] = useState("");
  // ids from a loaded file, kept until the text is edited
  const [fileIds, setFileIds] = useState<(string | number)[] | null>(null);
  const [rows, setRows] = useState<BatchRow[]>([]);
  const [running, setRunning] = useState(false);
  const stopRequested = useRef(false);
  const runningRef = useRef(false);

  const onFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const input = e.target;
    const f = input.files?.[0];
    if (!f) return;
    const qs = parseQuestions(await f.text(), f.name);
    setText(qs.map((q) => q.question).join("\n"));
    setFileIds(qs.map((q) => q.id));
    input.value = "";
  };

  const run = async () => {
    if (runningRef.current) {
      stopRequested.current = true;
      return;
    }
    const qs = parseQuestions(text).map((q, i) => ({ ...q, id: fileIds?.[i] ?? q.id }));
    if (!qs.length) return;
    let current: BatchRow[] = qs.map((q) => ({ id: q.id, question: q.question }));
    setRows(current);
    stopRequested.current = false;
    runningRef.current = true;
    setRunning(true);
    const language = lang;
    const errorMessage = t("error");
    for (let i = 0; i < current.length; i++) {
      if (stopRequested.current) break;
      const row = current[i];
      if (!row) continue;
      const res = toTurnResult(await ask(row.question, language, { apiBase, timeoutMs }), errorMessage);
      current = current.map((r, j) => (j === i ? { ...r, ...res } : r));
      setRows(current);
    }
    runningRef.current = false;
    setRunning(false);
  };

  const sum = summarize(rows);
  const hasResult = sum.done > 0;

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
          <button className="btn ghost" id="batch-csv" disabled={!hasResult} onClick={() => download(`answers_${stamp()}.csv`, toCsv(rows), "text/csv;charset=utf-8")}>
            {t("downloadCsv")}
          </button>
          <button className="btn ghost" id="batch-json" disabled={!hasResult} onClick={() => download(`answers_${stamp()}.json`, toJson(rows), "application/json")}>
            {t("downloadJson")}
          </button>
          <span className="progress" id="batch-progress">{rows.length ? t("progress")(sum.done, rows.length) : ""}</span>
        </div>
      </div>
      <div className="b-summary" id="batch-summary" hidden={!hasResult}>
        <div className="stat s-answer"><b id="sum-answer">{sum.answer}</b><span>{t("sumAnswer")}</span></div>
        <div className="stat s-clarify"><b id="sum-clarify">{sum.clarify}</b><span>{t("sumClarify")}</span></div>
        <div className="stat s-nf"><b id="sum-nf">{sum.notFound}</b><span>{t("sumNotFound")}</span></div>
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
                <td className="ans">{r.answer ?? ""}</td>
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
