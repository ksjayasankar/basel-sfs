import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { I18nProvider } from "../i18n/I18nProvider";
import type { CreateOptions, Scene3D } from "../scene/scene3d.js";

// The real scene is tested in src/scene/scene3d.test.ts; here a fake records what the welcome asks of it.
const { create } = vi.hoisted(() => ({ create: vi.fn() }));
vi.mock("../scene/scene3d.js", () => ({ create }));

function fakeScene(): Scene3D {
  return { start: vi.fn(), setProgress: vi.fn(), highlight: vi.fn(), setSystem: vi.fn(), relayout: vi.fn(), snap: vi.fn(), dispose: vi.fn() };
}

const renderApp = () =>
  render(
    <I18nProvider initial="en">
      <App apiBase="http://api.test" />
    </I18nProvider>,
  );
const $ = (sel: string) => document.querySelector(sel) as HTMLElement;
const lastOptions = () => create.mock.calls.at(-1)?.[0] as CreateOptions;

let scene: Scene3D;
beforeEach(() => {
  history.replaceState(null, "", "/");
  scene = fakeScene();
  create.mockReset();
  create.mockImplementation(() => scene);
});
afterEach(() => vi.unstubAllGlobals());

describe("3D welcome stage", () => {
  it("creates the scene with the canvas, pins and callouts, starts it, and disposes it on unmount", async () => {
    const view = renderApp();
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    const opts = lastOptions();
    expect(opts.canvas).toBe($("canvas#scene"));
    expect(opts.pins?.map((p) => p.dataset.id)).toEqual(["zoom", "examples", "batch", "ask"]);
    expect(opts.callouts?.map((c) => c.dataset.id)).toEqual(["plate", "sleeve", "wplate", "screw", "membrane", "insulation", "deck"]);
    expect(scene.setSystem).toHaveBeenCalledWith("isotak");
    expect(scene.start).toHaveBeenCalled();
    expect(window.sfsScene).toBe(scene);
    expect($("#welcome").classList.contains("no3d")).toBe(false);
    await waitFor(() => expect($("#stage-sticky").classList.contains("ready")).toBe(true));
    view.unmount();
    expect(scene.dispose).toHaveBeenCalledTimes(1);
    expect(window.sfsScene).toBeUndefined();
  });

  it("falls back to the text welcome when the scene cannot be created", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    create.mockImplementation(() => {
      throw new Error("WebGL unavailable");
    });
    renderApp();
    await waitFor(() => expect($("#welcome").classList.contains("no3d")).toBe(true));
    expect(warn).toHaveBeenCalledWith("3D welcome unavailable:", expect.any(Error));
    expect($("#steps-fill").style.transform).toBe("scaleX(0.0000)");
  });

  it("follows the scroll: progress, stage step, step buttons and fill bar", async () => {
    let resized: () => void = () => {};
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(cb: () => void) {
          resized = cb;
        }
        observe() {}
        disconnect() {}
      },
    );
    renderApp();
    await waitFor(() => expect(create).toHaveBeenCalled());
    const scroller = $("#scroll");
    const stage = $("#stage");
    Object.defineProperty(scroller, "clientHeight", { configurable: true, value: 1000 });
    Object.defineProperty(stage, "offsetHeight", { configurable: true, value: 4400 });
    Object.defineProperty(stage, "offsetTop", { configurable: true, value: 0 });
    act(() => resized());
    expect(scroller.style.getPropertyValue("--sh")).toBe("1000px");
    scroller.scrollTop = 1700;
    act(() => {
      scroller.dispatchEvent(new Event("scroll"));
    });
    expect(scene.setProgress).toHaveBeenLastCalledWith(0.5);
    expect($("#stage-sticky").dataset.stage).toBe("1");
    expect($('.steps [data-go="1"]').getAttribute("aria-current")).toBe("true");
    expect($('.steps [data-go="0"]').getAttribute("aria-current")).toBe("false");
    expect($("#steps-fill").style.transform).toBe("scaleX(0.5000)");

    scroller.scrollTop = 3400;
    act(() => {
      scroller.dispatchEvent(new Event("scroll"));
    });
    expect(scene.setProgress).toHaveBeenLastCalledWith(1);
    expect($("#stage-sticky").dataset.stage).toBe("2");
    expect(lastOptions().avoid?.()).toMatchObject({ panel: expect.any(Object), floor: expect.any(Object) });

    const scrollTo = vi.fn();
    scroller.scrollTo = scrollTo as typeof scroller.scrollTo;
    await userEvent.setup().click($('.steps [data-go="1"]'));
    expect(scrollTo).toHaveBeenCalledWith({ top: 0.465 * 3400, behavior: "smooth" });
  });

  it("switches the system in the scene, the buttons and the description", async () => {
    const user = userEvent.setup();
    renderApp();
    await waitFor(() => expect(create).toHaveBeenCalled());
    await user.click($('[data-system="isofast"]'));
    expect(scene.setSystem).toHaveBeenLastCalledWith("isofast");
    expect($('[data-system="isofast"]').getAttribute("aria-pressed")).toBe("true");
    expect($('[data-system="isotak"]').getAttribute("aria-pressed")).toBe("false");
    expect($("#sys-desc").textContent).toBe("Screw + metal stress plate.");
  });

  it("runs the pin actions and prefills the part questions (screw depends on the system)", async () => {
    const user = userEvent.setup();
    renderApp();
    await waitFor(() => expect(create).toHaveBeenCalled());
    // the canvas click calls .click() on the element, like the scene does
    act(() => $('.callout[data-id="screw"]').click());
    expect((screen.getByLabelText("Question") as HTMLTextAreaElement).value).toBe("Which screw goes with isotak RP48/RP75 sleeves on a steel deck?");
    await user.click($('[data-system="isoweld"]'));
    act(() => $('.callout[data-id="screw"]').click());
    expect((screen.getByLabelText("Question") as HTMLTextAreaElement).value).toBe("Which screw is used with isoweld plates on a steel deck?");
    expect($("#field").classList.contains("flash")).toBe(true);

    act(() => $('.pin[data-id="batch"]').click());
    expect($("#view-batch").classList.contains("active")).toBe(true);
    await user.click($('[data-view="chat"]'));
    act(() => $('.pin[data-id="ask"]').click());
    expect(document.activeElement).toBe(screen.getByLabelText("Question"));
  });

  it("marks hover and focus in both directions", async () => {
    renderApp();
    await waitFor(() => expect(create).toHaveBeenCalled());
    const pin = $('.pin[data-id="zoom"]');
    act(() => {
      pin.dispatchEvent(new PointerEvent("pointerover", { bubbles: true }));
    });
    expect(pin.classList.contains("hot")).toBe(true);
    expect(scene.highlight).toHaveBeenLastCalledWith("zoom");
    act(() => {
      pin.dispatchEvent(new PointerEvent("pointerout", { bubbles: true }));
    });
    expect(pin.classList.contains("hot")).toBe(false);
    act(() => lastOptions().onHover?.("plate"));
    expect($('.callout[data-id="plate"]').classList.contains("hot")).toBe(true);
    expect(scene.highlight).toHaveBeenLastCalledWith("plate");
  });

  it("measures the labels again after a language switch", async () => {
    const user = userEvent.setup();
    renderApp();
    await waitFor(() => expect(create).toHaveBeenCalled());
    const before = vi.mocked(scene.relayout).mock.calls.length;
    await user.click(screen.getByRole("button", { name: "FR" }));
    expect(vi.mocked(scene.relayout).mock.calls.length).toBe(before + 1);
    expect($('.pin[data-id="zoom"] .lbl').textContent).toBe("1Fixation de toiture");
  });

  it("keeps one scene across chats and new chats", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ status: "not_found", answer: "No.", sources: [], response_time_ms: 5, llm_used: false }), { status: 200 })),
    );
    const user = userEvent.setup();
    renderApp();
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    for (const q of ["One", "Two"]) {
      await user.type(screen.getByLabelText("Question"), `${q}{Enter}`);
      await waitFor(() => expect($(".meta .status")).not.toBeNull());
      expect($("#welcome").hidden).toBe(true);
      await user.click($("#new-chat"));
      expect($("#welcome").hidden).toBe(false);
      expect($(".pin")).not.toBeNull();
    }
    expect(create).toHaveBeenCalledTimes(1);
    expect(scene.dispose).not.toHaveBeenCalled();
  });
});
