// Types for scene3d.js (the 3D welcome scene, moved from src/ui/scene3d.js).

/** The three SFS fastening systems shown in the cutaway. */
export type SystemName = "isofast" | "isotak" | "isoweld";
/** `data-id` of the four pins (quick actions on the aerial roof view). */
export type PinId = "zoom" | "examples" | "batch" | "ask";
/** `data-id` of the part callouts (buttons; `plate` / `sleeve` / `wplate` carry `data-sys`). */
export type PartId = "screw" | "sleeve" | "plate" | "wplate";
/** `data-id` of the layer callouts (class `info`, plain labels, not buttons). */
export type InfoId = "membrane" | "insulation" | "deck";
/** Every `data-id` a pin or callout element may carry (`vapour` has an anchor but no callout in v1). */
export type AnchorId = PinId | PartId | InfoId | "vapour";
/** Ids the scene can glow and report on hover: the pins and the parts. */
export type HighlightId = PinId | PartId;

/** A rectangle in CSS pixels relative to the canvas' top-left corner (as app.js `rel()` builds it). */
export interface AvoidRect {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

/** What the cutaway must stay clear of: the stage-2 caption panel and, optionally, the step bar. */
export interface AvoidRects {
  panel: AvoidRect;
  floor?: AvoidRect | null;
}

export interface CreateOptions {
  /** The canvas to render into; its CSS size drives the render size (watched with a ResizeObserver). */
  canvas: HTMLCanvasElement;
  /** Pin elements (`.pin`): `data-id` (PinId), optional `data-side` ("left" | "right"), first element child = the label box. */
  pins?: readonly HTMLElement[];
  /** Callout elements (`.callout`): `data-id`, optional `data-side`, optional `data-sys` (SystemName), class `info` for layer labels. */
  callouts?: readonly HTMLElement[];
  /** prefers-reduced-motion: no easing, no idle sway or pointer parallax. Default false. */
  reduce?: boolean;
  /** Called with the id under the mouse pointer, or null when it leaves (pins only in the roof stage, parts only in the cutaway). */
  onHover?: (id: HighlightId | null) => void;
  /** Called every frame once progress > 0.7; return the rects to keep clear, or null (v1: null unless stage 2). */
  avoid?: () => AvoidRects | null;
}

export interface Scene3D {
  /** Start the animation loop (it pauses by itself while the canvas is off screen). */
  start(): void;
  /** Set the scroll progress 0..1 (clamped); the camera eases towards it. */
  setProgress(p: number): void;
  /** Glow the 3D object of a pin or part in SFS red; null clears it. */
  highlight(id: HighlightId | null): void;
  /** Show one fastening system in the cutaway and on the roof's seam fasteners; unknown names are ignored. */
  setSystem(k: SystemName): void;
  /** Forget the measured label widths; call after the pin / callout label text changes (language switch). */
  relayout(): void;
  /** Jump to the target progress without easing and draw immediately (debugging, screenshots). */
  snap(): void;
  /** Stop the loop, remove observers and canvas listeners, free geometries, materials, textures and the renderer; safe to call twice. */
  dispose(): void;
}

/**
 * Build the scene on `canvas`. Throws (from three's WebGLRenderer, or "WebGL unavailable") when no WebGL
 * context can be created: catch it and fall back to the text welcome.
 */
export function create(options: CreateOptions): Scene3D;
