/** "Live · <API address>" with the green dot (class `live`). There is no mock mode. */
export function ModeText({ text, className = "" }: { text: string; className?: string }) {
  return <span className={`mode-text live${className ? ` ${className}` : ""}`}>{text}</span>;
}
