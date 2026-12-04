// Tests for the 3D welcome scene. jsdom has no WebGL, so the success paths use a fake renderer
// (three's WebGLRenderer swapped out through vi.mock); everything else in three.js is the real thing.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Camera, Color, Material, Mesh, Object3D, Scene, Texture } from "three";
import { create, type Scene3D } from "./scene3d.js";

interface FakeRenderer {
  renders: number;
  disposed: number;
  lastScene: Scene | null;
  lastCamera: Camera | null;
}

const state = vi.hoisted(() => ({ fake: false, noContext: false, renderers: [] as FakeRenderer[] }));

vi.mock("three", async (importOriginal) => {
  const THREE = await importOriginal<typeof import("three")>();
  class Fake implements FakeRenderer {
    renders = 0;
    disposed = 0;
    lastScene: Scene | null = null;
    lastCamera: Camera | null = null;
    shadowMap = { enabled: false, type: 0 };
    outputEncoding = 0;
    toneMapping = 0;
    toneMappingExposure = 1;
    getContext() { return state.noContext ? null : {}; }
    setPixelRatio() {}
    setSize() {}
    render(scene: Scene, camera: Camera) { this.renders++; this.lastScene = scene; this.lastCamera = camera; }
    dispose() { this.disposed++; }
  }
  // a constructor that returns another object: `new WebGLRenderer(...)` yields the fake or the real one
  function WebGLRenderer(params?: ConstructorParameters<typeof THREE.WebGLRenderer>[0]) {
    if (!state.fake) return new THREE.WebGLRenderer(params);
    const r = new Fake();
    state.renderers.push(r);
    return r;
  }
  return { ...THREE, WebGLRenderer };
});

// ---------- DOM: the welcome markup of src/ui/index.html (pins and callouts) ----------
const MARKUP = `
  <canvas id="scene"></canvas>
  <button class="pin" data-id="zoom" data-side="right"><span class="pin-in"><span class="lbl">1</span></span></button>
  <button class="pin" data-id="examples" data-side="left"><span class="pin-in"><span class="lbl">2</span></span></button>
  <button class="pin" data-id="batch" data-side="right"><span class="pin-in"><span class="lbl">3</span></span></button>
  <button class="pin" data-id="ask" data-side="right"><span class="pin-in"><span class="lbl">4</span></span></button>
  <button class="callout part" data-id="plate" data-sys="isofast" data-side="right"><span class="c-in">plate</span></button>
  <button class="callout part" data-id="sleeve" data-sys="isotak" data-side="right"><span class="c-in">sleeve</span></button>
  <button class="callout part" data-id="wplate" data-sys="isoweld" data-side="right"><span class="c-in">wplate</span></button>
  <button class="callout part" data-id="screw" data-side="right"><span class="c-in">screw</span></button>
  <div class="callout info" data-id="membrane" data-side="left"><span class="c-in">membrane</span></div>
  <div class="callout info" data-id="insulation" data-side="left"><span class="c-in">insulation</span></div>
  <div class="callout info" data-id="deck" data-side="right"><span class="c-in">deck</span></div>`;

class FakeResizeObserver {
  static all: FakeResizeObserver[] = [];
  disconnected = false;
  constructor(public cb: () => void) { FakeResizeObserver.all.push(this); }
  observe() {}
  disconnect() { this.disconnected = true; }
}
class FakeIntersectionObserver {
  static all: FakeIntersectionObserver[] = [];
  disconnected = false;
  constructor(public cb: (entries: { isIntersecting: boolean }[]) => void) { FakeIntersectionObserver.all.push(this); }
  observe() {}
  disconnect() { this.disconnected = true; }
}

// canvas 2D context for the procedural textures (jsdom has none)
function fake2d(w0 = 1, h0 = 1) {
  return {
    fillStyle: "", strokeStyle: "", lineWidth: 1, font: "", globalAlpha: 1,
    fillRect() {}, strokeRect() {}, save() {}, restore() {}, fillText() {}, beginPath() {}, moveTo() {}, lineTo() {}, fill() {}, stroke() {},
    measureText: () => ({ width: 100 }),
    createLinearGradient: () => ({ addColorStop() {} }),
    getImageData: (_x: number, _y: number, w = w0, h = h0) => ({ data: new Uint8ClampedArray(w * h * 4), width: w, height: h }),
    putImageData() {},
  };
}

