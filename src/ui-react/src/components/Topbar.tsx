import { useI18n } from "../i18n/I18nProvider";
import { BRAND_MARK } from "../i18n/static";
import { IconMenu, IconPlus } from "./icons";
import { ModeText } from "./ModeText";

interface Props {
  title: string;
  modeText: string;
  onMenu: () => void;
  onNewChat: () => void;
}

export function Topbar({ title, modeText, onMenu, onNewChat }: Props) {
  const { t } = useI18n();
  return (
    <header className="topbar">
      <button className="icon-btn" id="menu" aria-label={t("menu")} onClick={onMenu}>
        <IconMenu />
      </button>
      <b className="top-sfs">{BRAND_MARK}</b>
      <div className="top-title" id="top-title">{title}</div>
      <ModeText text={modeText} className="top-mode" />
      <button className="icon-btn top-new" id="new-chat-top" aria-label={t("newChat")} onClick={onNewChat}>
        <IconPlus size={16} />
      </button>
    </header>
  );
}
