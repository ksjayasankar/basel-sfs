// Procedural 3D building for the chatbot's welcome screen (three.js r149, ES module).
// Moved from src/ui/scene3d.js (an IIFE on the global THREE); only the module wrapper and dispose() are new.
//
// A clad office block modelled on the SFS buildings: glass front in a grey cladding frame,
// ribbon windows, and a flat roof built up in real layers (steel deck, vapour barrier,
// insulation, membrane) with seam fasteners. One fastener sits in a cutaway: scrolling lifts
// that piece of roof away, zooms in, and separates screw, sleeve and metal plate.
//
// Scroll progress drives the camera:
//   0 street view -> ~0.45 aerial roof view (pins = quick actions) -> ~0.85 cutaway -> 1 parts separated
import * as THREE from "three";
const RED = 0xe2001a;   // SFS red (same as --red in styles.css)
const W = 48, D = 26, H = 18;                    // building footprint, height of the structure (m)
const PT = 0.35, PAR = 0.9;                      // parapet thickness, parapet height above the roof
const DH = 0.22, VAP = 0.02, INS = 0.55, MEM = 0.04; // deck rib height, vapour barrier, insulation, membrane
const ROOF = H + DH + VAP + INS + MEM;            // top of the membrane
const RW = W - 2 * PT, RD = D - 2 * PT;          // roof area inside the parapet
const SEAM = 1.5;                                // membrane seam spacing (seams run along x)
// The cutaway sits on one seam fastener
const CX = 14.6, CZ = -RD / 2 + 12 * SEAM + 0.09;
const HOLE = { x0: CX - 1.5, x1: CX + 1.5, z0: CZ, z1: CZ + 2.0 };
const VHOLE = { x0: HOLE.x0 + 0.35, x1: HOLE.x1 - 0.35, z0: HOLE.z0, z1: HOLE.z1 - 0.35 };
const FZ = CZ + 0.05;                            // fastener axis, just in front of the cut face

const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
const lerp = (a, b, t) => a + (b - a) * t;
const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
const smooth = (a, b, v) => { const t = clamp((v - a) / (b - a)); return t * t * (3 - 2 * t); };
const V = (x, y, z) => new THREE.Vector3(x, y, z);

function canvasTexture(w, h, draw, { repeat, linear } = {}) {
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  draw(c.getContext("2d"), w, h);
  const t = new THREE.CanvasTexture(c);
  if (!linear) t.encoding = THREE.sRGBEncoding;
  t.anisotropy = 8;
  if (repeat) { t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(repeat[0], repeat[1]); }
  return t;
}
function drawCladding(g, x, y, w, h, pitch) {
  g.fillStyle = "#4f545a"; g.fillRect(x, y, w, h);
  for (let i = x; i < x + w; i += pitch) {
    g.fillStyle = "rgba(255,255,255,0.075)"; g.fillRect(i, y, pitch * 0.32, h);
    g.fillStyle = "rgba(0,0,0,0.14)"; g.fillRect(i + pitch * 0.58, y, pitch * 0.18, h);
  }
}
function drawLogo(g, x, y, size) {
  g.save();
  g.fillStyle = "#e2001a";
  g.font = `italic 900 ${size}px "Helvetica Neue", Helvetica, Arial, sans-serif`;
  g.fillText("SFS", x, y);
  const m = g.measureText("SFS").width;
  g.fillRect(x - size * 0.04, y + size * 0.1, m + size * 0.02, size * 0.13);
  g.restore();
}
function drawRibbons(g, w, h, rows, from = 0.06, to = 0.94) {
  for (const ry of rows) {
    for (let x = w * from; x < w * to; x += w * 0.052) {
      g.fillStyle = "#1a2129"; g.fillRect(x, h * ry, w * 0.034, h * 0.05);
      g.fillStyle = "rgba(190,210,225,.28)"; g.fillRect(x, h * ry, w * 0.034, h * 0.012);
    }
  }
}

class Helix extends THREE.Curve {
  constructor(r, len, turns) { super(); this.r = r; this.len = len; this.turns = turns; }
  getPoint(t, target = new THREE.Vector3()) {
    const a = t * this.turns * Math.PI * 2;
    return target.set(Math.cos(a) * this.r, -t * this.len, Math.sin(a) * this.r);
  }
}

