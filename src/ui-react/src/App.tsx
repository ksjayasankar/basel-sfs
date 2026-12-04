import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { apiBaseFrom, ask, DEFAULT_TIMEOUT_MS, toTurnResult } from "./api/ask";
import { Batch } from "./components/Batch";
import { Composer, type ComposerHandle } from "./components/Composer";
import { Sidebar } from "./components/Sidebar";
import { Topbar } from "./components/Topbar";
import { resultText, statusLabel } from "./components/Reply";
import { Turn } from "./components/Turn";
import type { View } from "./components/types";
import { Welcome } from "./components/Welcome";
import { useI18n } from "./i18n/I18nProvider";
import { hasFinePointer, newChatId } from "./lib/browser";
import { addTurn, removeChat, replaceTurn, setTurnResult, useChats, type ChatTurn } from "./state/chats";

const viewFromHash = (): View => (location.hash === "#batch" ? "batch" : "chat");

interface Props {
  /** API address; default: the `api` URL parameter, else this page's origin. */
  apiBase?: string;
  timeoutMs?: number;
}

export function App({ apiBase: apiBaseProp, timeoutMs = DEFAULT_TIMEOUT_MS }: Props) {
  const { t, lang, dict } = useI18n();
  const apiBase = useMemo(() => apiBaseProp ?? apiBaseFrom(), [apiBaseProp]);
  const modeText = `${t("live")} · ${apiBase}`;

  const { chats, update } = useChats();
  const [chatId, setChatIdState] = useState<string | null>(null);
  const chatIdRef = useRef<string | null>(null);
  const setChatId = (id: string | null) => {
    chatIdRef.current = id;
    setChatIdState(id);
  };
  const [view, setView] = useState<View>(viewFromHash);
  const [navOpen, setNavOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [justSent, setJustSent] = useState<ChatTurn | null>(null);
  // the finished reply, for screen readers (a polite live region; never the typing indicator)
  const [announce, setAnnounce] = useState("");
  const [scrollTo, setScrollTo] = useState<{ where: "top" | "bottom"; n: number } | null>(null);
  const composer = useRef<ComposerHandle>(null);
  const scroll = useRef<HTMLDivElement>(null);

  const current = chats.find((c) => c.id === chatId);
  const showWelcome = !current || current.turns.length === 0;
  const title = view === "batch" ? t("batchTitle") : current ? current.title : t("newChat");

  // ---------- drawer ----------
  const closeNav = useCallback(() => setNavOpen(false), []);
  useEffect(() => {
    document.body.classList.toggle("nav-open", navOpen);
  }, [navOpen]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setNavOpen(false);
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, []);

  // ---------- views and #batch ----------
  const showView = useCallback((v: View) => {
    setView(v);
    const want = v === "batch" ? "#batch" : "";
    if (location.hash !== want) history.replaceState(null, "", location.pathname + location.search + want);
    setNavOpen(false);
  }, []);
  useEffect(() => {
    const onHash = () => showView(viewFromHash());
    addEventListener("hashchange", onHash);
    return () => removeEventListener("hashchange", onHash);
  }, [showView]);

  // ---------- scroll requests (open chat: bottom; new chat: top) ----------
  useLayoutEffect(() => {
    const el = scroll.current;
    if (!el || !scrollTo) return;
    el.scrollTop = scrollTo.where === "top" ? 0 : el.scrollHeight;
  }, [scrollTo]);

  // ---------- sending ----------
  /** Asks the turn's question and stores the result in that turn of chat `id`, wherever the user is by then. */
  const runTurn = useCallback(
    async (id: string, turn: ChatTurn) => {
      busyRef.current = true;
      setBusy(true);
      setAnnounce("");
      const res = toTurnResult(await ask(turn.q, lang, { apiBase, timeoutMs }), dict);
      update((prev) => setTurnResult(prev, id, turn, res));
      busyRef.current = false;
      setBusy(false);
      if (chatIdRef.current === id) {
        setAnnounce(`${statusLabel(t, res.status)}. ${resultText(dict, res)}`);
        if (hasFinePointer()) composer.current?.focus();
      }
    },
    [apiBase, lang, dict, t, timeoutMs, update],
  );

  const send = useCallback(
    async (raw: string) => {
      const question = (raw || "").trim();
      if (!question || busyRef.current) return;
      busyRef.current = true;
      composer.current?.clear();
      showView("chat");

      const id = chatIdRef.current ?? newChatId();
      const turn: ChatTurn = { q: question, res: null };
      update((prev) => addTurn(prev, id, turn));
      setChatId(id);
      setJustSent(turn);
      await runTurn(id, turn);
    },
    [showView, update, runTurn],
  );

  /** The same question again in the same turn: typing indicator, then the new result replaces the error. */
  const retry = (turn: ChatTurn) => {
    const id = chatIdRef.current;
    if (!id || busyRef.current) return;
    const fresh: ChatTurn = { q: turn.q, res: null };
    update((prev) => replaceTurn(prev, id, turn, fresh));
    void runTurn(id, fresh);
  };

  const openChat = (id: string) => {
    if (!chats.some((c) => c.id === id)) return;
    setChatId(id);
    setJustSent(null);
    showView("chat");
    setScrollTo({ where: "bottom", n: Date.now() });
  };

  const newChat = () => {
    setChatId(null);
    setJustSent(null);
    showView("chat");
    setScrollTo({ where: "top", n: Date.now() });
    if (hasFinePointer()) composer.current?.focus();
  };

  const deleteChat = (id: string) => {
    update((prev) => removeChat(prev, id));
    if (id === chatIdRef.current) newChat();
  };

  // ---------- boot: deep link ?q= sends on arrival, then leaves the address ----------
  const booted = useRef(false);
  useEffect(() => {
    if (booted.current) return;
    booted.current = true;
    const params = new URLSearchParams(location.search);
    const q0 = params.get("q");
    if (q0) {
      params.delete("q");
      const rest = params.toString();
      history.replaceState(null, "", location.pathname + (rest ? `?${rest}` : "") + location.hash);
      void send(q0);
    } else if (hasFinePointer()) {
      composer.current?.focus();
    }
  }, [send]);

  return (
    <div className="app">
      <Sidebar
        view={view}
        chats={chats}
        chatId={chatId}
        modeText={modeText}
        onNewChat={newChat}
        onView={showView}
        onOpenChat={openChat}
        onDeleteChat={deleteChat}
        onCloseNav={closeNav}
      />
      <div className="scrim" id="scrim" onClick={closeNav}></div>

      <main className="main">
        <Topbar title={title} modeText={modeText} onMenu={() => setNavOpen(true)} onNewChat={newChat} />

        <section id="view-chat" className={`view${view === "chat" ? " active" : ""}`}>
          <div className="scroll" id="scroll" ref={scroll}>
            <Welcome
              hidden={!showWelcome}
              scrollRef={scroll}
              onExample={(q) => void send(q)}
              onPrefill={(q) => composer.current?.prefill(q)}
              onAsk={() => composer.current?.focusFlash()}
              onBatch={() => showView("batch")}
            />
            <div className="thread" id="thread" hidden={showWelcome} key={chatId ?? "new"}>
              {current?.turns.map((turn, i) => (
                <Turn key={i} turn={turn} tid={i + 1} scrollOnMount={turn === justSent} onRetry={() => retry(turn)} busy={busy} />
              ))}
            </div>
          </div>
          <div className="sr-only" id="announce" role="status" aria-live="polite" aria-atomic="true">{announce}</div>
          <Composer ref={composer} busy={busy} modeText={modeText} onSend={(text) => void send(text)} />
        </section>

        <section id="view-batch" className={`view${view === "batch" ? " active" : ""}`}>
          <div className="scroll">
            <Batch apiBase={apiBase} timeoutMs={timeoutMs} />
          </div>
        </section>
      </main>
    </div>
  );
}
