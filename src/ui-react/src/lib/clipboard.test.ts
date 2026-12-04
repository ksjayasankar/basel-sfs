import { afterEach, describe, expect, it, vi } from "vitest";
import { copyText } from "./clipboard";

const setClipboard = (value: unknown) => Object.defineProperty(navigator, "clipboard", { configurable: true, value });

afterEach(() => {
  setClipboard(undefined);
  // @ts-expect-error remove the stub
  delete document.execCommand;
});

describe("copyText (E9)", () => {
  it("uses the Clipboard API when it works", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    setClipboard({ writeText });
    document.execCommand = vi.fn(() => true);
    expect(await copyText("abc")).toBe(true);
    expect(writeText).toHaveBeenCalledWith("abc");
    expect(document.execCommand).not.toHaveBeenCalled();
  });
  it("falls back to a hidden field when the API is missing or refuses", async () => {
    let copied = "";
    document.execCommand = vi.fn(() => {
      copied = (document.activeElement as HTMLTextAreaElement | null)?.value ?? (document.querySelector("textarea") as HTMLTextAreaElement).value;
      return true;
    });
    setClipboard(undefined);
    expect(await copyText("one")).toBe(true);
    expect(copied).toBe("one");
    setClipboard({ writeText: vi.fn().mockRejectedValue(new Error("NotAllowedError")) });
    expect(await copyText("two")).toBe(true);
    expect(copied).toBe("two");
    expect(document.querySelector("textarea")).toBeNull(); // the field is removed again
  });
  it("reports failure when both refuse", async () => {
    setClipboard(undefined);
    document.execCommand = vi.fn(() => false);
    expect(await copyText("x")).toBe(false);
    document.execCommand = vi.fn(() => {
      throw new Error("no");
    });
    expect(await copyText("x")).toBe(false);
  });
});
