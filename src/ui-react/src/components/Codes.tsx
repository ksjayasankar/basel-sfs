import { splitCodes } from "../lib/text";

/** Text with product codes kept on one line (`<span class="nw">`). */
export function Codes({ text }: { text: string }) {
  return (
    <>
      {splitCodes(text).map((tok, i) => (tok.kind === "code" ? <span className="nw" key={i}>{tok.text}</span> : tok.kind === "text" ? tok.text : null))}
    </>
  );
}
