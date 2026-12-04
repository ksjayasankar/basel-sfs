import type { Source } from "../api/types";
import { useI18n } from "../i18n/I18nProvider";
import { hasPage, sourceNumber, srcLabel } from "../lib/sources";
import { IconDoc } from "./icons";

interface Props {
  sources: readonly Source[];
  /** Turn number, for unique element ids (v1 `src-<turn>-<n>`). */
  tid: number;
  open: ReadonlySet<number>;
  flash: number | null;
  onToggle: (n: number) => void;
  cardRef: (n: number, el: HTMLDivElement | null) => void;
}

/** The "Sources" block: one card per source, or the "no sources" line. */
export function SourceList({ sources, tid, open, flash, onToggle, cardRef }: Props) {
  const { t } = useI18n();
  return (
    <div className="sources">
      <div className="src-label">{t("sources")}</div>
      {sources.length ? (
        <div className="src-list">
          {sources.map((s, i) => {
            const n = sourceNumber(s, i);
            const isOpen = open.has(n);
            const bodyId = `src-${tid}-${n}`;
            return (
              <div key={`${n}-${i}`} className={`src${isOpen ? " open" : ""}${flash === n ? " flash" : ""}`} data-n={n} ref={(el) => cardRef(n, el)}>
                <button className="src-head" aria-expanded={isOpen} aria-controls={bodyId} onClick={() => onToggle(n)}>
                  <span className="n">{n}</span>
                  <span className="doc"><IconDoc /></span>
                  <span className="file">{s.file}</span>
                  <span className="pg">{hasPage(s) ? `${t("page")} ${s.page}` : ""}</span>
                  <span className="pm" aria-hidden="true"></span>
                </button>
                <div className="src-body" id={bodyId}>
                  <div className="src-inner">
                    <div className="ref">{srcLabel(s, t("page"))}</div>
                    {s.snippet ? <div>“{s.snippet}”</div> : null}
                    {s.url ? (
                      <div style={{ marginTop: 6 }}>
                        <a href={s.url} target="_blank" rel="noopener">{t("openDoc")} ↗</a>
                      </div>
                    ) : null}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="none">{t("noSources")}</div>
      )}
    </div>
  );
}
