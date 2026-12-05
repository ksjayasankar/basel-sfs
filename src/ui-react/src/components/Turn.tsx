import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { StreamStage } from "../api/stream";
import { useI18n } from "../i18n/I18nProvider";
import { prefersReducedMotion, scrollBehavior } from "../lib/browser";
import type { ChatTurn } from "../state/chats";
import { Reply } from "./Reply";

/** What a running question shows before its result: never stored, never announced. */
export interface LiveState {
  /** When the question was sent (performance.now()). */
  startedAt: number;
  /** The last stage line of the stream; null before the first one and on the /ask fallback. */
  stage: StreamStage | null;
  /** The draft answer text so far ("" before the first delta and after a reset). */
  draft: string;
}

const STAGE_TEXT = { search: "waitSearch", rank: "waitRank", write: "waitWrite", check: "waitCheck" } as const;

/** Whole seconds since `since`, counting up once per second (also with reduced motion). */
export function Elapsed({ since }: { since: number }) {
  const secs = () => Math.max(0, Math.floor((performance.now() - since) / 1000));
  const [s, setS] = useState(secs);
  useEffect(() => {
    const id = setInterval(() => setS(secs()), 1000);
    return () => clearInterval(id);
  }, [since]);
  return <span className="elapsed">{s} s</span>;
}

interface Props {
  turn: ChatTurn;
  /** 1, 2, ... within the open chat. */
  tid: number;
  /** Scroll this turn to the top of the view when it appears (the question just sent). */
  scrollOnMount: boolean;
  /** Progress of the running question (stage, draft, start time), when this turn is the running one. */
  live?: LiveState;
  onRetry?: () => void;
  busy?: boolean;
}

/** One question and its reply (or what is happening while the reply is on its way). */
export function Turn({ turn, tid, scrollOnMount, live, onRetry, busy }: Props) {
  const { t } = useI18n();
  const el = useRef<HTMLElement>(null);
  const fallbackStart = useRef(performance.now());
  // a reply that arrives while this turn is on screen is revealed word by word, unless its draft was streamed;
  // a stored one is shown at once
  const sawPending = useRef(false);
  const sawDraft = useRef(false);
  const reveal = useRef<boolean | null>(null);
  if (turn.res === null) {
    sawPending.current = true; // also after a retry
    reveal.current = null;
    if (live?.draft) sawDraft.current = true;
  }
  if (turn.res && reveal.current === null) reveal.current = sawPending.current && !sawDraft.current && !prefersReducedMotion();
  if (turn.res) sawDraft.current = false;

  useLayoutEffect(() => {
    if (scrollOnMount) el.current?.scrollIntoView?.({ behavior: scrollBehavior(), block: "start" });
  }, [scrollOnMount]);

  const since = live?.startedAt ?? fallbackStart.current;
  let body;
  if (turn.res) {
    body = <Reply res={turn.res} tid={tid} reveal={!!reveal.current} onRetry={onRetry} busy={busy} />;
  } else if (live?.draft) {
    // the model's text before the server's checks: no green chip, no sources, no citation buttons
    body = (
      <>
        <div className="meta">
          <span className="status draft">{t("draftChip")}</span>
          <Elapsed since={since} />
        </div>
        <p className="answer-text draft-text">{live.draft}</p>
      </>
    );
  } else {
    body = (
      <div className="typing">
        <span className="dots" aria-hidden="true"><i></i><i></i><i></i></span>
        <span className="typing-text">{live?.stage ? t(STAGE_TEXT[live.stage]) : t("thinking")}</span>
        <Elapsed since={since} />
      </div>
    );
  }

  return (
    <article className="turn" data-tid={tid} ref={el}>
      <div className="msg user"><div className="bubble">{turn.q}</div></div>
      {turn.sent ? <p className="sent-note">{t("sentTogether")}</p> : null}
      <div className="msg bot">
        <span className="avatar" aria-hidden="true"></span>
        <div className="msg-body">{body}</div>
      </div>
    </article>
  );
}
