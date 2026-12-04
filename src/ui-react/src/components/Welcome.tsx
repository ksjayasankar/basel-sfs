import { useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import type { AvoidRects, HighlightId, Scene3D } from "../scene/scene3d.js";
import { EXAMPLES } from "../examples";
import { useI18n } from "../i18n/I18nProvider";
import { DEFAULT_SYSTEM, EXAMPLE_ID_TITLE, SYSTEMS, type System } from "../i18n/static";
import { prefersReducedMotion, scrollBehavior } from "../lib/browser";
import { Codes } from "./Codes";
import { IconCited, IconHonest, IconLang } from "./icons";

// Welcome screen: the scroll-driven 3D stage (street -> flat roof -> cutaway with the three fastening systems)
// and, below it, the promises and the example questions (v1 app.js "Welcome: 3D roof driven by the chat's scroll").
//
// Ownership: the scene (src/scene/scene3d.js) writes `style.transform`, the classes `on` / `flip`, `tabIndex` and
// `aria-hidden` of the pins and callouts every frame. React renders those elements with constant props only, so
// it never writes them again; the `hot` class is toggled with classList. `.stage-sticky[data-stage]`, its class
// `ready`, `aria-current` of the step buttons, `#steps-fill` and `--sh` on the scroller are written here
// imperatively (React renders only their constant initial values). `no3d` on #welcome is React state.
// If the scene cannot be loaded or created (no WebGL), the welcome falls back to v1's text form (class `no3d`).

/** Pins on the aerial roof view (quick actions). */
export const PINS = ["zoom", "examples", "batch", "ask"] as const;
export type PinId = (typeof PINS)[number];
/** Parts in the cutaway that put a question into the composer. */
export type PartId = "plate" | "sleeve" | "wplate" | "screw";
/** Scroll position of each stage step: street, aerial roof (pins), cutaway with the parts apart. */
export const STAGE_P = [0, 0.465, 1] as const;
/** Stage step for a progress: street below 0.2, roof below 0.7, cutaway above. */
export const stageOf = (p: number): 0 | 1 | 2 => (p < 0.2 ? 0 : p < 0.7 ? 1 : 2);
const clamp = (v: number, a = 0, b = 1) => Math.min(b, Math.max(a, v));

/** Loads the scene code lazily, so the chat works before three.js has arrived. */
const loadScene = () => import("../scene/scene3d.js");

declare global {
  interface Window {
    /** The running scene, for the console and browser checks (`sfsScene.snap()`), as v1. */
    sfsScene?: Scene3D;
  }
}

const PARTS: { id: PartId; sys?: System; label: "partPlate" | "partSleeve" | "partWplate" | "partScrew" }[] = [
  { id: "plate", sys: "isofast", label: "partPlate" },
  { id: "sleeve", sys: "isotak", label: "partSleeve" },
  { id: "wplate", sys: "isoweld", label: "partWplate" },
  { id: "screw", label: "partScrew" },
];
const LAYERS: { id: string; side: "left" | "right"; label: "partMembrane" | "partInsulation" | "partDeck" }[] = [
  { id: "membrane", side: "left", label: "partMembrane" },
  { id: "insulation", side: "left", label: "partInsulation" },
  { id: "deck", side: "right", label: "partDeck" },
];
const PIN_SIDE: Record<PinId, "left" | "right"> = { zoom: "right", examples: "left", batch: "right", ask: "right" };
const PIN_LABEL = { zoom: "pinZoom", examples: "pinExamples", batch: "batchTab", ask: "pinAsk" } as const;

interface Props {
  hidden: boolean;
  /** The chat's scroll container (`#scroll`), which drives the stage. */
  scrollRef: RefObject<HTMLDivElement | null>;
  onExample: (question: string) => void;
  onPrefill: (question: string) => void;
  onAsk: () => void;
  onBatch: () => void;
}

export function Welcome({ hidden, scrollRef, onExample, onPrefill, onAsk, onBatch }: Props) {
  const { t, lang } = useI18n();
  const stage = useRef<HTMLDivElement>(null);
  const sticky = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const fill = useRef<HTMLSpanElement>(null);
  const suggest = useRef<HTMLDivElement>(null);
  const scene = useRef<Scene3D | null>(null);
  const [system, setSystemState] = useState<System>(DEFAULT_SYSTEM);
  const systemRef = useRef<System>(DEFAULT_SYSTEM);
  const [no3d, setNo3d] = useState(false);
  const no3dRef = useRef(false);
  const hiddenRef = useRef(hidden);
  hiddenRef.current = hidden;
  const stageIdx = useRef(-1);

  // ---------- scroll progress -> scene, stage step, fill bar ----------
  const progress = useCallback((): number => {
    const sc = scrollRef.current, st = stage.current;
    if (!sc || !st || hiddenRef.current || no3dRef.current) return 0;
    const range = st.offsetHeight - sc.clientHeight;
    return range > 0 ? clamp((sc.scrollTop - st.offsetTop) / range) : 0;
  }, [scrollRef]);

  const onScroll = useCallback(() => {
    const p = progress();
    scene.current?.setProgress(p);
    const s = stageOf(p);
    if (s !== stageIdx.current && sticky.current) {
      stageIdx.current = s;
      sticky.current.dataset.stage = String(s);
      sticky.current.querySelectorAll<HTMLElement>(".steps [data-go]").forEach((b) => b.setAttribute("aria-current", String(Number(b.dataset.go) === s)));
    }
    if (fill.current) fill.current.style.transform = `scaleX(${p.toFixed(4)})`;
  }, [progress]);

  const setStageHeight = useCallback(() => {
    const sc = scrollRef.current;
    if (sc) sc.style.setProperty("--sh", sc.clientHeight + "px");
    onScroll();
  }, [scrollRef, onScroll]);

  useEffect(() => {
    const sc = scrollRef.current;
    if (!sc) return;
    sc.addEventListener("scroll", onScroll, { passive: true });
    const ro = typeof ResizeObserver === "function" ? new ResizeObserver(setStageHeight) : null;
    ro?.observe(sc);
    setStageHeight();
    return () => {
      sc.removeEventListener("scroll", onScroll);
      ro?.disconnect();
    };
  }, [scrollRef, onScroll, setStageHeight]);

  // shown again (new chat) or hidden (a chat is open): progress follows, as v1 showWelcome()
  useLayoutEffect(() => {
    const id = requestAnimationFrame(setStageHeight);
    onScroll();
    return () => cancelAnimationFrame(id);
  }, [hidden, no3d, onScroll, setStageHeight]);

  // ---------- hover and focus marks, both directions ----------
  const setHot = useCallback((id: string | null) => {
    sticky.current?.querySelectorAll<HTMLElement>(".pin, .callout").forEach((h) => h.classList.toggle("hot", h.dataset.id === id));
    scene.current?.highlight(id as HighlightId | null);
  }, []);
  const hotProps = (id: string) => ({
    onPointerEnter: () => setHot(id),
    onPointerLeave: () => setHot(null),
    onFocus: () => setHot(id),
    onBlur: () => setHot(null),
  });

  // ---------- the scene: created once the pins and callouts are mounted, disposed on unmount ----------
  useEffect(() => {
    let cancelled = false;
    let created: Scene3D | null = null;
    const fallBack = (err: unknown) => {
      console.warn("3D welcome unavailable:", err);
      no3dRef.current = true;
      setNo3d(true);
    };
    loadScene()
      .then((mod) => {
        const cv = canvas.current, st = sticky.current;
        if (cancelled || !cv || !st) return;
        const rel = (el: Element | null, c: DOMRect) => {
          const b = (el ?? st).getBoundingClientRect();
          return { left: b.left - c.left, top: b.top - c.top, right: b.right - c.left, bottom: b.bottom - c.top };
        };
        // in the cutaway the 3D view keeps the fastener clear of the caption and the step bar
        const avoid = (): AvoidRects | null => {
          if (st.dataset.stage !== "2") return null;
          const c = cv.getBoundingClientRect();
          return { panel: rel(st.querySelector(".cap-2"), c), floor: rel(st.querySelector(".steps"), c) };
        };
        try {
          created = mod.create({
            canvas: cv,
            pins: [...st.querySelectorAll<HTMLElement>(".pin")],
            callouts: [...st.querySelectorAll<HTMLElement>(".callout")],
            reduce: prefersReducedMotion(),
            onHover: setHot,
            avoid,
          });
        } catch (err) {
          fallBack(err);
          return;
        }
        scene.current = created;
        created.setSystem(systemRef.current);
        created.start();
        window.sfsScene = created;
        onScroll();
        requestAnimationFrame(() => {
          if (!cancelled) st.classList.add("ready");
        });
      })
      .catch((err: unknown) => {
        if (!cancelled) fallBack(err);
      });
    return () => {
      cancelled = true;
      if (created) {
        created.dispose();
        if (window.sfsScene === created) delete window.sfsScene;
        if (scene.current === created) scene.current = null;
      }
      sticky.current?.classList.remove("ready");
    };
  }, []); // once per mount: the scene keeps its own state; StrictMode's second run creates it again after dispose

  // label texts changed: the scene measures them again
  useEffect(() => {
    scene.current?.relayout();
  }, [lang]);

  const setSystem = (k: System) => {
    systemRef.current = k;
    setSystemState(k);
    scene.current?.setSystem(k);
  };

  const goStage = (i: number) => {
    const sc = scrollRef.current, st = stage.current;
    if (!sc || !st) return;
    const range = st.offsetHeight - sc.clientHeight;
    sc.scrollTo?.({ top: st.offsetTop + (STAGE_P[i] ?? 0) * range, behavior: scrollBehavior() });
  };
  const pinAction = (id: PinId) => {
    if (id === "zoom") goStage(2);
    else if (id === "examples") suggest.current?.scrollIntoView?.({ behavior: scrollBehavior(), block: "start" });
    else if (id === "batch") onBatch();
    else onAsk();
  };
  const partQuestion = (id: PartId) => t("q")[id === "screw" ? (`screw_${system}` as const) : id];

  return (
    <div className={`welcome${no3d ? " no3d" : ""}`} id="welcome" hidden={hidden}>
      <div className="stage" id="stage" ref={stage}>
        <div className="stage-sticky" id="stage-sticky" data-stage="0" ref={sticky}>
          <canvas id="scene" aria-hidden="true" ref={canvas}></canvas>

          <div className="pins">
            {PINS.map((id, i) => (
              <button key={id} className="pin" data-id={id} data-side={PIN_SIDE[id]} tabIndex={-1} aria-hidden="true" onClick={() => pinAction(id)} {...hotProps(id)}>
                <span className="pin-in"><span className="dot"></span><span className="lbl"><span className="n">{i + 1}</span><span>{t(PIN_LABEL[id])}</span></span></span>
              </button>
            ))}
          </div>

          <div className="callouts">
            {PARTS.map((p) => (
              <button key={p.id} className="callout part" data-id={p.id} data-sys={p.sys} data-side="right" tabIndex={-1} aria-hidden="true" onClick={() => onPrefill(partQuestion(p.id))} {...hotProps(p.id)}>
                <span className="c-in"><span className="dot"></span><span className="line"></span><span className="lbl"><b>{t(p.label)}</b><i>{t("askAbout")}</i></span></span>
              </button>
            ))}
            {LAYERS.map((l) => (
              <div key={l.id} className="callout info" data-id={l.id} data-side={l.side} aria-hidden="true">
                <span className="c-in"><span className="dot"></span><span className="line"></span><span className="lbl"><b>{t(l.label)}</b></span></span>
              </div>
            ))}
          </div>

          <div className="stage-ui">
            <div className="cap cap-0">
              <div className="bot-id"><span className="avatar" aria-hidden="true"></span><span>{t("greet")}</span></div>
              <h1>{t("title")}</h1>
              <p className="sub">{t("greetSub")}</p>
              <p>{t("emptyBody")}</p>
              <button className="hint" data-go="1" onClick={() => goStage(1)}><span>{t("scrollHint")}</span><span className="arr" aria-hidden="true">↓</span></button>
            </div>
            <div className="cap cap-1 panel">
              <h2>{t("roofTitle")}</h2><p className="sub">{t("roofSub")}</p><p>{t("roofBody")}</p>
              <div className="legend">
                {PINS.map((id, i) => (
                  <button key={id} data-pin={id} onClick={() => pinAction(id)}><span className="n">{i + 1}</span><span>{t(PIN_LABEL[id])}</span></button>
                ))}
              </div>
            </div>
            <div className="cap cap-2 panel">
              <h2>{t("fastTitle")}</h2><p className="sub">{t("fastSub")}</p>
              <div className="seg" role="group" aria-label={t("fastTitle")}>
                {SYSTEMS.map((k) => (
                  <button key={k} data-system={k} aria-pressed={k === system} onClick={() => setSystem(k)}>{k}</button>
                ))}
              </div>
              <p className="sys-desc" id="sys-desc"><Codes text={t("sys")[system] || ""} /></p>
              <p className="muted">{t("fastBody")}</p>
            </div>
            <nav className="steps">
              {(["stageBuilding", "stageRoof", "stageFastener"] as const).map((k, i) => (
                <button key={k} data-go={i} aria-current={i === 0 ? "true" : "false"} onClick={() => goStage(i)}>
                  <span className="k">{i + 1}</span><span>{t(k)}</span>
                </button>
              ))}
              <span className="steps-bar" aria-hidden="true"><span id="steps-fill" ref={fill}></span></span>
            </nav>
          </div>
        </div>
      </div>

      <div className="suggest" id="suggest" ref={suggest}>
        <div className="promises">
          <div className="promise">
            <span className="ico" aria-hidden="true"><IconCited /></span>
            <div><b>{t("pCitedT")}</b><p><Codes text={t("pCitedB")} /></p></div>
          </div>
          <div className="promise">
            <span className="ico" aria-hidden="true"><IconHonest /></span>
            <div><b>{t("pHonestT")}</b><p>{t("pHonestB")}</p></div>
          </div>
          <div className="promise">
            <span className="ico" aria-hidden="true"><IconLang /></span>
            <div><b>{t("pLangT")}</b><p>{t("pLangB")}</p></div>
          </div>
        </div>
        <div className="suggest-head">
          <span className="avatar" aria-hidden="true"></span>
          <span>{t("examples")}</span>
        </div>
        <div className="chips" id="chips">
          {(
            [
              ["answer", t("groupAnswer")],
              ["edge", t("groupEdge")],
            ] as const
          ).map(([group, label]) => [
            <div key={`g-${group}`} className="group-label">{label}</div>,
            ...EXAMPLES.filter((e) => e.group === group).map((e, i) => (
              <button key={`${group}-${i}`} className="ex" data-q={e.q} onClick={() => onExample(e.q)}>
                <span className="tags">
                  <span className="lang">{e.lang.toUpperCase()}</span>
                  {e.id ? <span className="fsid" title={EXAMPLE_ID_TITLE}>{e.id}</span> : null}
                </span>
                <span className="q"><Codes text={e.q} /></span>
                <span className="arr" aria-hidden="true">→</span>
              </button>
            )),
          ])}
        </div>
      </div>
    </div>
  );
}
