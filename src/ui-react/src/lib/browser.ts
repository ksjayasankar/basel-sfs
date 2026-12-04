// Small browser helpers (side effects; kept out of components so they can be stubbed).

const query = (q: string): boolean => typeof window.matchMedia === "function" && window.matchMedia(q).matches;
export const prefersReducedMotion = (): boolean => query("(prefers-reduced-motion: reduce)");
export const hasFinePointer = (): boolean => query("(pointer: fine)");
export const scrollBehavior = (): ScrollBehavior => (prefersReducedMotion() ? "auto" : "smooth");

/** Offers `text` as a file download. */
export function download(name: string, text: string, type: string): void {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/** A new chat id, as v1: time in base 36 plus four random characters. */
export const newChatId = (): string => Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