let frames: FrameRequestCallback[] = [];
let canvas: HTMLCanvasElement;
let rect: ReturnType<typeof vi.fn>;
const $$ = (sel: string) => [...document.querySelectorAll<HTMLElement>(sel)];
const on = (sel: string) => $$(sel).filter((el) => el.classList.contains("on")).map((el) => el.dataset.id);

beforeEach(() => {
  document.body.innerHTML = MARKUP;
  canvas = document.querySelector("canvas")!;
  rect = vi.fn(() => ({ left: 0, top: 0, right: 800, bottom: 600, width: 800, height: 600, x: 0, y: 0, toJSON() {} }));
  canvas.getBoundingClientRect = rect as unknown as () => DOMRect;
  FakeResizeObserver.all = [];
  FakeIntersectionObserver.all = [];
  frames = [];
  vi.stubGlobal("ResizeObserver", FakeResizeObserver);
  vi.stubGlobal("IntersectionObserver", FakeIntersectionObserver);
  vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => { frames.push(cb); return frames.length; });
  vi.stubGlobal("cancelAnimationFrame", vi.fn());
  state.fake = false;
  state.noContext = false;
  state.renderers = [];
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("scene3d module", () => {
  it("exports create", () => {
    expect(typeof create).toBe("function");
  });

  it("throws without WebGL, so the caller falls back to the text welcome (v1: class no3d)", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});   // three logs the failure before rethrowing
    const welcome = document.createElement("div");
    let scene: Scene3D | null = null;
    try {
      scene = create({ canvas, pins: $$(".pin"), callouts: $$(".callout") });
    } catch {
      welcome.classList.add("no3d");   // what init3d() in src/ui/app.js does
    }
    expect(scene).toBeNull();
    expect(welcome.classList.contains("no3d")).toBe(true);
    expect(FakeResizeObserver.all).toHaveLength(0);   // nothing was set up that would need disposing
  });

  it("throws 'WebGL unavailable' when the renderer comes back without a context", () => {
    state.fake = true;
    state.noContext = true;
    expect(() => create({ canvas })).toThrow("WebGL unavailable");
  });
});

