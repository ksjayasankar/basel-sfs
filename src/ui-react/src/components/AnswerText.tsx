import { useI18n } from "../i18n/I18nProvider";
import { tokenizeAnswer } from "../lib/text";

interface Props {
  text: string;
  validIds: ReadonlySet<number>;
  onCite: (n: number) => void;
}

/** The answer with product codes on one line and `[n]` as a citation button when source n exists. */
export function AnswerText({ text, validIds, onCite }: Props) {
  const { t } = useI18n();
  return (
    <>
      {tokenizeAnswer(text, validIds).map((tok, i) =>
        tok.kind === "cite" ? (
          <button key={i} className="cite" data-n={tok.n} title={`${t("sources")} ${tok.n}`} onClick={() => onCite(tok.n)}>
            {tok.n}
          </button>
        ) : tok.kind === "code" ? (
          <span key={i} className="nw">{tok.text}</span>
        ) : (
          tok.text
        ),
      )}
    </>
  );
}
