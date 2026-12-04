(function () {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));

  // ---------- Config & state ----------
  const params = new URLSearchParams(location.search);
  const API_BASE = (params.get("api") || window.APP_CONFIG.apiBase || "").replace(/\/$/, "");
  const LIVE = !!API_BASE;
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch {} },
  };
  let lang = params.get("lang") || store.get("sfs.lang") || "de";
  if (!window.I18N[lang]) lang = "en";
  const t = (k) => window.I18N[lang][k] ?? window.I18N.en[k] ?? k;
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const finePointer = matchMedia("(pointer: fine)").matches;
  const smooth = reduce ? "auto" : "smooth";

  // ---------- API ----------
  async function ask(question) {
    if (!LIVE) return window.mockAsk(question, lang);
    const t0 = performance.now();
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), window.APP_CONFIG.requestTimeoutMs || 60000);
    try {
      const r = await fetch(`${API_BASE}/ask`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, language: lang }),
        signal: ctrl.signal,
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const d = await r.json();
      return {
        status: ["answer", "clarify", "not_found"].includes(d.status) ? d.status : "answer",
        answer: d.answer || "",
        sources: Array.isArray(d.sources) ? d.sources : [],
        response_time_ms: d.response_time_ms ?? Math.round(performance.now() - t0),
        llm_used: d.llm_used,
      };
    } catch (e) {
      return { status: "error", answer: t("error") + ` (${e.name === "AbortError" ? "timeout" : e.message})`, sources: [], response_time_ms: Math.round(performance.now() - t0) };
    } finally {
      clearTimeout(timer);
    }
  }

  // ---------- Helpers ----------
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtTime = (ms) => (ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);
  const statusLabel = (s) => ({ answer: t("statusAnswer"), clarify: t("statusClarify"), not_found: t("statusNotFound"), error: "Error" }[s] || s);
  // citation as in the SFS deep dive: "Product Sheet BS-6,1 | EN | V3.01, p. 2 (Product Range)"
  const hasPage = (s) => s.page != null && s.page !== "";
  const pageLabel = (s, p = t("page")) => [hasPage(s) ? `${p} ${s.page}` : "", s.section ? `(${s.section})` : ""].filter(Boolean).join(" ");
  const srcLabel = (s, p) => { const pg = pageLabel(s, p); return pg ? `${s.file}, ${pg}` : s.file; };
  // keep product codes (BS-6,1×320, TI-T25-6,3, IR2-4,8) on one line; input must already be escaped
  const codes = (html) => html.replace(/\b[A-Z][A-Za-z0-9]*(?:-[A-Za-z0-9,.×]*[A-Za-z0-9×])+/g, '<span class="nw">$&</span>');
  function renderAnswer(text, validIds) {
    return codes(esc(text)).replace(/\[(\d+)\]/g, (m, n) => (validIds.has(+n) ? `<button class="cite" data-n="${n}" title="${esc(t("sources"))} ${n}">${n}</button>` : m));
  }
  const ICON_DOC = `<svg width="14" height="16" viewBox="0 0 14 16" aria-hidden="true"><path d="M1.5 1h7l4 4v10h-11z M8.5 1v4h4" fill="none" stroke="currentColor" stroke-width="1.2"/></svg>`;
  const ICON_COPY = `<svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M4.5 4.5h8v8h-8z M9.5 4.5v-3h-8v8h3" fill="none" stroke="currentColor" stroke-width="1.2"/></svg>`;

  // ---------- Elements ----------
  const scroll = $("#scroll"), thread = $("#thread"), welcome = $("#welcome"), input = $("#input");
  const stage = $("#stage"), sticky = $("#stage-sticky");
  const pins = $$(".pin"), callouts = $$(".callout");
  const askable = callouts.filter((c) => !c.classList.contains("info"));   // layer labels are not buttons

  // ---------- i18n ----------
  function applyI18n() {
    document.documentElement.lang = lang;
    $$("[data-i18n]").forEach((el) => {
      if ("codes" in el.dataset) el.innerHTML = codes(esc(t(el.dataset.i18n)));
      else el.textContent = t(el.dataset.i18n);
    });
    $$("[data-i18n-ph]").forEach((el) => { el.placeholder = t(el.dataset.i18nPh); });
    $$("[data-i18n-aria]").forEach((el) => { el.setAttribute("aria-label", t(el.dataset.i18nAria)); });
    $$("[data-lang]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.lang === lang)));
    const modeText = LIVE ? `${t("live")} · ${API_BASE}` : t("mock");
    $$(".mode-text").forEach((el) => { el.textContent = modeText; el.classList.toggle("live", LIVE); });
    renderExamples();
    renderHistory();
    setTitle();
    $("#sys-desc").innerHTML = codes(esc(t("sys")[system] || ""));
    renderBatch();
    if (scene) scene.relayout();
    $$(".turn").forEach((el) => el._rerender && el._rerender());
  }

  function renderExamples() {
    const groups = [["answer", t("groupAnswer")], ["edge", t("groupEdge")]];
    $("#chips").innerHTML = groups.map(([g, label]) => `
      <div class="group-label">${esc(label)}</div>
      ${window.EXAMPLES.filter((e) => e.group === g).map((e) => `
        <button class="ex" data-q="${esc(e.q)}">
          <span class="tags"><span class="lang">${e.lang.toUpperCase()}</span>${e.id ? `<span class="fsid" title="SFS training set">${esc(e.id)}</span>` : ""}</span>
          <span class="q">${codes(esc(e.q))}</span><span class="arr" aria-hidden="true">→</span>
        </button>`).join("")}`).join("");
  }

  // ---------- Welcome: 3D roof driven by the chat's scroll ----------
  let scene = null, stageIdx = -1;
  function setStageHeight() {
    scroll.style.setProperty("--sh", scroll.clientHeight + "px");
    onScroll();
  }
  function progress() {
    if (welcome.hidden || welcome.classList.contains("no3d")) return 0;
    const range = stage.offsetHeight - scroll.clientHeight;
    return range > 0 ? clamp((scroll.scrollTop - stage.offsetTop) / range) : 0;
  }
  function onScroll() {
    const p = progress();
    if (scene) scene.setProgress(p);
    const s = p < 0.2 ? 0 : p < 0.7 ? 1 : 2;
    if (s !== stageIdx) {
      stageIdx = s;
      sticky.dataset.stage = s;
      $$(".steps [data-go]").forEach((b) => b.setAttribute("aria-current", String(+b.dataset.go === s)));
    }
    $("#steps-fill").style.transform = `scaleX(${p.toFixed(4)})`;
  }
  scroll.addEventListener("scroll", onScroll, { passive: true });
  new ResizeObserver(setStageHeight).observe(scroll);

  const STAGE_P = [0, 0.465, 1];          // street, aerial roof (pins), cutaway with parts apart
  function goStage(i) {
    const range = stage.offsetHeight - scroll.clientHeight;
    scroll.scrollTo({ top: stage.offsetTop + STAGE_P[i] * range, behavior: smooth });
  }
  function setHot(id) {
    [...pins, ...callouts].forEach((h) => h.classList.toggle("hot", h.dataset.id === id));
    if (scene) scene.highlight(id);
  }
  const PIN_ACTIONS = {
    zoom: () => goStage(2),
    examples: () => $("#suggest").scrollIntoView({ behavior: smooth, block: "start" }),
    batch: () => showView("batch"),
    ask: () => focusComposer(),
  };
  pins.forEach((p) => p.addEventListener("click", () => PIN_ACTIONS[p.dataset.id]()));
  // the screw question depends on the system shown in the cutaway
  askable.forEach((c) => c.addEventListener("click", () => {
    const id = c.dataset.id;
    prefill(t("q")[id === "screw" ? `screw_${system}` : id]);
  }));

  // three SFS systems: isofast (metal stress plate) · isotak (plastic sleeve) · isoweld (welded plate)
  let system = "isotak";
  function setSystem(k) {
    system = k;
    $$("[data-system]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.system === k)));
    $("#sys-desc").innerHTML = codes(esc(t("sys")[k] || ""));
    if (scene) scene.setSystem(k);
  }
  [...pins, ...askable].forEach((h) => {
    h.addEventListener("pointerenter", () => setHot(h.dataset.id));
    h.addEventListener("pointerleave", () => setHot(null));
    h.addEventListener("focus", () => setHot(h.dataset.id));
    h.addEventListener("blur", () => setHot(null));
  });

  function loadScript(src) {
    return new Promise((res, rej) => {
      const s = document.createElement("script");
      s.src = src; s.onload = res; s.onerror = () => rej(new Error(`failed to load ${src}`));
      document.head.appendChild(s);
    });
  }
  async function init3d() {
    try {
      // local copy first (offline / on-prem), CDN as fallback
      if (!window.THREE) await loadScript("vendor/three.min.js").catch(() => loadScript("https://cdn.jsdelivr.net/npm/three@0.149.0/build/three.min.js"));
      await loadScript("scene3d.js");
      // in the cutaway the 3D view keeps the fastener clear of the caption and the step bar
      const rel = (el, c) => { const b = el.getBoundingClientRect(); return { left: b.left - c.left, top: b.top - c.top, right: b.right - c.left, bottom: b.bottom - c.top }; };
      const avoid = () => {
        if (sticky.dataset.stage !== "2") return null;
        const c = $("#scene").getBoundingClientRect();
        return { panel: rel($(".cap-2"), c), floor: rel($(".steps"), c) };
      };
      scene = window.SFS3D.create({ canvas: $("#scene"), pins, callouts, reduce, onHover: setHot, avoid });
      scene.setSystem(system);
      scene.start();
      window.sfsScene = scene;   // handy in the console: sfsScene.snap()
      onScroll();
      requestAnimationFrame(() => sticky.classList.add("ready"));
    } catch (err) {
      console.warn("3D welcome unavailable:", err);
      welcome.classList.add("no3d");
      onScroll();
    }
  }

  // ---------- Composer ----------
  function autosize() {
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 180) + "px";
  }
  function focusComposer() {
    input.focus();
    const f = $("#field");
    f.classList.remove("flash"); void f.offsetWidth; f.classList.add("flash");
  }
  function prefill(text) {
    if (!text) return;
    input.value = text;
    autosize();
    focusComposer();
    input.setSelectionRange(text.length, text.length);
  }
  input.addEventListener("input", autosize);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(input.value); }
  });
  $("#form").addEventListener("submit", (e) => { e.preventDefault(); send(input.value); });

  // ---------- Chat history (this browser only) ----------
  const HKEY = "sfs.chats", MAX_CHATS = 20;
  let chats = (() => { try { const a = JSON.parse(store.get(HKEY) || "[]"); return Array.isArray(a) ? a : []; } catch { return []; } })();
  let chatId = null;
  const currentChat = () => chats.find((c) => c.id === chatId);
  function saveChats() {
    chats = chats.slice(0, MAX_CHATS);
    store.set(HKEY, JSON.stringify(chats));
  }
  function renderHistory() {
    $("#history").innerHTML = chats.length
      ? chats.map((c) => `<li>
          <button class="h-item${c.id === chatId ? " active" : ""}" data-chat="${esc(c.id)}" title="${esc(c.title)}">${esc(c.title)}</button>
          <button class="h-del" data-del="${esc(c.id)}" aria-label="${esc(t("deleteChat"))}">×</button>
        </li>`).join("")
      : `<li class="h-empty">${esc(t("noHistory"))}</li>`;
  }
  function setTitle() {
    const batch = $("#view-batch").classList.contains("active");
    const c = currentChat();
    $("#top-title").textContent = batch ? t("batchTitle") : c ? c.title : t("newChat");
  }

  // ---------- Conversation ----------
  let turnCount = 0, busy = false;
  function showWelcome(show) {
    welcome.hidden = !show;
    thread.hidden = show;
    onScroll();
  }
  function clearThread() {
    thread.innerHTML = "";
    turnCount = 0;
  }

  function addTurn(question) {
    showWelcome(false);
    turnCount++;
    const el = document.createElement("article");
    el.className = "turn";
    el.dataset.tid = turnCount;
    el.innerHTML = `
      <div class="msg user"><div class="bubble">${esc(question)}</div></div>
      <div class="msg bot"><span class="avatar" aria-hidden="true"></span>
        <div class="msg-body" aria-live="polite">
          <div class="typing"><span class="dots" aria-hidden="true"><i></i><i></i><i></i></span><span>${esc(t("thinking"))}</span></div>
        </div>
      </div>`;
    thread.appendChild(el);
    return el;
  }

  function fillTurn(el, res, streamIt) {
    const a = $(".msg-body", el);
    const ids = new Set(res.sources.map((s, i) => s.id ?? i + 1));
    const render = (textHtml) => {
      a.innerHTML = `
        <div class="meta">
          <span class="status ${res.status}">${esc(statusLabel(res.status))}</span>
          <span title="${esc(t("colTime"))}">${fmtTime(res.response_time_ms)}</span>
          ${res.llm_used === false && res.status !== "error" ? `<span>${esc(t("noLlm"))}</span>` : ""}
        </div>
        <p class="answer-text">${textHtml}</p>
        ${res.status === "error" ? "" : `
        <div class="sources">
          <div class="src-label">${esc(t("sources"))}</div>
          ${res.sources.length ? `<div class="src-list">${res.sources.map((s, i) => {
            const n = s.id ?? i + 1;
            return `<div class="src" data-n="${n}">
              <button class="src-head" aria-expanded="false" aria-controls="src-${el.dataset.tid}-${n}">
                <span class="n">${n}</span><span class="doc">${ICON_DOC}</span><span class="file">${esc(s.file)}</span>
                <span class="pg">${hasPage(s) ? `${esc(t("page"))} ${esc(s.page)}` : ""}</span>
                <span class="pm" aria-hidden="true"></span>
              </button>
              <div class="src-body" id="src-${el.dataset.tid}-${n}"><div class="src-inner">
                <div class="ref">${esc(srcLabel(s))}</div>
                ${s.snippet ? `<div>“${esc(s.snippet)}”</div>` : ""}
                ${s.url ? `<div style="margin-top:6px"><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(t("openDoc"))} ↗</a></div>` : ""}
              </div></div>
            </div>`;
          }).join("")}</div>` : `<div class="none">${esc(t("noSources"))}</div>`}
        </div>`}
        <div class="actions"><button class="act copy">${ICON_COPY}<span>${esc(t("copy"))}</span></button></div>`;
    };
    el._rerender = () => render(renderAnswer(res.answer, ids));
    el._res = res;

    if (!streamIt) return el._rerender();
    // Typewriter reveal (real token streaming can replace this later)
    const words = res.answer.split(/(\s+)/);
    let i = 0;
    render("");
    const p = $(".answer-text", a);
    const tick = () => {
      if (!p.isConnected) return;
      i = Math.min(words.length, i + 3);
      p.textContent = words.slice(0, i).join("");
      if (i < words.length) requestAnimationFrame(tick);
      else el._rerender();
    };
    tick();
  }

  async function send(question) {
    question = (question || "").trim();
    if (!question || busy) return;
    busy = true;
    $("#send").disabled = true;
    input.value = ""; autosize();
    showView("chat");

    let c = currentChat();
    if (!c) {
      c = { id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6), title: question.slice(0, 90), turns: [] };
      chats.unshift(c);
      chatId = c.id;
    }
    const rec = { q: question, res: null };
    c.turns.push(rec);
    chats = [c, ...chats.filter((x) => x !== c)];
    saveChats(); renderHistory(); setTitle();

    const el = addTurn(question);
    el.scrollIntoView({ behavior: smooth, block: "start" });
    const res = await ask(question);
    rec.res = res;
    saveChats();
    if (el.isConnected) fillTurn(el, res, !reduce);
    else if (chatId === c.id) openChat(c.id);
    busy = false;
    $("#send").disabled = false;
    if (finePointer && el.isConnected) input.focus();
  }

  function openChat(id) {
    const c = chats.find((x) => x.id === id);
    if (!c) return;
    chatId = id;
    clearThread();
    showView("chat");
    if (!c.turns.length) showWelcome(true);
    for (const r of c.turns) {
      const el = addTurn(r.q);
      if (r.res) fillTurn(el, r.res, false);
    }
    renderHistory(); setTitle(); closeNav();
    scroll.scrollTop = scroll.scrollHeight;
  }

  function newChat() {
    chatId = null;
    clearThread();
    showView("chat");
    showWelcome(true);
    scroll.scrollTop = 0;
    renderHistory(); setTitle(); closeNav();
    if (finePointer) input.focus();
  }
  $("#new-chat").addEventListener("click", newChat);
  $("#new-chat-top").addEventListener("click", newChat);

  function deleteChat(id) {
    chats = chats.filter((c) => c.id !== id);
    saveChats();
    if (id === chatId) newChat(); else renderHistory();
  }

  // ---------- Delegated clicks ----------
  document.addEventListener("click", (e) => {
    const ex = e.target.closest(".ex");
    if (ex) return send(ex.dataset.q);

    const sys = e.target.closest("[data-system]");
    if (sys) return setSystem(sys.dataset.system);

    const go = e.target.closest("[data-go]");
    if (go) return goStage(+go.dataset.go);
    const legend = e.target.closest("[data-pin]");
    if (legend) return PIN_ACTIONS[legend.dataset.pin]();

    const open = e.target.closest("[data-chat]");
    if (open) return openChat(open.dataset.chat);
    const del = e.target.closest("[data-del]");
    if (del) return deleteChat(del.dataset.del);

    const cite = e.target.closest(".cite");
    if (cite) {
      const src = $(`.src[data-n="${cite.dataset.n}"]`, cite.closest(".turn"));
      if (!src) return;
      toggleSrc(src, true);
      src.scrollIntoView({ behavior: smooth, block: "nearest" });
      src.classList.add("flash");
      setTimeout(() => src.classList.remove("flash"), 1200);
      return;
    }
    const head = e.target.closest(".src-head");
    if (head) return toggleSrc(head.parentElement);

    const copy = e.target.closest(".copy");
    if (copy) {
      const res = copy.closest(".turn")._res;
      const txt = `${res.answer}\n\n${res.sources.map((s, i) => `[${s.id ?? i + 1}] ${srcLabel(s)}`).join("\n")}`;
      const label = $("span", copy);
      navigator.clipboard?.writeText(txt).then(() => {
        label.textContent = t("copied");
        setTimeout(() => (label.textContent = t("copy")), 1400);
      }).catch(() => {});
    }
  });
  function toggleSrc(src, forceOpen) {
    const open = forceOpen ?? !src.classList.contains("open");
    src.classList.toggle("open", open);
    $(".src-head", src).setAttribute("aria-expanded", String(open));
  }

  // ---------- Views, drawer, language ----------
  function showView(v) {
    $$(".view").forEach((s) => s.classList.toggle("active", s.id === `view-${v}`));
    $$("[data-view]").forEach((b) => b.setAttribute("aria-current", String(b.dataset.view === v)));
    const want = v === "batch" ? "#batch" : "";
    if (location.hash !== want) history.replaceState(null, "", location.pathname + location.search + want);
    setTitle(); closeNav();
    if (v === "chat") requestAnimationFrame(setStageHeight);
  }
  $$("[data-view]").forEach((b) => b.addEventListener("click", () => showView(b.dataset.view)));
  const closeNav = () => document.body.classList.remove("nav-open");
  $("#menu").addEventListener("click", () => document.body.classList.add("nav-open"));
  $("#close-nav").addEventListener("click", closeNav);
  $("#scrim").addEventListener("click", closeNav);
  addEventListener("keydown", (e) => { if (e.key === "Escape") closeNav(); });
  $$("[data-lang]").forEach((b) => b.addEventListener("click", () => {
    lang = b.dataset.lang; store.set("sfs.lang", lang); applyI18n();
  }));

  // ---------- Batch run (final assessment) ----------
  let results = [];
  let stopRequested = false;

  function parseQuestions(text, filename = "") {
    text = text.trim();
    if (!text) return [];
    const lines = text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    // JSONL (practice / final set format): {"ID":..., "Question":...}
    if (/\.jsonl?$/i.test(filename) || lines[0].startsWith("{") || lines[0].startsWith("[")) {
      try {
        const rows = text.startsWith("[") ? JSON.parse(text) : lines.map((l) => JSON.parse(l));
        return rows.map((r, i) => ({ id: r.ID ?? r.id ?? i + 1, question: r.Question ?? r.question ?? "" })).filter((r) => r.question);
      } catch { /* fall through to plain lines */ }
    }
    // CSV with a header containing "question"
    if (/\.csv$/i.test(filename) && /question/i.test(lines[0])) {
      const head = splitCsv(lines[0]).map((h) => h.toLowerCase());
      const qi = head.findIndex((h) => h.includes("question"));
      const ii = head.findIndex((h) => h === "id");
      return lines.slice(1).map((l, i) => { const c = splitCsv(l); return { id: ii >= 0 ? c[ii] : i + 1, question: c[qi] }; }).filter((r) => r.question);
    }
    return lines.map((q, i) => ({ id: i + 1, question: q }));
  }
  function splitCsv(line) {
    const out = []; let cur = "", q = false;
    for (let i = 0; i < line.length; i++) {
      const c = line[i];
      if (q) { if (c === '"' && line[i + 1] === '"') { cur += '"'; i++; } else if (c === '"') q = false; else cur += c; }
      else if (c === '"') q = true; else if (c === "," || c === ";") { out.push(cur); cur = ""; } else cur += c;
    }
    out.push(cur);
    return out.map((s) => s.trim());
  }

  $("#batch-file").addEventListener("change", async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    const qs = parseQuestions(await f.text(), f.name);
    $("#batch-input").value = qs.map((q) => q.question).join("\n");
    $("#batch-input")._ids = qs.map((q) => q.id);
    e.target.value = "";
  });
  $("#batch-input").addEventListener("input", (e) => { e.target._ids = null; });

  function renderBatchRow(r) {
    return `<tr>
      <td class="num">${esc(r.id)}</td>
      <td>${esc(r.question)}</td>
      <td>${r.status ? `<span class="status ${r.status}">${esc(statusLabel(r.status))}</span>` : "…"}</td>
      <td class="ans">${r.answer != null ? esc(r.answer) : ""}</td>
      <td class="src-cell">${(r.sources || []).map((s) => esc(srcLabel(s))).join("<br>")}</td>
      <td class="t">${r.response_time_ms != null ? fmtTime(r.response_time_ms) : ""}</td>
    </tr>`;
  }
  function renderBatch() {
    $("#batch-table-wrap").hidden = !results.length;
    $("#batch-body").innerHTML = results.map(renderBatchRow).join("");
    const done = results.filter((r) => r.status);
    $("#batch-progress").textContent = results.length ? t("progress")(done.length, results.length) : "";
    $("#batch-csv").disabled = $("#batch-json").disabled = !done.length;
    // summary for the final test: how many answered with a source, clarified, not documented; average time
    $("#batch-summary").hidden = !done.length;
    const count = (s) => done.filter((r) => r.status === s).length;
    $("#sum-answer").textContent = count("answer");
    $("#sum-clarify").textContent = count("clarify");
    $("#sum-nf").textContent = count("not_found");
    const times = done.map((r) => r.response_time_ms).filter((x) => x != null);
    $("#sum-time").textContent = times.length ? fmtTime(Math.round(times.reduce((a, b) => a + b, 0) / times.length)) : "–";
  }

  $("#batch-run").addEventListener("click", async () => {
    const btn = $("#batch-run");
    if (btn.dataset.running) { stopRequested = true; return; }
    const ta = $("#batch-input");
    const qs = parseQuestions(ta.value).map((q, i) => ({ ...q, id: ta._ids?.[i] ?? q.id }));
    if (!qs.length) return;
    results = qs.map((q) => ({ id: q.id, question: q.question }));
    stopRequested = false;
    btn.dataset.running = "1";
    btn.innerHTML = `<span>${esc(t("stop"))}</span>`;
    renderBatch();
    for (const r of results) {
      if (stopRequested) break;
      Object.assign(r, await ask(r.question));
      renderBatch();
    }
    delete btn.dataset.running;
    btn.innerHTML = `<span>${esc(t("run"))}</span> <span aria-hidden="true">→</span>`;
  });

  function download(name, text, type) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type }));
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  const stamp = () => new Date().toISOString().slice(0, 16).replace(/[:T]/g, "-");
  const exportRows = () => results.filter((r) => r.status).map((r) => ({
    ID: r.id, Question: r.question, Status: r.status, Answer: r.answer,
    Sources: (r.sources || []).map((s) => ({ file: s.file, page: s.page, ...(s.section ? { section: s.section } : {}) })),
    "Response time (s)": +(r.response_time_ms / 1000).toFixed(2),
  }));
  $("#batch-json").addEventListener("click", () =>
    download(`answers_${stamp()}.json`, JSON.stringify(exportRows(), null, 2), "application/json"));
  $("#batch-csv").addEventListener("click", () => {
    const q = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const rows = exportRows().map((r) => [r.ID, r.Question, r.Status, r.Answer,
      r.Sources.map((s) => srcLabel(s, "p.")).join(" ; "), r["Response time (s)"]].map(q).join(","));
    const csv = "﻿" + ["ID,Question,Status,Answer,Sources,Response time (s)", ...rows].join("\r\n");
    download(`answers_${stamp()}.csv`, csv, "text/csv;charset=utf-8");
  });

  // ---------- Boot ----------
  applyI18n();
  const routeHash = () => showView(location.hash === "#batch" ? "batch" : "chat");
  addEventListener("hashchange", routeHash);
  routeHash();
  setStageHeight();
  init3d();
  // Deep link: index.html?q=... sends a question on arrival
  const q0 = params.get("q");
  if (q0) {
    params.delete("q");
    const rest = params.toString();
    history.replaceState(null, "", location.pathname + (rest ? `?${rest}` : "") + location.hash);
    send(q0);
  } else if (finePointer) {
    input.focus();
  }
})();