describe("scene3d with a fake renderer", () => {
  let scene: Scene3D;
  let renderer: FakeRenderer;
  beforeEach(() => {
    state.fake = true;
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      function (this: HTMLCanvasElement, kind: string) { return kind === "2d" ? fake2d(this.width, this.height) : null; } as unknown as HTMLCanvasElement["getContext"],
    );
    scene = create({ canvas, pins: $$(".pin"), callouts: $$(".callout"), reduce: true });
    renderer = state.renderers[0]!;
  });
  afterEach(() => scene.dispose());

  const camAt = () => renderer.lastCamera!.position;
  const expectCam = (x: number, y: number, z: number) => {
    expect(camAt().x).toBeCloseTo(x, 3);
    expect(camAt().y).toBeCloseTo(y, 3);
    expect(camAt().z).toBeCloseTo(z, 3);
  };

  it("start() schedules the animation loop and a frame renders", () => {
    scene.start();
    expect(frames).toHaveLength(1);
    frames[0]!(0);
    expect(renderer.renders).toBe(1);
  });

  it("setProgress 0: street view, no pins, no callouts", () => {
    scene.setProgress(0);
    scene.snap();
    expectCam(-30, 4.5, 66);
    expect(on(".pin")).toEqual([]);
    expect(on(".callout")).toEqual([]);
  });

  it("setProgress 0.5: aerial roof view, pins shown, callouts hidden", () => {
    scene.setProgress(0.5);
    scene.snap();
    expectCam(52, 49, 68);
    expect(on(".pin")).toEqual(["zoom", "examples", "batch", "ask"]);
    expect(on(".callout")).toEqual([]);
    const zoom = document.querySelector<HTMLElement>('.pin[data-id="zoom"]')!;
    expect(zoom.tabIndex).toBe(0);
    expect(zoom.getAttribute("aria-hidden")).toBe("false");
    expect(zoom.style.transform).toMatch(/^translate3d\(/);
  });

  it("setProgress 1: cutaway, parts of the default system (isotak) shown, pins hidden", () => {
    scene.setProgress(1);
    scene.snap();
    expectCam(14.6 + 0.88, 18.83 + 0.84, -12.65 + 12 * 1.5 + 0.09 + 2.55);
    expect(on(".pin")).toEqual([]);
    const parts = on(".callout.part");
    expect(parts).toContain("sleeve");
    expect(parts).not.toContain("plate");
    expect(parts).not.toContain("wplate");
  });

  it("setProgress clamps to 0..1", () => {
    scene.setProgress(-2);
    scene.snap();
    expectCam(-30, 4.5, 66);
    scene.setProgress(5);
    scene.snap();
    expectCam(14.6 + 0.88, 18.83 + 0.84, -12.65 + 12 * 1.5 + 0.09 + 2.55);
  });

  it("setSystem switches the part callouts shown in the cutaway; unknown names are ignored", () => {
    scene.setProgress(1);
    scene.setSystem("isofast");
    scene.snap();
    expect(on(".callout.part")).toContain("plate");
    expect(on(".callout.part")).not.toContain("sleeve");
    scene.setSystem("isoweld");
    scene.snap();
    expect(on(".callout.part")).toContain("wplate");
    expect(on(".callout.part")).not.toContain("plate");
    (scene.setSystem as (k: string) => void)("nope");
    scene.snap();
    expect(on(".callout.part")).toContain("wplate");
  });

  it("highlight glows only the highlighted object, null fades it out", () => {
    const meshes = () => { const a: Mesh[] = []; renderer.lastScene!.traverse((o: Object3D) => { if ((o as Mesh).isMesh) a.push(o as Mesh); }); return a; };
    type Lit = Material & { emissive?: Color; emissiveIntensity?: number };
    const glow = (m: Mesh) => ([] as Lit[]).concat(m.material as Lit | Lit[]).some((x) => !!x.emissive && x.emissive.getHex() !== 0 && (x.emissiveIntensity ?? 0) > 1e-3);
    scene.setProgress(0.5);
    scene.snap();
    expect(meshes().filter(glow)).toEqual([]);
    scene.highlight("examples");
    scene.snap();
    const lit = meshes().filter(glow);
    expect(lit).toHaveLength(1);
    expect((lit[0] as Mesh & { isInstancedMesh?: boolean }).isInstancedMesh).toBe(true);   // the solar panels
    scene.highlight(null);
    for (let i = 0; i < 40; i++) scene.snap();
    expect(meshes().filter(glow)).toEqual([]);
  });

  it("dispose() stops the loop, removes observers and listeners, frees resources, and is safe twice", () => {
    scene.start();
    scene.snap();
    const bg = renderer.lastScene!.background as Texture;
    const bgDisposed = vi.fn();
    bg.addEventListener("dispose", bgDisposed);
    scene.dispose();
    expect(() => scene.dispose()).not.toThrow();
    expect(renderer.disposed).toBe(1);
    expect(bgDisposed).toHaveBeenCalledTimes(1);
    expect(FakeResizeObserver.all.every((o) => o.disconnected)).toBe(true);
    expect(FakeIntersectionObserver.all.every((o) => o.disconnected)).toBe(true);
    const calls = rect.mock.calls.length;
    canvas.dispatchEvent(new Event("pointermove"));
    canvas.dispatchEvent(new Event("click"));
    expect(rect.mock.calls.length).toBe(calls);   // the canvas listeners are gone
    const queued = frames.length;
    scene.start();
    scene.snap();
    expect(frames.length).toBe(queued);
    expect(renderer.renders).toBe(2);   // only the two frames of the snap() before dispose
  });
});