// avoid(): optional, returns { panel, floor } rects (relative to the canvas) that the cutaway must stay clear of
export function create({ canvas, pins = [], callouts = [], reduce = false, onHover, avoid }) {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: "high-performance", logarithmicDepthBuffer: true });
  if (!renderer.getContext()) throw new Error("WebGL unavailable");
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.75));
  renderer.outputEncoding = THREE.sRGBEncoding;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.05;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;

  const scene = new THREE.Scene();
  scene.background = canvasTexture(4, 512, (g, w, h) => {
    const gr = g.createLinearGradient(0, 0, 0, h);
    gr.addColorStop(0, "#6f9ac0"); gr.addColorStop(0.55, "#a9c3d6"); gr.addColorStop(1, "#e3e9ed");
    g.fillStyle = gr; g.fillRect(0, 0, w, h);
  });
  scene.fog = new THREE.Fog(0xd7e1e8, 220, 900);
  const camera = new THREE.PerspectiveCamera(35, 1, 0.05, 2000);

  // ---------- Lights (the sun's shadow box shrinks onto the cutaway when zoomed in) ----------
  scene.add(new THREE.HemisphereLight(0xdfeaf5, 0x4a5a34, 0.55));
  const sun = new THREE.DirectionalLight(0xfff1dc, 1.15);
  const sunDir = V(-60, 85, 55).normalize();
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  sun.shadow.bias = -0.0003;
  sun.shadow.normalBias = 0.02;
  sun.shadow.camera.near = 1; sun.shadow.camera.far = 320;
  scene.add(sun, sun.target);

  // ---------- Ground, road, hills, trees ----------
  const grassTex = canvasTexture(256, 256, (g, w, h) => {
    g.fillStyle = "#6f9441"; g.fillRect(0, 0, w, h);
    for (let i = 0; i < 2600; i++) {
      g.fillStyle = Math.random() < 0.5 ? "rgba(40,70,20,.18)" : "rgba(170,200,90,.16)";
      g.fillRect(Math.random() * w, Math.random() * h, 2, 2);
    }
  }, { repeat: [160, 160] });
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(1600, 1600), new THREE.MeshStandardMaterial({ map: grassTex, roughness: 1 }));
  ground.rotation.x = -Math.PI / 2;
  ground.receiveShadow = true;
  scene.add(ground);
  const flat = (w, d, color, x, z, y = 0.02) => {
    const m = new THREE.Mesh(new THREE.PlaneGeometry(w, d), new THREE.MeshStandardMaterial({ color, roughness: 0.95 }));
    m.rotation.x = -Math.PI / 2; m.position.set(x, y, z); m.receiveShadow = true; scene.add(m); return m;
  };
  flat(700, 8, 0x8b8f93, 0, D / 2 + 15);
  flat(700, 2.6, 0xb9bcbe, 0, D / 2 + 9.5, 0.03);
  flat(W + 8, D + 8, 0xa9adb0, 0, 0, 0.015);
  for (let x = -340; x < 340; x += 9) flat(4, 0.18, 0xeeeeee, x, D / 2 + 15, 0.035);

  const hillMat = new THREE.MeshStandardMaterial({ color: 0x2f4630, roughness: 1, flatShading: true });
  [[-280, -460, 300, 95, 140], [80, -520, 360, 120, 150], [380, -440, 260, 85, 120], [-60, -330, 210, 48, 90], [220, -340, 160, 38, 80]]
    .forEach(([x, z, sx, sy, sz]) => {
      const m = new THREE.Mesh(new THREE.SphereGeometry(1, 20, 12), hillMat);
      m.scale.set(sx, sy, sz); m.position.set(x, -10, z); scene.add(m);
    });
  const trunkMat = new THREE.MeshStandardMaterial({ color: 0x5a4632, roughness: 1 });
  const leafMats = [0x2c4520, 0x354f24, 0x3e5a2a].map((c) => new THREE.MeshStandardMaterial({ color: c, roughness: 1, flatShading: true }));
  [[-40, 18], [-46, 4], [-42, -14], [36, 22], [40, 4], [42, -12], [18, 30], [-20, 30], [-6, -26], [22, -24]].forEach(([x, z], i) => {
    const s = 0.55 + ((i * 37) % 10) / 40;
    const tr = new THREE.Mesh(new THREE.CylinderGeometry(0.25, 0.35, 3 * s, 6), trunkMat);
    tr.position.set(x, 1.5 * s, z); tr.castShadow = true; scene.add(tr);
    const c = new THREE.Mesh(new THREE.IcosahedronGeometry(1, 1), leafMats[i % 3]);
    c.scale.set(3 * s, 3.8 * s, 3 * s); c.position.set(x, 5.2 * s, z); c.castShadow = true; scene.add(c);
  });

  // ---------- Building ----------
  const frontTex = canvasTexture(2048, 768, (g, w, h) => {
    drawCladding(g, 0, 0, w, h, 11);
    const fx = w * 0.05, fy = h * 0.17, fw = w * 0.9, fh = h * 0.79;
    const gr = g.createLinearGradient(0, fy, 0, fy + fh);
    gr.addColorStop(0, "#405a70"); gr.addColorStop(0.5, "#1b2834"); gr.addColorStop(1, "#0d141b");
    g.fillStyle = gr; g.fillRect(fx, fy, fw, fh);
    g.save(); g.globalAlpha = 0.16; g.fillStyle = "#d4e6f4";
    for (let k = 0; k < 6; k++) {
      const sx = fx + fw * (k * 0.19);
      g.beginPath(); g.moveTo(sx, fy); g.lineTo(sx + fw * 0.08, fy); g.lineTo(sx - fw * 0.02, fy + fh); g.lineTo(sx - fw * 0.1, fy + fh); g.fill();
    }
    g.restore();
    g.fillStyle = "#2a333b";
    for (let c = 0; c <= 34; c++) g.fillRect(fx + (fw * c) / 34 - 2, fy, 4, fh);
    for (let f = 0; f <= 5; f++) g.fillRect(fx, fy + (fh * f) / 5 - 6, fw, 12);
  });
  const sideTex = canvasTexture(1024, 710, (g, w, h) => { drawCladding(g, 0, 0, w, h, 11); drawRibbons(g, w, h, [0.2, 0.36, 0.52, 0.68, 0.84]); });
  const backTex = canvasTexture(2048, 768, (g, w, h) => { drawCladding(g, 0, 0, w, h, 11); drawRibbons(g, w, h, [0.3, 0.55, 0.8], 0.1, 0.9); });
  const facadeMat = (map, rough = 0.7, metal = 0.15) => new THREE.MeshStandardMaterial({ map, roughness: rough, metalness: metal });
  const frontMat = facadeMat(frontTex, 0.35, 0.25);
  const building = new THREE.Mesh(new THREE.BoxGeometry(W, H, D), [
    facadeMat(sideTex), facadeMat(sideTex), new THREE.MeshStandardMaterial({ color: 0x5f646a }),
    new THREE.MeshStandardMaterial({ color: 0x333333 }), frontMat, facadeMat(backTex),
  ]);
  building.position.y = H / 2;
  building.castShadow = building.receiveShadow = true;
  scene.add(building);
  // the SFS sign sits on its own unlit layer (no fog, no tone mapping), so it stays true red at any distance
  const signTex = canvasTexture(2048, 768, (g, w, h) => drawLogo(g, w * 0.855, h * 0.125, h * 0.085));
  const sign = new THREE.Mesh(new THREE.PlaneGeometry(W, H), new THREE.MeshBasicMaterial({
    map: signTex, transparent: true, depthWrite: false, toneMapped: false, fog: false,
    polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2,
  }));
  sign.position.set(0, H / 2, D / 2 + 0.06);
  scene.add(sign);

  const addBox = (w, h, d, x, y, z, mat, parent = scene) => {
    const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat);
    m.position.set(x, y, z); m.castShadow = m.receiveShadow = true; parent.add(m); return m;
  };
  const parMat = new THREE.MeshStandardMaterial({ color: 0x5d6268, roughness: 0.6, metalness: 0.2 });
  const parH = ROOF - H + PAR;
  addBox(W, parH, PT, 0, H + parH / 2, D / 2 - PT / 2, parMat);
  addBox(W, parH, PT, 0, H + parH / 2, -D / 2 + PT / 2, parMat);
  addBox(PT, parH, D, W / 2 - PT / 2, H + parH / 2, 0, parMat);
  addBox(PT, parH, D, -W / 2 + PT / 2, H + parH / 2, 0, parMat);

  // ---------- Roof build-up: deck, vapour barrier, insulation, membrane (with a cutaway) ----------
  const deckMat = new THREE.MeshStandardMaterial({ color: 0xaab1b7, roughness: 0.35, metalness: 0.6, side: THREE.DoubleSide });
  const vapMat = new THREE.MeshStandardMaterial({ color: 0x8cc6e3, roughness: 0.7 });
  const insMat = new THREE.MeshStandardMaterial({ color: 0xdfca84, roughness: 0.95 });
  const memMat = new THREE.MeshStandardMaterial({ color: 0x8e959c, roughness: 0.8 });

  // slab of one layer covering the roof, with the cutaway left open
  function slab(y0, t, hole, mat) {
    const parts = [
      [-RW / 2, RW / 2, -RD / 2, hole.z0], [-RW / 2, RW / 2, hole.z1, RD / 2],
      [-RW / 2, hole.x0, hole.z0, hole.z1], [hole.x1, RW / 2, hole.z0, hole.z1],
    ];
    for (const [x0, x1, z0, z1] of parts) {
      if (x1 - x0 <= 0 || z1 - z0 <= 0) continue;
      addBox(x1 - x0, t, z1 - z0, (x0 + x1) / 2, y0 + t / 2, (z0 + z1) / 2, mat);
    }
  }
  slab(H + DH, VAP, VHOLE, vapMat);
  slab(H + DH + VAP, INS, HOLE, insMat);
  slab(ROOF - MEM, MEM, HOLE, memMat);

  // trapezoidal steel deck around the cutaway (elsewhere it is hidden under the insulation)
  const P = 0.6, TH = 0.018, KN = 4;
  const top = [];
  for (let k = -KN; k <= KN; k++) {
    const c = k * P;
    top.push([c - 0.13, DH], [c + 0.13, DH]);
    if (k < KN) top.push([c + 0.2, 0], [c + 0.4, 0]);
  }
  const deckShape = new THREE.Shape(top.map(([x, y]) => new THREE.Vector2(x, y)).concat(top.slice().reverse().map(([x, y]) => new THREE.Vector2(x, y - TH))));
  const deckLen = HOLE.z1 - HOLE.z0 + 1.8;
  const deck = new THREE.Mesh(new THREE.ExtrudeGeometry(deckShape, { depth: deckLen, bevelEnabled: false }), deckMat);
  deck.position.set(CX, H + 0.005, HOLE.z0 - 1.2);
  deck.castShadow = deck.receiveShadow = true;
  scene.add(deck);

  // membrane surface with seams; the cutaway is punched out with an alpha map
  const roofTex = canvasTexture(2048, 1080, (g, w, h) => {
    g.fillStyle = "#c2c6ca"; g.fillRect(0, 0, w, h);
    const img = g.getImageData(0, 0, w, h);
    for (let i = 0; i < img.data.length; i += 4) { const n = (Math.random() - 0.5) * 12; img.data[i] += n; img.data[i + 1] += n; img.data[i + 2] += n; }
    g.putImageData(img, 0, 0);
    for (let z = SEAM; z < RD; z += SEAM) {
      const y = (h * z) / RD;
      g.fillStyle = "rgba(0,0,0,.12)"; g.fillRect(0, y, w, 3);
      g.fillStyle = "rgba(255,255,255,.4)"; g.fillRect(0, y - 3, w, 2);
    }
  });
  const holeAlpha = canvasTexture(1024, 540, (g, w, h) => {
    g.fillStyle = "#fff"; g.fillRect(0, 0, w, h);
    g.fillStyle = "#000";
    const x0 = ((HOLE.x0 + RW / 2) / RW) * w, x1 = ((HOLE.x1 + RW / 2) / RW) * w;
    const y0 = ((HOLE.z0 + RD / 2) / RD) * h, y1 = ((HOLE.z1 + RD / 2) / RD) * h;
    g.fillRect(x0, y0, x1 - x0, y1 - y0);
  }, { linear: true });
  const roofMat = new THREE.MeshStandardMaterial({ map: roofTex, alphaMap: holeAlpha, alphaTest: 0.5, roughness: 0.85 });
  const roofSurface = new THREE.Mesh(new THREE.PlaneGeometry(RW, RD), roofMat);
  roofSurface.rotation.x = -Math.PI / 2; roofSurface.position.y = ROOF + 0.002; roofSurface.receiveShadow = true;
  scene.add(roofSurface);

  // ---------- Solar array, rooftop plant ----------
  const panelTex = canvasTexture(128, 216, (g, w, h) => {
    g.fillStyle = "#1b2943"; g.fillRect(0, 0, w, h);
    g.strokeStyle = "rgba(140,170,210,.35)"; g.lineWidth = 1;
    for (let x = 0; x <= 6; x++) { g.beginPath(); g.moveTo((x * w) / 6, 0); g.lineTo((x * w) / 6, h); g.stroke(); }
    for (let y = 0; y <= 10; y++) { g.beginPath(); g.moveTo(0, (y * h) / 10); g.lineTo(w, (y * h) / 10); g.stroke(); }
    g.strokeStyle = "#c9ced3"; g.lineWidth = 5; g.strokeRect(2, 2, w - 4, h - 4);
  });
  const panelMat = new THREE.MeshStandardMaterial({ map: panelTex, roughness: 0.3, metalness: 0.35 });
  const panelSpots = [];
  for (let z = -RD / 2 + 1.6; z < RD / 2 - 2.4; z += 2.4)
    for (let x = -RW / 2 + 1.2; x < 1.5; x += 1.06) panelSpots.push([x, z]);
  const panels = new THREE.InstancedMesh(new THREE.BoxGeometry(1, 0.045, 1.68), panelMat, panelSpots.length);
  const dummy = new THREE.Object3D();
  panelSpots.forEach(([x, z], i) => {
    dummy.position.set(x, ROOF + 0.55, z); dummy.rotation.set(-0.22, 0, 0);
    dummy.updateMatrix(); panels.setMatrixAt(i, dummy.matrix);
  });
  panels.castShadow = panels.receiveShadow = true;
  scene.add(panels);

  const plantMat = new THREE.MeshStandardMaterial({ color: 0xe3e6e9, roughness: 0.55 });
  const fanMat = new THREE.MeshStandardMaterial({ color: 0x2b3036, roughness: 0.5, metalness: 0.4 });
  const plant = [];
  [[10.5, -8], [15.2, -8]].forEach(([x, z]) => {
    plant.push(addBox(4.2, 2, 3.2, x, ROOF + 1, z, plantMat));
    [-1, 1].forEach((s) => {
      const f = new THREE.Mesh(new THREE.CylinderGeometry(0.72, 0.72, 0.14, 24), fanMat);
      f.position.set(x + s * 1.05, ROOF + 2.06, z); scene.add(f); plant.push(f);
    });
  });
  plant.push(addBox(3.2, 3, 3.6, 21, ROOF + 1.5, -9.6, plantMat));

  // ---------- Seam fasteners: metal plate + screw head, every 0.5 m along each seam ----------
  const steel = new THREE.MeshStandardMaterial({ color: 0xc4c9ce, roughness: 0.3, metalness: 0.6 });
  const rowMat = steel.clone();
  const plateGeo = new THREE.CylinderGeometry(0.12, 0.12, 0.012, 24);
  const headGeo = new THREE.CylinderGeometry(0.03, 0.03, 0.016, 6);
  const spots = [], lidSpots = [];
  for (let k = 1; -RD / 2 + k * SEAM < RD / 2; k++) {
    const z = -RD / 2 + k * SEAM + 0.09;
    for (let x = 3.6; x < RW / 2 - 0.5; x += 0.5) {
      if (x > 7.8 && x < 23 && z > -11.5 && z < -5.8) continue;            // under the plant
      const inHole = x > HOLE.x0 - 0.05 && x < HOLE.x1 + 0.05 && z > HOLE.z0 - 0.05 && z < HOLE.z1 + 0.15;
      if (inHole) { if (Math.abs(x - CX) > 0.01 || Math.abs(z - CZ) > 0.01) lidSpots.push([x, z]); continue; }
      spots.push([x, z]);
    }
  }
  const plates = new THREE.InstancedMesh(plateGeo, rowMat, spots.length);
  const heads = new THREE.InstancedMesh(headGeo, rowMat, spots.length);
  spots.forEach(([x, z], i) => {
    dummy.rotation.set(0, 0, 0);
    dummy.position.set(x, ROOF + 0.008, z); dummy.updateMatrix(); plates.setMatrixAt(i, dummy.matrix);
    dummy.position.set(x, ROOF + 0.02, z); dummy.updateMatrix(); heads.setMatrixAt(i, dummy.matrix);
  });
  plates.receiveShadow = true;
  plates.frustumCulled = heads.frustumCulled = false;
  scene.add(plates, heads);

  // ---------- Lid: the piece of roof over the cutaway, lifted away when zooming in ----------
  const lid = new THREE.Group();
  scene.add(lid);
  const lidMats = [insMat.clone(), memMat.clone(), rowMat.clone()];
  const lidTop = roofTex.clone(); lidTop.needsUpdate = true;
  lidTop.repeat.set((HOLE.x1 - HOLE.x0) / RW, (HOLE.z1 - HOLE.z0) / RD);
  lidTop.offset.set((HOLE.x0 + RW / 2) / RW, 1 - (HOLE.z1 + RD / 2) / RD);
  lidMats.push(new THREE.MeshStandardMaterial({ map: lidTop, roughness: 0.85 }));
  lidMats.forEach((m) => { m.transparent = true; });
  const hw = HOLE.x1 - HOLE.x0, hd = HOLE.z1 - HOLE.z0, hcx = (HOLE.x0 + HOLE.x1) / 2, hcz = (HOLE.z0 + HOLE.z1) / 2;
  addBox(hw, INS, hd, hcx, H + DH + VAP + INS / 2, hcz, lidMats[0], lid);
  addBox(hw, MEM, hd, hcx, ROOF - MEM / 2, hcz, lidMats[1], lid);
  const lidSurface = new THREE.Mesh(new THREE.PlaneGeometry(hw, hd), lidMats[3]);
  lidSurface.rotation.x = -Math.PI / 2; lidSurface.position.set(hcx, ROOF + 0.002, hcz);
  lid.add(lidSurface);
  lidSpots.forEach(([x, z]) => {
    const p = new THREE.Mesh(plateGeo, lidMats[2]); p.position.set(x, ROOF + 0.008, z); lid.add(p);
    const h = new THREE.Mesh(headGeo, lidMats[2]); h.position.set(x, ROOF + 0.02, z); lid.add(h);
  });
  const lidMeshes = lid.children.slice();

  // ---------- The fastener in the cutaway – the three SFS systems ----------
  //   isofast: screw + metal stress plate · isotak: screw + plastic sleeve · isoweld: plate induction-welded to the membrane
  const plateMat = steel.clone();
  const screwMat = steel.clone(); screwMat.color.setHex(0xb6bcc2);
  const sleeveMat = new THREE.MeshStandardMaterial({ color: 0x4f5963, roughness: 0.6 });
  const wplateMat = new THREE.MeshStandardMaterial({ color: 0xa3abb3, roughness: 0.4, metalness: 0.5 });
  // SFS red as a linear colour, drawn without tone mapping, so flat marks come out exactly #e2001a
  const redLin = new THREE.Color(RED).convertSRGBToLinear();
  const weldMat = new THREE.MeshBasicMaterial({ color: redLin, toneMapped: false });
  const darkMat = new THREE.MeshStandardMaterial({ color: 0x1d2024, roughness: 0.6 });
  const fast = new THREE.Group();
  fast.position.set(CX, ROOF, FZ);
  scene.add(fast);
  const mk = (geo, mat, y, parent, rotX) => { const m = new THREE.Mesh(geo, mat); m.position.y = y; if (rotX) m.rotation.x = rotX; m.castShadow = m.receiveShadow = true; parent.add(m); return m; };

  // screw with its head at y = 0 and the drill point at y = -len
  function makeScrew(len) {
    const g = new THREE.Group();
    mk(new THREE.CylinderGeometry(0.032, 0.032, 0.005, 24), screwMat, -0.0025, g);  // washer face
    mk(new THREE.CylinderGeometry(0.027, 0.027, 0.018, 6), screwMat, 0.009, g);     // hex head
    mk(new THREE.CylinderGeometry(0.011, 0.011, 0.004, 6), darkMat, 0.019, g);      // drive
    const shank = len - 0.04;
    mk(new THREE.CylinderGeometry(0.011, 0.011, shank, 16), screwMat, -shank / 2, g);
    const tl = len - 0.1;
    const thread = new THREE.Mesh(new THREE.TubeGeometry(new Helix(0.0135, tl, Math.round(tl * 53)), Math.round(tl * 1700), 0.0035, 6, false), screwMat);
    thread.position.y = -0.05; thread.castShadow = true; g.add(thread);
    mk(new THREE.ConeGeometry(0.011, 0.04, 16), screwMat, -(len - 0.02), g, Math.PI);  // drill point
    return g;
  }
  // y: screw head height relative to the membrane top; lift: how far the screw moves out in the exploded view
  const SYS = {
    isofast: { y: 0.012, len: 0.7, lift: 0.82 },        // through the stress plate down to the deck
    isotak: { y: -0.29, len: 0.4, lift: 0.9 },          // head sits at the bottom of the sleeve
    isoweld: { y: -MEM + 0.012, len: 0.66, lift: 0.8 }, // through the plate under the membrane
  };
  const sysG = {}, screws = {};
  for (const k of Object.keys(SYS)) {
    sysG[k] = new THREE.Group(); fast.add(sysG[k]);
    screws[k] = makeScrew(SYS[k].len); screws[k].position.y = SYS[k].y; sysG[k].add(screws[k]);
  }
  const plateG = new THREE.Group(); sysG.isofast.add(plateG);           // metal stress plate
  mk(new THREE.CylinderGeometry(0.12, 0.12, 0.012, 48), plateMat, 0.006, plateG);
  mk(new THREE.TorusGeometry(0.085, 0.006, 8, 48), plateMat, 0.012, plateG, Math.PI / 2);
  mk(new THREE.CylinderGeometry(0.024, 0.024, 0.004, 24), darkMat, 0.013, plateG);
  const sleeveG = new THREE.Group(); sysG.isotak.add(sleeveG);          // plastic sleeve with its head
  mk(new THREE.CylinderGeometry(0.06, 0.06, 0.016, 32), sleeveMat, -0.008, sleeveG);
  mk(new THREE.CylinderGeometry(0.033, 0.029, 0.3, 32), sleeveMat, -0.15, sleeveG);
  const wplateG = new THREE.Group(); sysG.isoweld.add(wplateG);         // isoweld plate under the membrane
  mk(new THREE.CylinderGeometry(0.1, 0.1, 0.01, 48), wplateMat, 0.005, wplateG);
  const weld = new THREE.Mesh(new THREE.TorusGeometry(0.068, 0.007, 8, 48), weldMat);   // induction-welded ring
  weld.rotation.x = Math.PI / 2; weld.position.y = 0.011; wplateG.add(weld);

  const axis = new THREE.Line(new THREE.BufferGeometry().setFromPoints([V(0, -0.8, 0), V(0, 0.9, 0)]),
    new THREE.LineDashedMaterial({ color: redLin, toneMapped: false, dashSize: 0.03, gapSize: 0.025, transparent: true, opacity: 0 }));
  axis.computeLineDistances();
  fast.add(axis);

  // the seam fasteners on the roof follow the chosen system
  const sleeveHeadGeo = new THREE.CylinderGeometry(0.06, 0.06, 0.016, 24);
  const lidPlates = lidMeshes.filter((m) => m.geometry === plateGeo), lidHeads = lidMeshes.filter((m) => m.geometry === headGeo);
  let system = "isotak";
  function setSystem(k) {
    if (!SYS[k]) return;
    system = k;
    for (const j of Object.keys(sysG)) sysG[j].visible = j === k;
    const geo = k === "isotak" ? sleeveHeadGeo : plateGeo;
    plates.geometry = geo; lidPlates.forEach((m) => (m.geometry = geo));
    plates.visible = k !== "isoweld"; heads.visible = k === "isofast";   // isoweld plates sit under the membrane
    lidPlates.forEach((m) => (m.visible = k !== "isoweld")); lidHeads.forEach((m) => (m.visible = k === "isofast"));
    for (const m of [rowMat, lidMats[2]]) { m.color.setHex(k === "isotak" ? 0x4f5963 : 0xc4c9ce); m.metalness = k === "isotak" ? 0.05 : 0.6; }
  }
  setSystem(system);

  function setScene(p) {
    const lift = smooth(0.6, 0.76, p), fade = smooth(0.66, 0.8, p);
    lid.position.set(lift * 3.5, lift * 2.6, -lift * 0.6);
    lid.rotation.z = -lift * 0.35;
    lidMats.forEach((m) => { m.opacity = 1 - fade; });
    lid.visible = fade < 0.999;
    const e = smooth(0.86, 0.99, p);          // separate the parts along the axis
    sleeveG.position.y = 0.12 * e;
    plateG.position.y = 0.1 * e;
    wplateG.position.y = -MEM + 0.1 * e;
    for (const k of Object.keys(SYS)) {
      screws[k].position.y = SYS[k].y + SYS[k].lift * e;
      screws[k].rotation.y = e * Math.PI * 3;  // unscrews on the way out
    }
    axis.material.opacity = e;
  }

  // ---------- Anchors for the HTML pins / callouts ----------
  const anchors = {
    zoom: () => V(CX, ROOF + 0.15, CZ + 1),
    examples: () => V(-13, ROOF + 1.2, 3),
    batch: () => V(12.8, ROOF + 2.3, -8),
    ask: () => V(-W / 2 + W * 0.885, H * 0.86, D / 2 + 0.05),
    screw: () => screws[system].localToWorld(V(0.011, -SYS[system].len * 0.5, 0)),
    sleeve: () => sleeveG.localToWorld(V(0.031, -0.2, 0)),
    plate: () => plateG.localToWorld(V(0.12, 0.006, 0)),
    wplate: () => wplateG.localToWorld(V(0.1, 0.005, 0)),
    membrane: () => V(CX - 0.5, ROOF - MEM / 2, CZ),
    insulation: () => V(CX - 0.5, ROOF - MEM - INS / 2, CZ),
    vapour: () => V(CX - 0.5, H + DH + VAP / 2, CZ),
    deck: () => V(CX + 0.7, H + DH + 0.005, CZ + 0.08),
  };
  const PIN_IDS = ["zoom", "examples", "batch", "ask"];
  const highlightMats = { zoom: lidMats, examples: [panelMat], batch: [plantMat], ask: [frontMat], screw: [screwMat], sleeve: [sleeveMat], plate: [plateMat], wplate: [wplateMat] };
  const meshesOf = (g) => { const a = []; g.traverse((o) => o.isMesh && a.push(o)); return a; };
  const pickables = [
    ...lidMeshes.map((m) => [m, "zoom"]), [panels, "examples"], ...plant.map((o) => [o, "batch"]), [building, "ask"],
    ...Object.values(screws).flatMap(meshesOf).map((m) => [m, "screw"]),
    ...meshesOf(sleeveG).map((m) => [m, "sleeve"]), ...meshesOf(plateG).map((m) => [m, "plate"]), ...meshesOf(wplateG).map((m) => [m, "wplate"]),
  ];
  const pickMap = new Map(pickables);
  const pickList = pickables.map(([o]) => o);
  const shown = (o) => { for (; o; o = o.parent) if (!o.visible) return false; return true; };
  let highlighted = null;
  const glow = {}; Object.keys(highlightMats).forEach((k) => (glow[k] = 0));

  // ---------- Camera path ----------
  const keys = [
    { pos: V(-30, 4.5, 66), tgt: V(6, 13.5, 0) },
    { pos: V(52, 49, 68), tgt: V(3, 14, 3) },
    { pos: V(CX + 0.88, ROOF + 0.84, CZ + 2.55), tgt: V(CX - 0.24, ROOF - 0.02, CZ) },
  ];
  const posCurve = new THREE.CatmullRomCurve3(keys.map((k) => k.pos), false, "centripetal");
  const tgtCurve = new THREE.CatmullRomCurve3(keys.map((k) => k.tgt), false, "centripetal");
  function pathT(p) {                     // dwell on the aerial view, arrive at the cutaway before the parts separate
    if (p < 0.38) return ease(p / 0.38) * 0.5;
    if (p < 0.55) return 0.5;
    if (p < 0.84) return 0.5 + ease((p - 0.55) / 0.29) * 0.5;
    return 1;
  }
  const cutFocus = V(CX, ROOF - 0.1, CZ + 0.3);

  let target = 0, current = 0;
  const pointer = { x: 0, y: 0 }, pointerS = { x: 0, y: 0 };
  let width = 1, height = 1, running = false, visible = true, raf = 0;
  const clock = new THREE.Clock();
  const tmp = V(0, 0, 0), camPos = V(0, 0, 0), camTgt = V(0, 0, 0);

  function resize() {
    const r = canvas.getBoundingClientRect();
    width = Math.max(1, r.width); height = Math.max(1, r.height);
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.fov = camera.aspect < 0.8 ? 50 : camera.aspect < 1.2 ? 42 : 35;
    camera.updateProjectionMatrix();
    for (const el of [...pins, ...callouts]) el._w = 0;   // label sizes change with the breakpoints
  }
  const resizeObs = new ResizeObserver(resize);
  resizeObs.observe(canvas);
  resize();

  // ---------- Keep the fastener clear of the HTML caption and step bar ----------
  // In the cutaway the picture is panned (camera view offset, no change of perspective) so the fastener and
  // its question labels land in the free space right of or below the caption – at any window size.
  const ofs = { x: 0, y: 0 };
  let snapNow = false;
  const PART_OF = { isofast: "plate", isotak: "sleeve", isoweld: "wplate" };
  const labelW = (id) => { const el = callouts.find((c) => c.dataset.id === id); return (el && el._w) || 150; };
  // screen rects of what should stay visible: question labels (must), screw head/tip and layer names (nice to have)
  function layoutRects() {
    const pt = (v) => { v.project(camera); return { x: ((v.x + 1) / 2) * width, y: ((1 - v.y) / 2) * height }; };
    const lab = (v, w, left) => { const p = pt(v); return left ? { l: p.x - w - 4, r: p.x + 8, t: p.y - 16, b: p.y + 16 } : { l: p.x - 8, r: p.x + w + 4, t: p.y - 16, b: p.y + 16 }; };
    const dot = (v, r) => { const p = pt(v); return { l: p.x - r, r: p.x + r, t: p.y - r, b: p.y + r }; };
    const s = screws[system], len = SYS[system].len, part = PART_OF[system];
    const hard = [lab(anchors.screw(), labelW("screw")), lab(anchors[part](), labelW(part))];
    const soft = [[dot(s.localToWorld(V(0, 0.03, 0)), 10), 3], [dot(s.localToWorld(V(0, -len, 0)), 8), 3]];
    if (system === "isotak") soft.push([dot(sleeveG.localToWorld(V(0, -0.3, 0)), 10), 3]);
    for (const el of callouts) {
      if (!el.classList.contains("info")) continue;
      const v = anchors[el.dataset.id](), w = el._w || 120;
      const x = ((v.clone().project(camera).x + 1) / 2) * width;
      const left = el.dataset.side === "left" ? !(x - w < 4 && x + w < width - 4) : x + w > width - 4 && x - w > 4;   // as place() flips it
      soft.push([lab(v, w, left), 1]);
    }
    return { hard, soft };
  }
  // how far rect a, moved by (dx, dy), reaches into rect B
  const pen = (a, B, dx, dy) => {
    const ox = Math.min(a.r + dx, B.right) - Math.max(a.l + dx, B.left), oy = Math.min(a.b + dy, B.bottom) - Math.max(a.t + dy, B.top);
    return ox > 0 && oy > 0 ? Math.min(ox, oy) : 0;
  };
  function updateOffset(av) {
    const k = smooth(0.72, 0.88, current);   // only in the cutaway
    let tx = 0, ty = 0;
    if (av && av.panel && k > 0.001) {
      camera.clearViewOffset();
      camera.updateMatrixWorld();
      scene.updateMatrixWorld();
      const { hard, soft } = layoutRects(), m = 12;
      const grow = (R) => R && { left: R.left - m, right: R.right + m, top: R.top - m, bottom: R.bottom + m };
      const P = grow(av.panel), F = grow(av.floor);
      const viol = (a, dx, dy) => pen(a, P, dx, dy) + (F ? pen(a, F, dx, dy) : 0) +
        Math.max(0, m - a.l - dx) + Math.max(0, a.r + dx - width + m) + Math.max(0, m - a.t - dy) + Math.max(0, a.b + dy - height + m);
      // smallest pan that keeps the question labels clear; sideways is cheaper than up/down (that shows sky)
      const st = 6, nx = Math.round((width * 0.45) / st), ny = Math.round((height * 0.28) / st);
      let best = null;
      for (let j = -ny; j <= ny; j++) {
        for (let i = -nx; i <= nx; i++) {
          const dx = i * st, dy = j * st;
          let cost = Math.abs(dx) + 1.6 * Math.abs(dy);
          if (best && cost >= best.cost) continue;
          for (const a of hard) cost += 1000 * viol(a, dx, dy);
          if (best && cost >= best.cost) continue;
          for (const [a, wt] of soft) cost += wt * viol(a, dx, dy);
          if (!best || cost < best.cost) best = { dx, dy, cost };
        }
      }
      tx = best.dx * k; ty = best.dy * k;
    }
    const f = snapNow || reduce ? 1 : 0.18;
    ofs.x += (tx - ofs.x) * f; ofs.y += (ty - ofs.y) * f;
    if (Math.abs(ofs.x) < 0.5 && Math.abs(ofs.y) < 0.5) { if (camera.view && camera.view.enabled) camera.clearViewOffset(); }
    else camera.setViewOffset(width, height, -ofs.x, -ofs.y, width, height);
  }
  const hits = (a, b) => b && a.l < b.right && a.r > b.left && a.t < b.bottom && a.b > b.top;

  function place(el, id, show, av) {
    tmp.copy(anchors[id]()).project(camera);
    const x = ((tmp.x + 1) / 2) * width, y = ((1 - tmp.y) / 2) * height;
    let ok = show && tmp.z < 1 && x > 6 && x < width - 6 && y > 6 && y < height - 6;
    // label goes to its preferred side, or to the other side when it would run off the canvas
    const w = el._w || (el._w = el.firstElementChild.offsetWidth);
    let left = el.dataset.side ? el.dataset.side === "left" : x > width * 0.6;
    if (left && x - w < 4 && x + w < width - 4) left = false;
    else if (!left && x + w > width - 4 && x - w > 4) left = true;
    // layer names are only labels: hide one rather than leave it half under the caption or the step bar
    if (ok && av && el.classList.contains("info")) {
      const R = { l: left ? x - w : x - 6, r: left ? x + 6 : x + w, t: y - 16, b: y + 16 };
      if (hits(R, av.panel) || hits(R, av.floor)) ok = false;
    }
    el.style.transform = `translate3d(${x.toFixed(1)}px, ${y.toFixed(1)}px, 0)`;
    if (el._ok !== ok) { el._ok = ok; el.classList.toggle("on", ok); if (el.tagName === "BUTTON") el.tabIndex = ok ? 0 : -1; el.setAttribute("aria-hidden", String(!ok)); }
    if (ok && el._left !== left) { el._left = left; el.classList.toggle("flip", left); }
  }

  function frame() {
    raf = 0;
    const dt = Math.min(clock.getDelta(), 0.05);
    const t = clock.elapsedTime;
    current += (target - current) * (reduce ? 1 : 1 - Math.pow(0.002, dt));
    pointerS.x += (pointer.x - pointerS.x) * 0.06;
    pointerS.y += (pointer.y - pointerS.y) * 0.06;

    const u = pathT(clamp(current));
    const near = smooth(0.5, 1, u);
    posCurve.getPoint(u, camPos); tgtCurve.getPoint(u, camTgt);
    const portrait = camera.aspect < 0.8;
    const pull = lerp(portrait ? 1.5 : camera.aspect < 1.2 ? 1.2 : 1, portrait ? 1.35 : 1, near);
    camPos.sub(camTgt).multiplyScalar(pull).add(camTgt);
    if (!reduce) {
      const amp = 1 - near * 0.975;
      camPos.x += (pointerS.x * 2.2 + Math.sin(t * 0.25) * 0.4) * amp;
      camPos.y += (-pointerS.y * 1.4 + Math.sin(t * 0.33) * 0.2) * amp;
    }
    camera.position.copy(camPos);
    camera.lookAt(camTgt);

    // tighten the shadow box around the cutaway for crisp close-up shadows
    const half = lerp(60, 2.4, smooth(0.55, 0.9, u));
    Object.assign(sun.shadow.camera, { left: -half, right: half, top: half, bottom: -half });
    sun.shadow.camera.updateProjectionMatrix();
    sun.target.position.copy(cutFocus).multiplyScalar(smooth(0.5, 0.9, u));
    sun.position.copy(sun.target.position).addScaledVector(sunDir, 120);

    setScene(current);
    const av = avoid && current > 0.7 ? avoid() : null;   // read the HTML layout before writing to it
    updateOffset(av);

    for (const id of Object.keys(highlightMats)) {
      glow[id] += ((highlighted === id ? 1 : 0) - glow[id]) * 0.15;
      for (const m of highlightMats[id]) { m.emissive.copy(redLin); m.emissiveIntensity = glow[id] * 0.35; }
    }

    renderer.render(scene, camera);
    const pinStage = current > 0.2 && current < 0.64, partStage = current > 0.78;
    for (const el of pins) place(el, el.dataset.id, pinStage);
    for (const el of callouts) place(el, el.dataset.id, partStage && (!el.dataset.sys || el.dataset.sys === system), av);
    if (running && visible) raf = requestAnimationFrame(frame);
  }
  function kick() { if (!raf && running && visible) raf = requestAnimationFrame(frame); }
  const visObs = new IntersectionObserver(([en]) => { visible = en.isIntersecting; kick(); });
  visObs.observe(canvas);

  // ---------- Picking: hover highlights, click triggers the matching pin / callout ----------
  const ray = new THREE.Raycaster(), ndc = new THREE.Vector2();
  function pick(ev) {
    const r = canvas.getBoundingClientRect();
    ndc.set(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(ndc, camera);
    for (const hit of ray.intersectObjects(pickList, false)) {
      if (!shown(hit.object)) continue;
      const id = pickMap.get(hit.object);
      if (id === "ask" && hit.face && hit.face.materialIndex !== 4) return null; // only the glass front
      const isPin = PIN_IDS.includes(id);
      if (isPin && current > 0.2 && current < 0.64) return id;
      if (!isPin && current > 0.78) return id;
      if (!isPin) continue;
      return null;
    }
    return null;
  }
  let hoverId = null;
  const listeners = new AbortController();   // dispose() removes the canvas listeners in one go
  canvas.addEventListener("pointermove", (ev) => {
    const r = canvas.getBoundingClientRect();
    pointer.x = ((ev.clientX - r.left) / r.width) * 2 - 1;
    pointer.y = ((ev.clientY - r.top) / r.height) * 2 - 1;
    if (ev.pointerType !== "mouse") return;
    const id = pick(ev);
    if (id !== hoverId) { hoverId = id; canvas.style.cursor = id ? "pointer" : ""; onHover && onHover(id); }
  }, { signal: listeners.signal });
  canvas.addEventListener("pointerleave", () => {
    pointer.x = pointer.y = 0;
    if (hoverId) { hoverId = null; canvas.style.cursor = ""; onHover && onHover(null); }
  }, { signal: listeners.signal });
  canvas.addEventListener("click", (ev) => {
    const id = pick(ev);
    const el = id && [...pins, ...callouts].find((h) => h.dataset.id === id);
    if (el) el.click();
  }, { signal: listeners.signal });

  // ---------- Teardown (the React component unmounts the scene; the old page never did) ----------
  let disposed = false;
  function dispose() {
    if (disposed) return;
    disposed = true;
    running = false;
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    resizeObs.disconnect();
    visObs.disconnect();
    listeners.abort();
    if (hoverId) { hoverId = null; canvas.style.cursor = ""; }
    // everything on the GPU: geometries, materials and their textures, also the ones not attached right now
    const geos = new Set([plateGeo, headGeo, sleeveHeadGeo]), mats = new Set([steel]), texs = new Set([scene.background]);
    scene.traverse((o) => {
      if (o.geometry) geos.add(o.geometry);
      if (o.material) for (const m of [].concat(o.material)) mats.add(m);
    });
    for (const m of mats) for (const v of Object.values(m)) if (v && v.isTexture) texs.add(v);
    for (const o of [panels, plates, heads]) o.dispose();   // instance buffers
    for (const g of geos) g.dispose();
    for (const m of mats) m.dispose();
    for (const t of texs) if (t && t.isTexture) t.dispose();
    sun.shadow.dispose();
    renderer.dispose();
  }

  return {
    start() { if (disposed) return; running = true; clock.getDelta(); kick(); },
    setProgress(p) { target = clamp(p); },
    highlight(id) { highlighted = id; },
    setSystem(k) { setSystem(k); kick(); },
    relayout() { for (const el of [...pins, ...callouts]) el._w = 0; },   // after label text changes
    // jump to the scroll position without easing and draw one frame (debugging, screenshots)
    snap() { if (disposed) return; current = target; if (raf) cancelAnimationFrame(raf); raf = 0; snapNow = true; frame(); frame(); snapNow = false; },
    // stop the loop, remove observers and listeners, free the GPU resources; safe to call twice
    dispose,
  };
}
