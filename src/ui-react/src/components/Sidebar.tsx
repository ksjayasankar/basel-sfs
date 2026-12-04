import type { Chat } from "../state/chats";
import { LANGS, type Lang } from "../i18n/dictionaries";
import { useI18n } from "../i18n/I18nProvider";
import { BRAND_MARK, SIDEBAR_NOTE } from "../i18n/static";
import { IconChat, IconClose, IconList, IconPlus } from "./icons";
import { ModeText } from "./ModeText";
import type { View } from "./types";

interface Props {
  view: View;
  chats: readonly Chat[];
  chatId: string | null;
  modeText: string;
  onNewChat: () => void;
  onView: (v: View) => void;
  onOpenChat: (id: string) => void;
  onDeleteChat: (id: string) => void;
  onCloseNav: () => void;
}

export function Sidebar({ view, chats, chatId, modeText, onNewChat, onView, onOpenChat, onDeleteChat, onCloseNav }: Props) {
  const { t, lang, setLang } = useI18n();
  return (
    <aside className="sidebar" id="sidebar">
      <div className="sb-head">
        <a className="wordmark" href="./"><b>{BRAND_MARK}</b><span>{t("brand")}</span></a>
        <button className="icon-btn sb-close" id="close-nav" aria-label={t("menu")} onClick={onCloseNav}>
          <IconClose />
        </button>
      </div>
      <button className="sb-new" id="new-chat" onClick={onNewChat}>
        <IconPlus />
        <span>{t("newChat")}</span>
      </button>
      <nav className="sb-nav">
        <button className="sb-link" data-view="chat" aria-current={String(view === "chat") as "true" | "false"} onClick={() => onView("chat")}>
          <IconChat />
          <span>{t("chatTab")}</span>
        </button>
        <button className="sb-link" data-view="batch" aria-current={String(view === "batch") as "true" | "false"} onClick={() => onView("batch")}>
          <IconList />
          <span>{t("batchTab")}</span>
        </button>
      </nav>
      <div className="sb-label">{t("recent")}</div>
      <ul className="history" id="history">
        {chats.length ? (
          chats.map((c) => (
            <li key={c.id}>
              <button className={`h-item${c.id === chatId ? " active" : ""}`} data-chat={c.id} title={c.title} onClick={() => onOpenChat(c.id)}>
                {c.title}
              </button>
              <button className="h-del" data-del={c.id} aria-label={t("deleteChat")} onClick={() => onDeleteChat(c.id)}>×</button>
            </li>
          ))
        ) : (
          <li className="h-empty">{t("noHistory")}</li>
        )}
      </ul>
      <div className="sb-foot">
        <div className="langs" role="group" aria-label={t("language")}>
          {LANGS.map((l: Lang) => (
            <button key={l} data-lang={l} aria-pressed={l === lang} onClick={() => setLang(l)}>{l.toUpperCase()}</button>
          ))}
        </div>
        <ModeText text={modeText} />
        <span className="sb-note">{SIDEBAR_NOTE[0]}<br />{SIDEBAR_NOTE[1]}</span>
      </div>
    </aside>
  );
}
