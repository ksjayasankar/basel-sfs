import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { store } from "../state/storage";
import { DICTS, isLang, type Dict, type Lang } from "./dictionaries";

export const LANG_KEY = "sfs.lang";

/** v1 rule: the `lang` URL parameter, then the stored language, then German; an unknown value becomes English. */
export function initialLang(search: string = location.search): Lang {
  const wanted = new URLSearchParams(search).get("lang") || store.get(LANG_KEY) || "de";
  return isLang(wanted) ? wanted : "en";
}

export type T = <K extends keyof Dict>(key: K) => Dict[K];

export function makeT(lang: Lang): T {
  return (key) => DICTS[lang][key] ?? DICTS.en[key];
}

interface I18nValue {
  lang: Lang;
  /** The whole dictionary of the current language (for example as error texts). */
  dict: Dict;
  setLang: (lang: Lang) => void;
  t: T;
}

const I18nContext = createContext<I18nValue | null>(null);

export function I18nProvider({ children, initial }: { children: ReactNode; initial?: Lang }) {
  const [lang, setLangState] = useState<Lang>(() => initial ?? initialLang());
  const setLang = useCallback((next: Lang) => {
    setLangState(next);
    store.set(LANG_KEY, next);
  }, []);
  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);
  const value = useMemo(() => ({ lang, dict: DICTS[lang], setLang, t: makeT(lang) }), [lang, setLang]);
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nValue {
  const value = useContext(I18nContext);
  if (!value) throw new Error("useI18n outside I18nProvider");
  return value;
}
