// Copy to the clipboard. The Clipboard API exists only in secure contexts (https, localhost); a page served
// over plain http from another machine has none, so the old hidden-field method is the fallback.

/** Copies with a hidden text field and `document.execCommand("copy")`; false when the browser refuses. */
export function copyWithField(text: string, doc: Document = document): boolean {
  const field = doc.createElement("textarea");
  field.value = text;
  field.setAttribute("readonly", "");
  field.style.position = "fixed";
  field.style.top = "0";
  field.style.left = "-9999px";
  field.style.opacity = "0";
  const active = doc.activeElement as HTMLElement | null;
  doc.body.appendChild(field);
  try {
    field.select();
    return typeof doc.execCommand === "function" && doc.execCommand("copy");
  } catch {
    return false;
  } finally {
    field.remove();
    active?.focus?.();
  }
}

/** Copies `text`: Clipboard API first, then the hidden field. Resolves to whether it worked. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* refused: try the field */
  }
  return copyWithField(text);
}
