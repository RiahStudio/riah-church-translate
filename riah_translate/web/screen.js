// Church screen: listens to the app and keeps the newest lines at the bottom, one column per language.
// A spoken line and its translations share one row, so they always sit level with each other.
// While a sentence is still being spoken, its translation already shows as a "draft" that grows and
// is then settled when the sentence ends.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const stage = $("stage"), rowsEl = $("rows"), labelsEl = $("labels"), guidesEl = $("guides"), dot = $("linkDot");
  const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const NARROW = new Set(["zh", "zh-TW", "ja"]);   // dense scripts need less width for the same words
  // The public demo (riahstudio.com/churchtranslate) plays a recorded run into this screen itself,
  // so there is no app to listen to. tools/build_demo.py marks its copy with data-feed="demo".
  const DEMO = document.documentElement.dataset.feed === "demo";
  // ?layout=strip: compact lower-third under slides. ?layout=bar: bottom bar over slides.
  // ?layout=side: right column. ?bg=dark|scrim|pill|clear overrides the overlay backdrop (ProPresenter / OBS).
  const PARAMS = new URLSearchParams(location.search);
  const LAYOUT = PARAMS.get("layout");
  const URL_BG = PARAMS.get("bg");
  if (LAYOUT === "strip" || LAYOUT === "bar" || LAYOUT === "side") {
    document.documentElement.dataset.layout = LAYOUT;
    if (URL_BG && ["dark", "scrim", "pill", "clear"].includes(URL_BG)) {
      document.documentElement.dataset.bg = URL_BG;
    } else if (LAYOUT === "strip") {
      document.documentElement.dataset.bg = "scrim";
    }
    // A window of its own must stay see-through: a dark color scheme would give it a dark backdrop.
    // (The operator's miniature is inside a dark page, so it keeps the dark scheme.)
    if (window.top === window) document.documentElement.style.colorScheme = "normal";
  }
  // A miniature inside another page (the operator's preview, the demo): that page already carries the
  // Riah marks and wordmark, and a page shows them once, so the standby keeps only its note.
  if (window.top !== window && !LAYOUT) document.documentElement.dataset.framed = "";

  let names = {};          // code -> label shown above each column
  let langs = { src: "en", tgts: ["th"] };
  let display = {
    fontScale: 1, swap: false, labels: true, visibleRows: 3, wakeLock: false, showSrc: true,
    hidden: false, overlayBg: "", showQr: false, overlayPos: "bottom", sidePos: "right",
    textAlign: "left", textColor: "#ededef", dstColor: "", bgColor: "#000000", bgOpacity: 0.84,
    lineHeight: 1.3, padX: 5, padY: 4.5, srcRatio: 0.5, textShadow: false, fadeOld: true,
    animate: true, qrPos: "tr", qrSize: "md", churchName: "", standbyText: "",
  };
  let cols = [];           // [{code, role: "src" | "dst"}] in screen order
  // What is on screen, kept so the columns can be rebuilt when the languages change.
  let lines = [];          // {id, seg, src, dst: {lang: text}, draft: {lang: text}}
  let partial = { text: "", seg: null, drafts: {} };
  let partialRow = null;   // the row for words still being spoken
  let wake = null;

  // ------------------------------------------------------------------ columns
  function columns() {
    const tgts = (langs.tgts || []).filter((t) => t !== langs.src);
    let out = tgts.map((code) => ({ code, role: "dst" }));
    if (display.showSrc !== false || !out.length) {
      const src = { code: langs.src, role: "src" };
      out = display.swap ? [...out, src] : [src, ...out];
    }
    return out;
  }

  function layout() {
    cols = columns();
    let tmpl;
    if (cols.length === 2 && cols.some((c) => c.role === "src") && cols.some((c) => c.role === "dst")) {
      const r = Math.min(0.75, Math.max(0.25, Number(display.srcRatio) || 0.5));
      tmpl = cols.map((c) => `${((c.role === "src" ? r : 1 - r) * 2).toFixed(3)}fr`).join(" ");
    } else {
      tmpl = cols.map((c) => (NARROW.has(c.code) ? "0.85fr" : "1fr")).join(" ");
    }
    const root = document.documentElement.style;
    root.setProperty("--cols", tmpl);
    root.setProperty("--n", String(cols.length));
    stage.dataset.cols = String(cols.length);
    labelsEl.textContent = "";
    guidesEl.textContent = "";
    for (const c of cols) {
      const lab = document.createElement("span");
      lab.className = "lab " + c.role;
      lab.lang = c.code;
      lab.textContent = label(c.code);
      labelsEl.append(lab);
      guidesEl.append(document.createElement("span"));
    }
  }

  // ------------------------------------------------------------------ rows
  function makeRow() {
    const row = document.createElement("div");
    row.className = "row";
    for (const c of cols) {
      const cell = document.createElement("div");
      cell.className = "cell " + c.role;
      cell.lang = c.code;
      cell.dataset.lang = c.code;
      if (c.role === "dst") cell.classList.add("waiting");
      row.append(cell);
    }
    return row;
  }

  function cells(row, role) {
    return [...row.children].filter((c) => c.classList.contains(role));
  }

  function cellFor(row, code) {
    return [...row.children].find((c) => c.classList.contains("dst") && c.dataset.lang === code) || null;
  }

  function setSrc(row, text) {
    for (const c of cells(row, "src")) c.textContent = text || "";
  }

  // A translation cell shows the final text, else the draft, else nothing yet. A final that is empty
  // stays empty: the line was the rest of a Bible verse already shown whole on the line before.
  function fillDst(row, dst, draft) {
    for (const cell of cells(row, "dst")) {
      const code = cell.dataset.lang;
      const settled = !!dst && typeof dst[code] === "string";
      const text = settled ? dst[code] : (draft && draft[code]) || "";
      cell.textContent = text;
      cell.classList.toggle("draft", !settled && !!text);
      cell.classList.toggle("waiting", !text);
    }
  }

  function updateEmpty(row) {
    row.classList.toggle("empty", ![...row.children].some((c) => c.textContent));
  }

  function ensurePartial() {
    if (!partialRow || !partialRow.isConnected) {
      partialRow = makeRow();
      partialRow.classList.add("partial");
      rowsEl.append(partialRow);
      setSrc(partialRow, partial.text);
      fillDst(partialRow, null, partial.drafts);
      updateEmpty(partialRow);
    }
    return partialRow;
  }

  function rowFor(line) {
    return rowsEl.querySelector(`.row.done[data-id="${CSS.escape(String(line.id))}"]`);
  }

  // FLIP: remember where rows were, change the DOM, then glide them from old to new spots.
  function glide(change) {
    if (reduceMotion || display.animate === false) { change(); trim(); return; }
    const before = new Map();
    for (const r of rowsEl.children) {
      const box = r.getBoundingClientRect();
      before.set(r, box.height ? box.top : null);   // null: hidden (an empty partial row)
    }
    change();
    for (const r of rowsEl.children) {
      const was = before.get(r);
      if (was === undefined) continue;
      if (was === null) {
        // It was hidden, so it has no old spot to slide from. Fade it in where it belongs once the
        // rows above have glided out of its way (same 420 ms), so it never shows on top of them.
        if (r.getBoundingClientRect().height)
          r.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 260, delay: 400, easing: "ease-out", fill: "backwards" });
        continue;
      }
      const dy = was - r.getBoundingClientRect().top;
      if (Math.abs(dy) < 0.5) continue;
      r.animate([{ transform: `translateY(${dy}px)` }, { transform: "none" }],
        { duration: 420, easing: "cubic-bezier(.22,.8,.3,1)" });
    }
    trim();
  }

  // Keep a few finished rows (the oldest fades away at the top), drop the rest.
  // In compact strip mode keep at most 2 rows so the strip never crowds the slides.
  function trim() {
    const raw = Math.max(1, Number(display.visibleRows) || 3);
    const keep = LAYOUT === "strip" ? Math.min(2, raw) : raw + 1;
    const done = [...rowsEl.querySelectorAll(".row.done")];
    for (const r of done.slice(0, Math.max(0, done.length - keep))) r.remove();
    if (lines.length > 40) lines = lines.slice(-20);
  }

  function addLine(ev) {
    const keep = ev.keepDraft && ev.seg != null && ev.seg === partial.seg ? { ...partial.drafts } : {};
    const line = { id: ev.id, seg: ev.seg, src: ev.src, dst: {}, draft: keep };
    if (typeof ev.dst === "string" && langs.tgts[0]) line.dst[langs.tgts[0]] = ev.dst;
    lines.push(line);
    partial = { text: "", seg: ev.seg == null ? null : ev.seg + 1, drafts: {} };
    glide(() => {
      const row = ensurePartial();          // the words already on screen become the finished line
      row.classList.remove("partial", "empty");
      row.classList.add("done");
      row.dataset.id = ev.id;
      setSrc(row, ev.src);
      fillDst(row, line.dst, line.draft);
      partialRow = null;
      ensurePartial();
    });
  }

  function setTranslation(ev) {
    const code = ev.lang || langs.tgts[0];   // older recordings had one language and no `lang`
    const line = lines.find((l) => l.id === ev.id);
    if (!line) return;
    line.dst[code] = ev.dst;
    const row = rowFor(line);
    if (row) glide(() => fillDst(row, line.dst, line.draft));
  }

  function setDraft(ev) {
    const line = ev.seg == null ? null : lines.find((l) => l.seg === ev.seg);
    if (line) {
      // The sentence ended while this draft was being made: it still belongs to that line.
      if (typeof line.dst[ev.lang] === "string") return;
      line.draft[ev.lang] = ev.text;
      const row = rowFor(line);
      if (row) glide(() => fillDst(row, line.dst, line.draft));
      return;
    }
    if (partial.seg != null && ev.seg !== partial.seg) return;
    partial.seg = ev.seg;
    partial.drafts[ev.lang] = ev.text;
    glide(() => {
      const row = ensurePartial();
      fillDst(row, null, partial.drafts);
      updateEmpty(row);
    });
  }

  function setPartial(ev) {
    if (ev.seg != null && ev.seg !== partial.seg) partial.drafts = {};
    if (ev.seg !== undefined) partial.seg = ev.seg;
    partial.text = ev.text || "";
    glide(() => {
      const row = ensurePartial();
      setSrc(row, partial.text);
      fillDst(row, null, partial.drafts);
      updateEmpty(row);
    });
  }

  function renderAll() {
    layout();
    rowsEl.textContent = "";
    partialRow = null;
    for (const l of lines) {
      const row = makeRow();
      row.classList.add("done");
      row.dataset.id = l.id;
      setSrc(row, l.src);
      fillDst(row, l.dst, l.draft);
      rowsEl.append(row);
    }
    ensurePartial();
    trim();
  }

  function loadSnapshot(snap) {
    lines = (snap.lines || []).map((l) => ({
      id: l.id, seg: l.seg, src: l.src,
      dst: typeof l.dst === "string" ? { [langs.tgts[0]]: l.dst } : { ...(l.dst || {}) },
      draft: { ...(l.draft || {}) },
    }));
    partial = { text: snap.partial || "", seg: snap.seg == null ? null : snap.seg, drafts: { ...(snap.drafts || {}) } };
    renderAll();
  }

  function hexToRgb(hex) {
    const m = /^#?([0-9a-f]{6})$/i.exec(String(hex || "").trim());
    if (!m) return "0, 0, 0";
    const n = parseInt(m[1], 16);
    return `${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}`;
  }

  // ------------------------------------------------------------------ look
  function applyDisplay(d) {
    const before = `${display.swap}|${display.showSrc}|${display.srcRatio}`;
    const rowsBefore = Number(display.visibleRows) || 3;
    Object.assign(display, d || {});
    const root = document.documentElement.style;
    root.setProperty("--scale", String(Math.min(2.4, Math.max(0.4, Number(display.fontScale) || 1))));
    root.setProperty("--lh", String(Math.min(2.0, Math.max(1.05, Number(display.lineHeight) || 1.3))));
    root.setProperty("--pad-x", `${Math.min(16, Math.max(0, Number(display.padX ?? 5)))}vw`);
    root.setProperty("--pad-y", `${Math.min(16, Math.max(0, Number(display.padY ?? 4.5)))}vh`);
    if (["left", "center", "right"].includes(display.textAlign)) root.setProperty("--align", display.textAlign);
    if (/^#[0-9a-f]{6}$/i.test(display.textColor || "")) root.setProperty("--ink", display.textColor);
    root.setProperty("--dst-ink", /^#[0-9a-f]{6}$/i.test(display.dstColor || "") ? display.dstColor : "var(--ink)");
    if (/^#[0-9a-f]{6}$/i.test(display.bgColor || "")) {
      if (!LAYOUT) root.setProperty("--bg", display.bgColor);
      root.setProperty("--overlay-rgb", hexToRgb(display.bgColor));
    }
    const alpha = Math.min(1, Math.max(0, Number(display.bgOpacity ?? 0.84)));
    root.setProperty("--overlay-alpha", String(alpha));

    stage.classList.toggle("no-labels", !display.labels);
    stage.classList.toggle("is-hidden", !!display.hidden);
    stage.classList.toggle("has-shadow", !!display.textShadow);
    stage.classList.toggle("no-fade", display.fadeOld === false);
    stage.classList.toggle("no-anim", display.animate === false);
    if (LAYOUT) {
      document.documentElement.dataset.pos = display.overlayPos === "top" ? "top" : "bottom";
    }
    setWake(!!display.wakeLock);
    arrange(!!display.arrange && !!LAYOUT);
    if (LAYOUT && !URL_BG) {
      const bg = display.overlayBg || (LAYOUT === "strip" ? "scrim" : "dark");
      if (["dark", "scrim", "pill", "clear"].includes(bg)) document.documentElement.dataset.bg = bg;
    }
    const note = $("standbyNote");
    if (note) {
      const custom = (display.standbyText || "").trim();
      const church = (display.churchName || "").trim();
      note.textContent = custom || (church ? `${church} · Subtitles will appear here when the service starts.`
        : "Subtitles will appear here when the service starts.");
    }
    updateQr();
    // More lines or ratio asked for: rebuild, since trim() already removed older rows.
    if (`${display.swap}|${display.showSrc}|${display.srcRatio}` !== before || (Number(display.visibleRows) || 3) > rowsBefore) renderAll();
    else trim();
  }

  let qrLoadedFor = "";
  function updateQr() {
    const badge = $("qrBadge"), img = $("qrImg");
    if (!badge || !img || DEMO) return;
    const on = !!display.showQr && !display.hidden && window.top === window && LAYOUT !== "strip";
    badge.hidden = !on;
    badge.dataset.pos = ["tr", "tl", "bl", "br"].includes(display.qrPos) ? display.qrPos : "tr";
    badge.dataset.size = ["sm", "md", "lg"].includes(display.qrSize) ? display.qrSize : "md";
    if (on && qrLoadedFor !== "listen") {
      qrLoadedFor = "listen";
      img.src = "/api/qr.svg?target=listen";
    }
  }

  // ------------------------------------------------------------------ arrange
  // "Move or resize" on the operator page: the bar (or column) shows a frame. Drag inside it to move
  // it, drag an edge or corner to resize it (Captain, 2026-11-29). Only the app's own window can move;
  // in the operator's miniature the frame just shows that arranging is on. The app remembers the spot.
  let frame = null;
  function arrange(on) {
    document.documentElement.toggleAttribute("data-arrange", on);
    if (!on || frame) return;
    frame = document.createElement("div");
    frame.className = "arrange";
    const tip = document.createElement("p");
    tip.className = "arrange-tip";
    tip.textContent = "Drag to move · drag an edge or corner to resize";
    frame.append(tip);
    for (const edge of ["n", "s", "e", "w", "ne", "nw", "se", "sw"]) {
      const g = document.createElement("span");
      g.className = "grip grip-" + edge;
      g.dataset.edge = edge;
      frame.append(g);
    }
    frame.addEventListener("pointerdown", startDrag);
    document.body.append(frame);
  }

  const api = () => (window.top === window && window.pywebview && window.pywebview.api) || null;
  let drag = null;
  async function startDrag(e) {
    const a = api();
    if (!a || e.button !== 0 || !document.documentElement.hasAttribute("data-arrange")) return;
    e.preventDefault();
    frame.setPointerCapture(e.pointerId);
    const edge = (e.target.dataset && e.target.dataset.edge) || "move";
    const d = { a, edge, k: 1, g: null, at: { sx: e.screenX, sy: e.screenY }, want: null, busy: false, id: e.pointerId };
    drag = d;
    try { d.g = await a.geometry(); } catch (_) { if (drag === d) drag = null; return; }
    // The window toolkit may count in device pixels; the page counts in CSS pixels.
    d.k = innerWidth ? d.g.width / innerWidth : 1;
  }
  function nextSpot(e, d = drag) {
    const { edge, k, g, at } = d;
    if (!g) return null;
    const dx = (e.screenX - at.sx) * k, dy = (e.screenY - at.sy) * k;
    let { x, y, width: w, height: h } = g;
    if (edge === "move") { x += dx; y += dy; }
    if (edge.includes("e")) w += dx;
    if (edge.includes("s")) h += dy;
    if (edge.includes("w")) { x += dx; w -= dx; }
    if (edge.includes("n")) { y += dy; h -= dy; }
    return { x, y, w, h };
  }
  // One move at a time: while the window is being placed, only the newest spot waits its turn.
  async function push() {
    const d = drag;
    if (!d || d.busy || !d.want) return;
    const s = d.want;
    d.want = null;
    d.busy = true;
    try { await d.a.place(s.x, s.y, s.w, s.h); } catch (_) { /* the next move tries again */ }
    d.busy = false;
    if (drag === d) push();
  }
  addEventListener("pointermove", (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    drag.want = nextSpot(e);
    push();
  });
  async function endDrag(e) {
    if (!drag || e.pointerId !== drag.id) return;
    const d = drag;
    drag = null;
    const s = nextSpot(e, d);
    if (!s) return;                      // let go before the window answered: it never moved
    while (d.busy) await new Promise((r) => setTimeout(r, 16));
    try {
      await d.a.place(s.x, s.y, s.w, s.h);
      await d.a.remember();
    } catch (_) { /* nothing to do: it stays where it is */ }
  }
  addEventListener("pointerup", endDrag);
  addEventListener("pointercancel", endDrag);

  function label(code) {
    const n = names[code];
    if (!n) return code;
    return n.native && n.native !== n.name ? `${n.native} · ${n.name}` : n.name;
  }

  function applyLangs(l) {
    if (l) {
      const tgts = l.tgts || (l.tgt ? [l.tgt] : []);
      const changed = l.src !== langs.src || tgts.join() !== (langs.tgts || []).join();
      langs = { src: l.src, tgts };
      if (changed) partial.drafts = {};
    }
    renderAll();
  }

  // Off unless the operator turns it on: keeps the projector laptop's display from sleeping mid-sermon.
  async function setWake(on) {
    try {
      if (on && !wake && "wakeLock" in navigator && document.visibilityState === "visible") {
        wake = await navigator.wakeLock.request("screen");
        wake.addEventListener("release", () => { wake = null; });
      } else if (!on && wake) {
        await wake.release();
        wake = null;
      }
    } catch (_) { wake = null; }
  }
  document.addEventListener("visibilitychange", () => setWake(!!display.wakeLock));

  // ------------------------------------------------------------------ live feed
  function handle(ev) {
    switch (ev.type) {
      case "snapshot":
        Object.assign(display, ev.display || {});
        if (ev.langs) langs = { src: ev.langs.src, tgts: ev.langs.tgts || (ev.langs.tgt ? [ev.langs.tgt] : []) };
        applyDisplay({});
        loadSnapshot(ev);
        break;
      case "line": addLine(ev); break;
      case "translation": setTranslation(ev); break;
      case "draft": setDraft(ev); break;
      case "partial": setPartial(ev); break;
      case "display": applyDisplay(ev.display); break;
      case "langs": applyLangs(ev); break;
      case "clear":
        lines = [];
        partial = { text: "", seg: partial.seg, drafts: {} };
        renderAll();
        break;
      case "status": live = LIVE.has(ev.state); break;
    }
    if (ev.type === "snapshot" && ev.status) live = LIVE.has(ev.status.state);
    standby();
  }

  // The Riah card shows only while the app is stopped and nothing is on screen.
  const LIVE = new Set(["listening", "loading", "reconnecting"]);
  let live = DEMO;      // the demo plays a recording, so it never shows the stopped card
  function standby() {
    const empty = !rowsEl.querySelector(".row.done") && !rowsEl.querySelector(".row.partial:not(.empty)");
    stage.classList.toggle("standby-on", !live && empty);
    stage.classList.toggle("has-words", !empty);   // the bar's dark band shows only behind words
  }

  function connect() {
    const es = new EventSource("/events");
    es.onopen = () => dot.classList.remove("on");
    es.onerror = () => dot.classList.add("on");   // the browser retries on its own
    es.onmessage = (m) => {
      try { handle(JSON.parse(m.data)); } catch (e) { console.warn("bad event", e); }
    };
  }

  function setNames(list) {
    for (const l of list) names[l.code] = l;
    renderAll();
  }
  if (!DEMO) fetch("/api/langs").then((r) => r.json()).then(setNames).catch(() => {});

  // ------------------------------------------------------------------ screen controls
  function toggleFullscreen() {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else document.documentElement.requestFullscreen().catch(() => {});
  }
  addEventListener("keydown", (e) => {
    if (e.key === "f" || e.key === "F") toggleFullscreen();
  });
  addEventListener("dblclick", toggleFullscreen);

  let idleTimer = 0;
  function wakeCursor() {
    document.body.classList.remove("idle");
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => document.body.classList.add("idle"), 2500);
  }
  addEventListener("mousemove", wakeCursor);
  wakeCursor();

  renderAll();
  standby();
  window.riahScreen = { handle, setNames };   // lets tests and the demo drive the screen without a live feed
  if (!DEMO) connect();
})();
