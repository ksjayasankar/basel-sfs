import { useEffect, useMemo, useRef, useState } from "react";
import { errorText } from "../api/ask";
import type { TurnResult, TurnStatus } from "../api/types";
import type { Dict } from "../i18n/dictionaries";
import { useI18n, type T } from "../i18n/I18nProvider";
import { scrollBehavior } from "../lib/browser";
import { copyText } from "../lib/clipboard";
import { fmtTime } from "../lib/format";
import { sourceNumber, srcLabel } from "../lib/sources";
import { revealParts } from "../lib/text";
import { AnswerText } from "./AnswerText";
import { IconCopy, IconRetry } from "./icons";
import { SourceList } from "./SourceList";

export const statusLabel = (t: T, s: TurnStatus): string =>
  ({ answer: t("statusAnswer"), clarify: t("statusClarify"), not_found: t("statusNotFound"), error: t("statusError") })[s] ?? s;

/** The text a result shows: for a failed request, the error line of its kind in the current language. */
export const resultText = (dict: Dict, res: TurnResult): string => (res.status === "error" && res.error ? errorText(dict, res.error) : res.answer);

const WORDS_PER_FRAME = 3;
const FLASH_MS = 1200;
const COPIED_MS = 1400;

interface Props {
  res: TurnResult;
  tid: number;
  /** Reveal the answer word by word (a fresh reply, motion allowed). */
  reveal: boolean;
  /** Ask the same question again in this turn (shown for an error). */
  onRetry?: () => void;
  /** A question is running: retry waits. */
  busy?: boolean;
}

/** The bot's side of a turn: status line, answer, sources and the copy button. */
export function Reply({ res, tid, reveal, onRetry, busy = false }: Props) {
  const { t, dict } = useI18n();
  const text = resultText(dict, res);
  const ids = useMemo(() => new Set(res.sources.map(sourceNumber)), [res.sources]);
  const [open, setOpen] = useState<ReadonlySet<number>>(new Set());
  const [flash, setFlash] = useState<number | null>(null);
  const [copied, setCopied] = useState<"idle" | "copied" | "failed">("idle");
  const cards = useRef(new Map<number, HTMLDivElement>());
  const timers = useRef<number[]>([]);

  // word-by-word reveal: three words per frame, then the full rendering with citation buttons
  const parts = useMemo(() => revealParts(text), [text]);
  // Infinity = fully shown, also when the text changes later (an error line follows the language)
  const [shown, setShown] = useState(reveal ? 0 : Infinity);
  useEffect(() => {
    if (shown >= parts.length) return;
    const id = requestAnimationFrame(() => setShown((i) => (i + WORDS_PER_FRAME >= parts.length ? Infinity : i + WORDS_PER_FRAME)));
    return () => cancelAnimationFrame(id);
  }, [shown, parts.length]);
  useEffect(() => () => timers.current.forEach(clearTimeout), []);

  const toggle = (n: number, force?: boolean) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (force ?? !prev.has(n)) next.add(n);
      else next.delete(n);
      return next;
    });

  const cite = (n: number) => {
    const card = cards.current.get(n);
    if (!card) return;
    toggle(n, true);
    card.scrollIntoView?.({ behavior: scrollBehavior(), block: "nearest" });
    setFlash(n);
    timers.current.push(window.setTimeout(() => setFlash((f) => (f === n ? null : f)), FLASH_MS));
  };

  const copy = () => {
    const txt = `${text}\n\n${res.sources.map((s, i) => `[${sourceNumber(s, i)}] ${srcLabel(s, t("page"))}`).join("\n")}`;
    void copyText(txt).then((ok) => {
      setCopied(ok ? "copied" : "failed");
      timers.current.push(window.setTimeout(() => setCopied("idle"), COPIED_MS));
    });
  };

  const revealing = shown < parts.length;
  return (
    <>
      <div className="meta">
        <span className={`status ${res.status}`}>{statusLabel(t, res.status)}</span>
        <span title={t("colTime")}>{fmtTime(res.response_time_ms)}</span>
        {res.llm_used === false && res.status !== "error" ? <span>{t("noLlm")}</span> : null}
      </div>
      <p className="answer-text">
        {revealing ? parts.slice(0, shown).join("") : <AnswerText text={text} validIds={ids} onCite={cite} />}
      </p>
      {res.status === "error" ? null : (
        <SourceList
          sources={res.sources}
          tid={tid}
          open={open}
          flash={flash}
          onToggle={(n) => toggle(n)}
          cardRef={(n, el) => {
            if (el) cards.current.set(n, el);
            else cards.current.delete(n);
          }}
        />
      )}
      <div className="actions">
        {res.status === "error" && onRetry ? (
          <button className="act retry" onClick={onRetry} disabled={busy}>
            <IconRetry />
            <span>{t("retry")}</span>
          </button>
        ) : null}
        <button className="act copy" onClick={copy}>
          <IconCopy />
          <span>{copied === "copied" ? t("copied") : copied === "failed" ? t("copyFailed") : t("copy")}</span>
        </button>
      </div>
    </>
  );
}
