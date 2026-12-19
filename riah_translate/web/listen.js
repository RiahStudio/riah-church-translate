// Congregation phone client (/listen): live captions + live voice translation over church Wi-Fi.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const STORE = "riah-listen-prefs";
  const SPEEDS = [0.9, 1.0, 1.15, 1.25];

  const feed = $("feed"), itemsEl = $("items"), emptyEl = $("emptyState"), emptySub = $("emptySub");
  const liveRow = $("liveRow"), liveSrc = $("liveSrc"), liveDst = $("liveDst");
  const langSelect = $("langSelect"), voiceBtn = $("voiceBtn"), liveChip = $("liveChip");
  const pocketVeil = $("pocketVeil"), pocketLang = $("pocketLang"), pocketLast = $("pocketLast");
  const player = $("player");

  const DEFAULTS = { scale: 1, showSrc: true, speed: 1.0, volume: 1.0, theme: "black", autoScroll: true, keepAwake: true, lang: "" };
  let prefs = { ...DEFAULTS };
  try { Object.assign(prefs, JSON.parse(localStorage.getItem(STORE) || "{}")); } catch (_) {}
  function savePrefs() {
    try { localStorage.setItem(STORE, JSON.stringify(prefs)); } catch (_) {}
  }

  let allLangs = [];
  let langMap = {};
  let broadcast = { src: "en", tgts: ["th"] };
  let allowAnyLang = true;
  let chosenLang = new URLSearchParams(location.search).get("lang") || prefs.lang || "";
  let lines = [];
  let partial = { text: "", seg: null, drafts: {} };
  let voiceOn = false;
  let es = null;
  let wake = null;

  // Audio playback queue: drop oldest if >2 behind so listener stays live with the preacher.
  let audioQueue = [];
  let playing = false;
  let speakingId = null;
  const MAX_QUEUE = 2;

  function applyPrefs() {
    document.documentElement.style.setProperty("--scale", String(prefs.scale));
    document.documentElement.dataset.theme = prefs.theme || "black";
    feed.classList.toggle("hide-src", !prefs.showSrc);
    $("showSrcBtn").setAttribute("aria-pressed", String(!!prefs.showSrc));
    const sp = Number(prefs.speed || 1);
    const spTxt = sp.toFixed(Math.round(sp * 100) % 10 === 0 ? 1 : 2) + "×";
    $("speedBtn").textContent = spTxt;
    if ($("speedOut")) $("speedOut").textContent = spTxt;
    if ($("speedRange")) $("speedRange").value = String(sp);
    const vol = Math.min(1, Math.max(0, Number(prefs.volume ?? 1)));
    if ($("volRange")) $("volRange").value = String(vol);
    if ($("volOut")) $("volOut").textContent = Math.round(vol * 100) + "%";
    if ($("themeSelect")) $("themeSelect").value = prefs.theme || "black";
    if ($("autoScrollChk")) $("autoScrollChk").checked = prefs.autoScroll !== false;
    if ($("wakeChk")) $("wakeChk").checked = prefs.keepAwake !== false;
    player.playbackRate = sp;
    player.volume = vol;
    requestWake(prefs.keepAwake !== false);
  }

  function langLabel(code) {
    const l = langMap[code];
    if (!l) return code;
    return l.native && l.native !== l.name ? `${l.native} · ${l.name}` : l.name;
  }

  function fillLangs() {
    const prev = chosenLang;
    langSelect.textContent = "";
    const screenTgts = (broadcast.tgts || []).filter((t) => t !== broadcast.src);
    const featured = [...screenTgts, broadcast.src].filter(Boolean);

    const g1 = document.createElement("optgroup");
    g1.label = "On the church screen";
    for (const c of featured) {
      g1.append(new Option(langLabel(c), c));
    }
    langSelect.append(g1);

    if (allowAnyLang && allLangs.length) {
      const g2 = document.createElement("optgroup");
      g2.label = "Other languages (live on your phone)";
      const seen = new Set(featured);
      for (const l of allLangs) {
        if (seen.has(l.code) || l.pack) continue;
        g2.append(new Option(langLabel(l.code), l.code));
      }
      if (g2.children.length) langSelect.append(g2);
    }

    const pick = prev && [...langSelect.options].some((o) => o.value === prev)
      ? prev
      : (screenTgts[0] || broadcast.src || "th");
    chosenLang = pick;
    langSelect.value = pick;
    pocketLang.textContent = langLabel(chosenLang);
  }

  function textFor(line) {
    if (chosenLang === broadcast.src) return line.src || "";
    if (line.dst && typeof line.dst[chosenLang] === "string") return line.dst[chosenLang];
    if (line.draft && line.draft[chosenLang]) return line.draft[chosenLang];
    return "";
  }

  function render() {
    const nearBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 90;
    itemsEl.textContent = "";
    const visible = lines.slice(-30);
    for (const l of visible) {
      const dst = textFor(l);
      if (!dst && !l.src) continue;
      const card = document.createElement("article");
      card.className = "line-card" + (speakingId === l.id ? " speaking" : "");
      card.dataset.id = String(l.id);
      if (chosenLang !== broadcast.src && l.src) {
        const s = document.createElement("div");
        s.className = "line-src";
        s.lang = broadcast.src;
        s.textContent = l.src;
        card.append(s);
      }
      const d = document.createElement("div");
      d.className = "line-dst";
      d.lang = chosenLang;
      d.textContent = dst || (chosenLang === broadcast.src ? l.src : "");
      card.append(d);
      itemsEl.append(card);
    }

    const pDst = chosenLang === broadcast.src ? partial.text : (partial.drafts && partial.drafts[chosenLang]) || "";
    const hasLive = !!(partial.text || pDst);
    liveRow.hidden = !hasLive;
    if (hasLive) {
      liveSrc.textContent = chosenLang !== broadcast.src ? (partial.text || "") : "";
      liveDst.lang = chosenLang;
      liveDst.textContent = pDst || partial.text || "";
    }

    emptyEl.hidden = itemsEl.children.length > 0 || hasLive;
    if (prefs.autoScroll !== false && nearBottom) feed.scrollTop = feed.scrollHeight;
  }

  function markSpeaking(id) {
    speakingId = id;
    for (const el of itemsEl.children) {
      el.classList.toggle("speaking", id != null && el.dataset.id === String(id));
    }
  }

  // ------------------------------------------------------------------ voice playback
  function unlockAudio() {
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (AC) {
        const ctx = new AC();
        if (ctx.state === "suspended") ctx.resume().catch(() => {});
        const buf = ctx.createBuffer(1, 1, 22050);
        const src = ctx.createBufferSource();
        src.buffer = buf;
        src.connect(ctx.destination);
        src.start(0);
      }
    } catch (_) {}
    try {
      if ("mediaSession" in navigator && typeof MediaMetadata !== "undefined") {
        navigator.mediaSession.metadata = new MediaMetadata({
          title: "Live Sermon Translation",
          artist: langLabel(chosenLang),
          album: "Riah Church Translate",
        });
      }
    } catch (_) {}
  }

  function stopAudio() {
    audioQueue = [];
    playing = false;
    markSpeaking(null);
    try { player.pause(); player.removeAttribute("src"); player.load(); } catch (_) {}
    try { if ("speechSynthesis" in window) window.speechSynthesis.cancel(); } catch (_) {}
  }

  function enqueueAudio(ev) {
    if (!voiceOn || ev.lang !== chosenLang) return;
    while (audioQueue.length >= MAX_QUEUE) audioQueue.shift();
    audioQueue.push(ev);
    if (!playing) nextAudio();
  }

  function nextAudio() {
    if (!voiceOn || !audioQueue.length) {
      playing = false;
      markSpeaking(null);
      return;
    }
    const ev = audioQueue.shift();
    playing = true;
    markSpeaking(ev.id);
    if (ev.text) pocketLast.textContent = ev.text;

    if (ev.url) {
      player.src = ev.url;
      player.playbackRate = Number(prefs.speed) || 1.0;
      player.play().catch(() => {
        // If browser blocked media playback, try local speech synthesis or advance cleanly.
        if (ev.text) speakLocal(ev.text, ev.lang);
        else { playing = false; nextAudio(); }
      });
      return;
    }
    if (ev.text) {
      speakLocal(ev.text, ev.lang);
    } else {
      playing = false;
      nextAudio();
    }
  }

  function speakLocal(text, lang) {
    if (!("speechSynthesis" in window)) {
      playing = false;
      nextAudio();
      return;
    }
    try {
      const u = new SpeechSynthesisUtterance(text);
      u.lang = lang.replace("_", "-");
      u.rate = Number(prefs.speed) || 1.0;
      u.volume = Math.min(1, Math.max(0, Number(prefs.volume ?? 1)));
      u.onend = () => { playing = false; nextAudio(); };
      u.onerror = () => { playing = false; nextAudio(); };
      window.speechSynthesis.speak(u);
    } catch (_) {
      playing = false;
      nextAudio();
    }
  }

  player.addEventListener("ended", () => { playing = false; nextAudio(); });
  player.addEventListener("error", () => { playing = false; nextAudio(); });

  function setVoice(on) {
    voiceOn = !!on;
    voiceBtn.classList.toggle("is-on", voiceOn);
    voiceBtn.setAttribute("aria-pressed", String(voiceOn));
    voiceBtn.textContent = voiceOn ? "Voice on · Tap to mute" : "Listen with voice";
    if (voiceOn) {
      unlockAudio();
      requestWake(true);
    } else {
      stopAudio();
    }
    connect();
  }

  async function requestWake(on) {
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
  document.addEventListener("visibilitychange", () => requestWake(true));

  // ------------------------------------------------------------------ SSE feed
  function handle(ev) {
    switch (ev.type) {
      case "snapshot":
        if (ev.langs) broadcast = ev.langs;
        if (ev.phone && typeof ev.phone.allowAnyLang === "boolean") allowAnyLang = ev.phone.allowAnyLang;
        if (ev.display && ev.display.churchName) {
          const title = document.querySelector(".empty-title");
          if (title) title.textContent = ev.display.churchName;
        }
        fillLangs();
        lines = (ev.lines || []).map((l) => ({
          id: l.id, seg: l.seg, src: l.src || "",
          dst: typeof l.dst === "string" ? { [broadcast.tgts[0]]: l.dst } : { ...(l.dst || {}) },
          draft: { ...(l.draft || {}) },
        }));
        partial = { text: ev.partial || "", seg: ev.seg, drafts: { ...(ev.drafts || {}) } };
        if (ev.status) setStatus(ev.status.state);
        render();
        break;
      case "langs":
        broadcast = { src: ev.src, tgts: ev.tgts || [] };
        fillLangs();
        render();
        break;
      case "line":
        lines.push({ id: ev.id, seg: ev.seg, src: ev.src || "", dst: {}, draft: {} });
        if (lines.length > 60) lines = lines.slice(-40);
        partial = { text: "", seg: ev.seg == null ? null : ev.seg + 1, drafts: {} };
        render();
        break;
      case "translation": {
        const line = lines.find((l) => l.id === ev.id);
        if (line) {
          const code = ev.lang || broadcast.tgts[0];
          line.dst[code] = ev.dst;
          if (code === chosenLang && ev.dst) pocketLast.textContent = ev.dst;
          render();
        }
        break;
      }
      case "draft":
        if (ev.seg === partial.seg || partial.seg == null) {
          partial.seg = ev.seg;
          partial.drafts[ev.lang] = ev.text;
          render();
        }
        break;
      case "partial":
        if (ev.seg != null && ev.seg !== partial.seg) partial.drafts = {};
        partial.seg = ev.seg;
        partial.text = ev.text || "";
        render();
        break;
      case "audio":
        enqueueAudio(ev);
        break;
      case "clear":
        lines = [];
        partial = { text: "", seg: partial.seg, drafts: {} };
        stopAudio();
        render();
        break;
      case "status":
        setStatus(ev.state);
        break;
    }
  }

  function setStatus(st) {
    const live = st === "listening" || st === "loading" || st === "reconnecting";
    liveChip.className = "riah-status " + (st === "listening" ? "riah-status--keep" : live ? "riah-status--revise" : "");
    liveChip.textContent = st === "listening" ? "Live" : st === "loading" ? "Getting ready" : st === "reconnecting" ? "Reconnecting" : "Waiting";
  }

  function connect() {
    if (es) { try { es.close(); } catch (_) {} es = null; }
    const q = new URLSearchParams();
    if (chosenLang) q.set("lang", chosenLang);
    if (voiceOn) q.set("voice", "1");
    es = new EventSource("/events?" + q.toString());
    es.onopen = () => {
      if (liveChip.textContent === "Connecting" || liveChip.textContent === "Reconnecting") {
        liveChip.textContent = "Connected";
      }
    };
    es.onerror = () => {
      liveChip.className = "riah-status riah-status--revise";
      liveChip.textContent = "Reconnecting";
    };
    es.onmessage = (m) => {
      try { handle(JSON.parse(m.data)); } catch (_) {}
    };
  }

  // ------------------------------------------------------------------ controls
  voiceBtn.addEventListener("click", () => setVoice(!voiceOn));
  langSelect.addEventListener("change", () => {
    chosenLang = langSelect.value;
    prefs.lang = chosenLang;
    savePrefs();
    pocketLang.textContent = langLabel(chosenLang);
    stopAudio();
    render();
    connect();
  });
  $("sizeDown").addEventListener("click", () => {
    prefs.scale = Math.max(0.75, Math.round((prefs.scale - 0.1) * 10) / 10);
    savePrefs(); applyPrefs();
  });
  $("sizeUp").addEventListener("click", () => {
    prefs.scale = Math.min(1.6, Math.round((prefs.scale + 0.1) * 10) / 10);
    savePrefs(); applyPrefs();
  });
  $("showSrcBtn").addEventListener("click", () => {
    prefs.showSrc = !prefs.showSrc;
    savePrefs(); applyPrefs();
  });
  $("speedBtn").addEventListener("click", () => {
    const idx = SPEEDS.indexOf(Number(prefs.speed));
    prefs.speed = SPEEDS[(idx + 1) % SPEEDS.length];
    savePrefs(); applyPrefs();
  });
  $("pocketBtn").addEventListener("click", () => {
    pocketVeil.hidden = false;
    $("pocketBtn").setAttribute("aria-pressed", "true");
    if (!voiceOn) setVoice(true);
  });
  $("pocketExit").addEventListener("click", () => {
    pocketVeil.hidden = true;
    $("pocketBtn").setAttribute("aria-pressed", "false");
  });
  $("tuneBtn").addEventListener("click", () => {
    const open = $("tuneDrawer").hidden;
    $("tuneDrawer").hidden = !open;
    $("tuneBtn").setAttribute("aria-expanded", String(open));
  });
  $("themeSelect").addEventListener("change", (e) => { prefs.theme = e.target.value; savePrefs(); applyPrefs(); });
  $("volRange").addEventListener("input", (e) => { prefs.volume = Number(e.target.value); savePrefs(); applyPrefs(); });
  $("speedRange").addEventListener("input", (e) => { prefs.speed = Number(e.target.value); savePrefs(); applyPrefs(); });
  $("autoScrollChk").addEventListener("change", (e) => { prefs.autoScroll = e.target.checked; savePrefs(); });
  $("wakeChk").addEventListener("change", (e) => { prefs.keepAwake = e.target.checked; savePrefs(); applyPrefs(); });
  $("resetPhoneBtn").addEventListener("click", () => {
    const keepLang = prefs.lang;
    prefs = { ...DEFAULTS, lang: keepLang };
    savePrefs();
    applyPrefs();
  });

  async function boot() {
    applyPrefs();
    requestWake(true);
    try {
      const ls = await fetch("/api/langs").then((r) => r.json());
      if (Array.isArray(ls)) {
        allLangs = ls;
        langMap = Object.fromEntries(ls.map((l) => [l.code, l]));
      }
    } catch (_) {}
    try {
      const snap = await fetch("/api/state").then((r) => r.json());
      handle(snap);
    } catch (_) {
      emptySub.textContent = "Waiting for the church computer…";
    }
    connect();
  }

  boot();
})();
