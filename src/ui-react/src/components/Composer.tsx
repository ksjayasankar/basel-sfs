import { useImperativeHandle, useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent, type Ref } from "react";
import { useI18n } from "../i18n/I18nProvider";
import { QUESTION_ARIA } from "../i18n/static";
import { IconSend } from "./icons";
import { ModeText } from "./ModeText";

export const MAX_INPUT_HEIGHT = 180;

/** What the rest of the app may do with the question field. */
export interface ComposerHandle {
  /** Empties the field. */
  clear: () => void;
  /** Focuses the field and flashes its frame. */
  focusFlash: () => void;
  /** Focuses the field without the flash. */
  focus: () => void;
  /** Puts `text` into the field, caret at the end, focused and flashed (v1 `prefill`). */
  prefill: (text: string) => void;
}

interface Props {
  busy: boolean;
  modeText: string;
  onSend: (text: string) => void;
  ref?: Ref<ComposerHandle>;
}

export function Composer({ busy, modeText, onSend, ref }: Props) {
  const { t } = useI18n();
  const [value, setValue] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  const field = useRef<HTMLDivElement>(null);
  const caret = useRef<number | null>(null);

  const focusFlash = () => {
    input.current?.focus();
    const f = field.current;
    if (!f) return;
    f.classList.remove("flash");
    void f.offsetWidth; // restart the animation
    f.classList.add("flash");
  };

  useImperativeHandle(ref, () => ({
    clear: () => setValue(""),
    focus: () => input.current?.focus(),
    focusFlash,
    prefill: (text: string) => {
      if (!text) return;
      caret.current = text.length;
      setValue(text);
    },
  }));

  // auto-size up to 180 px, and finish a prefill once the text is in the field
  useLayoutEffect(() => {
    const el = input.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, MAX_INPUT_HEIGHT) + "px";
    if (caret.current != null) {
      const at = caret.current;
      caret.current = null;
      focusFlash();
      el.setSelectionRange(at, at);
    }
  }, [value]);

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      onSend(value);
    }
  };
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    onSend(value);
  };

  return (
    <form className="composer" id="form" onSubmit={onSubmit}>
      <div className="composer-in">
        <div className="field" id="field" ref={field}>
          <textarea
            id="input"
            ref={input}
            rows={1}
            placeholder={t("placeholder")}
            aria-label={QUESTION_ARIA}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={onKeyDown}
          />
          <button type="submit" className="send" id="send" aria-label={t("send")} disabled={busy}>
            <IconSend />
          </button>
        </div>
        <p className="fine"><span className="warn-txt">{t("disclaimer")}</span><ModeText text={modeText} /></p>
      </div>
    </form>
  );
}
