import { useEffect, useMemo, useRef, useState } from "react";
import { errorText } from "../api/ask";
import type { TurnResult, TurnStatus } from "../api/types";
import { useI18n, type T } from "../i18n/I18nProvider";
import { ERROR_LABEL } from "../i18n/static";
import { scrollBehavior } from "../lib/browser";
import { fmtTime } from "../lib/format";
import { sourceNumber, srcLabel } from "../lib/sources";
import { revealParts } from "../lib/text";
import { AnswerText } from "./AnswerText";
import { IconCopy } from "./icons";
import { SourceList } from "./SourceList";

export const statusLabel = (t: T, s: TurnStatus): string =>
  ({ answer: t("statusAnswer"), clarify: t("statusClarify"), not_found: t("statusNotFound"), error: ERROR_LABEL })[s] ?? s;

/** The text a result shows: for a failed request, v1's error line in the current language. */
export const resultText = (t: T, res: TurnResult): string => (res.status === "error" && res.error ? errorText(t("error"), res.error) : res.answer);

const WORDS_PER_FRAME = 3;
const FLASH_MS = 1200;
const COPIED_MS = 1400;

interface Props {
  res: TurnResult;
  tid: number;
  /** Reveal the answer word by word (a fresh reply, motion allowed). */
  reveal: boolean;
}

/** The bot's side of a turn: status line, answer, sources and the copy button. */
export function Reply({ res, tid, reveal }: Props) {
  const { t } = useI18n();
  const text = resultText(t, res);
  const ids = useMemo(() => new Set(res.sources.map(sourceNumber)), [res.sources]);
  const [open, setOpen] = useState<ReadonlySet<number>>(new Set());
  const [flash, setFlash] = useState<number | null>(null);
  const [copied, setCopied] = useState(false);
  const cards = useRef(new Map<number, HTMLDivElement>());
  const timers = useRef<number[]>([]);

  // word-by-word reveal: three words per frame, then the full rendering with citation buttons
  const parts = useMemo(() => revealParts(text), [text]);
  const [shown, setShown] = useState(reveal ? 0 : parts.length);
  useEffect(() => {
    if (shown >= parts.length) return;
    const id = requestAnimationFrame(() => setShown((i) => Math.min(parts.length, i + WORDS_PER_FRAME)));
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
    navigator.clipboard
      ?.writeText(txt)
      .then(() => {
        setCopied(true);
        timers.current.push(window.setTimeout(() => setCopied(false), COPIED_MS));
      })
      .catch(() => {});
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
        <button className="act copy" onClick={copy}>
          <IconCopy />
          <span>{copied ? t("copied") : t("copy")}</span>
        </button>
      </div>
    </>
  );
}
