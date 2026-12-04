import { useLayoutEffect, useRef } from "react";
import { useI18n } from "../i18n/I18nProvider";
import { prefersReducedMotion, scrollBehavior } from "../lib/browser";
import type { ChatTurn } from "../state/chats";
import { Reply } from "./Reply";

interface Props {
  turn: ChatTurn;
  /** 1, 2, ... within the open chat. */
  tid: number;
  /** Scroll this turn to the top of the view when it appears (the question just sent). */
  scrollOnMount: boolean;
  onRetry?: () => void;
  busy?: boolean;
}

/** One question and its reply (or the typing indicator while the reply is pending). */
export function Turn({ turn, tid, scrollOnMount, onRetry, busy }: Props) {
  const { t } = useI18n();
  const el = useRef<HTMLElement>(null);
  // a reply that arrives while this turn is on screen is revealed word by word; a stored one is shown at once
  const sawPending = useRef(false);
  const reveal = useRef<boolean | null>(null);
  if (turn.res === null) {
    sawPending.current = true; // also after a retry
    reveal.current = null;
  }
  if (turn.res && reveal.current === null) reveal.current = sawPending.current && !prefersReducedMotion();

  useLayoutEffect(() => {
    if (scrollOnMount) el.current?.scrollIntoView?.({ behavior: scrollBehavior(), block: "start" });
  }, [scrollOnMount]);

  return (
    <article className="turn" data-tid={tid} ref={el}>
      <div className="msg user"><div className="bubble">{turn.q}</div></div>
      <div className="msg bot">
        <span className="avatar" aria-hidden="true"></span>
        <div className="msg-body">
          {turn.res ? (
            <Reply res={turn.res} tid={tid} reveal={!!reveal.current} onRetry={onRetry} busy={busy} />
          ) : (
            <div className="typing">
              <span className="dots" aria-hidden="true"><i></i><i></i><i></i></span>
              <span>{t("thinking")}</span>
            </div>
          )}
        </div>
      </div>
    </article>
  );
}
