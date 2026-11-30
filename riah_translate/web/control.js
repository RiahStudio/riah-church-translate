// Operator window: start/stop, languages, input, and how the church screen looks.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  // The bar and column take this much of the church screen (app.py BAR, SIDE) until the operator changes it.
  const area = { bar: 0.28, side: 0.30 };
  const STATUS = {
    stopped: ["", "Stopped"],
    loading: ["riah-status--revise", "Getting ready"],
    listening: ["riah-status--keep", "Live"],
    // Something broke mid-service (the sound input went away): the app is putting itself back together.
    reconnecting: ["riah-status--revise", "Reconnecting"],
    error: ["riah-status--discard", "Problem"],
  };
  let running = false;
  let langs = [];
  let settings = {};
  let state = "stopped";

  async function post(path, body) {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}) });
    const out = await r.json().catch(() => ({}));
    if (!r.ok || out.error) throw new Error(out.error || `HTTP ${r.status}`);
    return out;
  }

  // ------------------------------------------------------------------ status
  function setStatus(s, detail) {
    state = s;
    const [cls, text] = STATUS[s] || STATUS.stopped;
    const chip = $("status");
    chip.className = "riah-status " + cls;
    chip.textContent = text;
    if (detail !== undefined) $("detail").textContent = detail;
    running = s === "loading" || s === "listening" || s === "reconnecting";
    $("startStop").textContent = running ? "Stop" : "Start";
    $("restart").hidden = !(s === "listening" || s === "reconnecting");
    for (const id of ["src", "input", "channel", "swapLangs", "mt", "model", "churchWords"]) $(id).disabled = running;
    if (!running) setLevel(0);
  }

  // Just the level. The app evens out a quiet or loud feed on its own, so there is nothing to fix here.
  function setLevel(rms) {
    const pct = Math.min(100, Math.round(Math.sqrt(Math.max(0, rms) / 0.25) * 100));
    $("meterFill").style.width = pct + "%";
    $("meter").setAttribute("aria-valuenow", String(pct));
  }

  // Pick one channel of a sound board (its own USB input, or one side of a stereo cable).
  let devices = [];
  function fillChannels(keep) {
    const v = $("input").value;
    const d = devices.find((x) => String(x.id) === v) || (v === "" ? devices.find((x) => x.default) : null);
    const n = d ? d.channels : 0;
    const sel = $("channel");
    sel.textContent = "";
    sel.add(new Option(n > 2 ? "Channels 1 and 2 together" : "Both channels together", ""));
    for (let i = 0; i < n; i++)
      sel.add(new Option(n === 2 ? (i ? "Channel 2 (right)" : "Channel 1 (left)") : `Channel ${i + 1}`, String(i)));
    sel.value = keep != null && [...sel.options].some((o) => o.value === String(keep)) ? String(keep) : "";
    $("channelField").hidden = n < 2;
  }
  const MISSING = "missing";     // the saved input, not plugged in right now
  function fillInputs(devs, keepName, keepId) {
    devices = Array.isArray(devs) ? devs.filter((d) => d.id != null) : [];
    const sel = $("input");
    sel.length = 1;                // "Default microphone" stays
    for (const d of devices) sel.add(new Option(d.name + (d.default ? " (default)" : ""), String(d.id)));
    const byName = keepName ? devices.find((d) => d.name === keepName) : null;
    if (byName) sel.value = String(byName.id);
    else if (keepName) {
      sel.add(new Option(keepName + " (not plugged in)", MISSING));
      sel.value = MISSING;
    } else sel.value = keepId != null && devices.some((d) => d.id === keepId) ? String(keepId) : "";
  }
  function chosenInput() {
    const v = $("input").value;
    if (v === MISSING) return { input: null, inputName: settings.inputName || null };
    const d = devices.find((x) => String(x.id) === v);
    return d ? { input: d.id, inputName: d.name } : { input: null, inputName: null };
  }
  let refreshing = false;
  async function refreshInputs() {
    if (running || refreshing) return;
    refreshing = true;
    try {
      const devs = await fetch("/api/devices").then((r) => r.json());
      if (running || !Array.isArray(devs)) return;
      const pick = chosenInput(), channel = chosenChannel();
      const same = devs.length === devices.length && devs.every((d, i) => devices[i] && devices[i].name === d.name &&
                                                                 devices[i].id === d.id);
      if (same) return;            // nothing changed: leave the open list alone
      fillInputs(devs, pick.inputName || ($("input").value === MISSING ? settings.inputName : null), pick.input);
      fillChannels(channel);
    } catch (e) { /* the list stays as it was */ }
    finally { refreshing = false; }
  }

  function chosenChannel() {
    return $("channelField").hidden || $("channel").value === "" ? null : Number($("channel").value);
  }

  function setLag(stats) {
    if (!stats || stats.lag == null) { $("lag").textContent = ""; return; }
    let t = `Words reach the screen ${stats.lag.toFixed(1)} s after they are said`;
    if (stats.mtLag != null) t += `, the translation ${stats.mtLag.toFixed(1)} s.`;
    else t += ".";
    $("lag").textContent = t;
  }

  // ------------------------------------------------------------------ language packs
  // Every language is choosable. Picking one whose pack is missing asks one plain
  // question and, on yes, downloads only that pack. Nothing explains itself.
  let packs = [], packBusy = false;
  async function loadPacks() {
    try { packs = (await post("/api/pack/status")).packs || []; }
    catch (err) { packs = []; }
  }
  function packFor(code) {
    const l = langs.find((x) => x.code === code);
    return l && l.pack ? packs.find((p) => p.id === l.pack) : null;
  }
  function askForPack(sel) {
    const p = packFor(sel.value);
    if (packBusy || !p || p.installed) return true;      // nothing to ask
    if (!confirm("Download this language pack?")) {
      if (sel.dataset.was) sel.value = sel.dataset.was;   // no: back to what was picked
      return false;
    }
    packBusy = true;
    $("packText").textContent = "Downloading…";
    $("packNote").hidden = false;
    post("/api/pack/download", { pack: p.id }).catch((err) => {
      packBusy = false;
      $("packText").textContent = `Download didn't finish. ${err.message}`;
    });
    return false;
  }
  function setPackProgress(ev) {
    const note = $("packNote"), text = $("packText");
    if (ev.state === "downloading") {
      packBusy = true; note.hidden = false;
      text.textContent = `Downloading — ${ev.done_mb} of ${ev.size_mb} MB`;
    } else if (ev.state === "installed") {
      packBusy = false; note.hidden = true;
      loadPacks().then(() => { fillLangs(); keepLangs(); });
    } else if (ev.state === "failed") {
      packBusy = false; note.hidden = false;
      text.textContent = "Download didn't finish. Try again.";
    }
  }
  for (const id of ["tgt", "tgt2"]) {
    const sel = $(id);
    sel.addEventListener("focus", () => { sel.dataset.was = sel.value; });
    sel.addEventListener("change", () => { if (askForPack(sel)) sel.dataset.was = sel.value; });
  }

  function keepLangs() {                    // re-apply what the sound person had picked
    const s = settings.tgts || [];
    if (s[0]) { $("tgt").dataset.was = s[0]; $("tgt").value = s[0]; }
    if (s[1]) { $("tgt2").dataset.was = s[1]; $("tgt2").value = s[1] || ""; }
  }


  // ------------------------------------------------------------------ languages
  function fillLangs() {
    const src = $("src"), tgt = $("tgt"), tgt2 = $("tgt2");
    src.textContent = tgt.textContent = "";
    tgt2.length = 1;
    for (const l of langs) {
      const label = l.native && l.native !== l.name ? `${l.name} · ${l.native}` : l.name;
      const pack = l.pack ? packs.find((p) => p.id === l.pack) : null;
      const mark = pack ? (pack.installed ? "" : " · download") : "";
      if (l.can_listen) src.add(new Option(label + mark, l.code));
      tgt.add(new Option(label + mark, l.code));
      tgt2.add(new Option(label + mark, l.code));
    }
    const tgts = settings.tgts || (settings.tgt ? [settings.tgt] : ["th"]);
    src.value = settings.src || "en";
    tgt.value = tgts[0] || "th";
    tgt2.value = tgts[1] || "";
    tgt.dataset.was = tgt.value;
    tgt2.dataset.was = tgt2.value;
  }

  function chosenTgts() {
    const out = [];
    for (const v of [$("tgt").value, $("tgt2").value]) if (v && v !== $("src").value && !out.includes(v)) out.push(v);
    return out;
  }

  // Translations can change mid-service; the screen follows at once.
  // ---------------------------------------------------------------- spoken translation
  let outputs = [], voices = {}, suggest = {}, voicesAvailable = false;
  const PAIR_MAX = 16;          // channel pairs offered on one interface (1+2 ... 31+32)

  // The output a row points at: "" is the computer's default one, MISSING one that isn't plugged in.
  function outputFor(dev) {
    if (!dev || dev.value === MISSING) return null;
    return dev.value === "" ? outputs.find((o) => o.default) || null
                            : outputs.find((o) => String(o.id) === dev.value) || null;
  }
  function fillOutputs(dev, keepName, keepId) {
    dev.textContent = "";
    dev.add(new Option("Default output", ""));
    for (const o of outputs) dev.add(new Option(o.name + (o.default ? " (default)" : ""), String(o.id)));
    const was = keepName ? outputs.find((o) => o.name === keepName)
                         : (keepId != null ? outputs.find((o) => o.id === keepId) : null);
    if (was) dev.value = String(was.id);
    else if (keepName) {               // kept by name for when it's plugged back in
      dev.add(new Option(keepName + " (not plugged in)", MISSING));
      dev.value = MISSING;
    } else dev.value = "";
    dev.dataset.missing = !was && keepName ? keepName : "";
    dev.title = dev.options[dev.selectedIndex] ? dev.options[dev.selectedIndex].text : "";
  }
  // One interface can carry several languages: each picks a pair of its channels (1+2, 3+4, ...).
  // Shown only for an output with more than two channels. A saved pair stays picked even if the output
  // now reports fewer channels: the app then says so, rather than the voice moving to other speakers.
  function fillPairs(sel, dev, keep, fit) {
    const out = outputFor(dev);
    const n = out ? out.channels : 2;
    let pairs = Math.min(PAIR_MAX, Math.ceil(n / 2));
    keep = Number(keep) >= 1 && Number(keep) <= PAIR_MAX ? Number(keep) : 1;
    if (fit && keep > pairs) keep = 1;
    pairs = Math.max(pairs, keep);
    sel.textContent = "";
    for (let p = 1; p <= pairs; p++)
      sel.add(new Option(2 * p - 1 === n ? `Channel ${n}` : `Channels ${2 * p - 1}+${2 * p}`, String(p)));
    sel.value = String(keep);
    sel.hidden = pairs < 2;
  }

  function voicePlan() {
    const plan = {};
    for (const lang of chosenTgts()) {
      const box = $("vOn-" + lang), dev = $("vDev-" + lang), vx = $("vVoice-" + lang), pair = $("vPair-" + lang);
      if (!box) continue;
      const missing = !!dev && dev.value === MISSING;
      const out = dev && dev.value !== "" && !missing ? outputs.find((o) => String(o.id) === dev.value) : null;
      plan[lang] = { on: box.checked, device: out ? out.id : null,
                     deviceName: out ? out.name : (missing ? dev.dataset.missing || null : null),
                     pair: pair ? Number(pair.value) || 1 : 1,
                     voice: vx && vx.value ? vx.value : null };
    }
    return plan;
  }

  // An output plugged in (or out) since the page opened shows up when the app comes back to the front,
  // or when an output list is opened. The rows keep what they had picked, by name.
  let refreshingOutputs = false;
  async function refreshOutputs() {
    if (!voicesAvailable || refreshingOutputs) return;
    refreshingOutputs = true;
    try {
      const outs = await fetch("/api/outputs").then((r) => r.json());
      if (!Array.isArray(outs)) return;
      const same = outs.length === outputs.length && outs.every((o, i) => outputs[i] && outputs[i].name === o.name &&
                                                                 outputs[i].id === o.id && outputs[i].channels === o.channels);
      if (same) return;
      const open = document.activeElement;
      if (open && open.tagName === "SELECT" && $("voiceRows").contains(open)) {
        // That list may be open right now: rebuilding it under the pointer could turn a click into a
        // different output (the main speakers, say). The new list comes in once it closes.
        open.addEventListener("blur", refreshOutputs, { once: true });
        return;
      }
      const keep = voicePlan();
      const hadRows = outputs.length > 0;
      outputs = outs;
      if (!hadRows || !outputs.length) { renderVoiceRows(keep); return; }   // the panel shows or goes
      for (const [lang, k] of Object.entries(keep)) {
        const dev = $("vDev-" + lang), pair = $("vPair-" + lang);
        fillOutputs(dev, k.deviceName, null);
        fillPairs(pair, dev, k.pair, false);
      }
    } catch (e) { /* the lists stay as they were */ }
    finally { refreshingOutputs = false; }
  }

  function renderVoiceRows(current) {
    const host = $("voiceRows");
    const panelEl = $("voicePanel");
    const tgts = chosenTgts();
    const names = Object.fromEntries((langs || []).map((l) => [l.code, l.name]));
    // What the rows on the page have picked wins over what was saved at the last Start.
    const saved = Object.assign({}, (settings && settings.voice) || {}, current || voicePlan());
    if (!voicesAvailable || !outputs.length) {
      panelEl.hidden = true;
      return;
    }
    panelEl.hidden = false;
    host.innerHTML = "";
    for (const lang of tgts) {
      const s = saved[lang] || {};
      const has = (voices[lang] || []).length > 0;
      const row = document.createElement("div");
      row.className = "pair voice-row";
      const box = document.createElement("input");
      box.type = "checkbox"; box.id = "vOn-" + lang; box.checked = !!s.on && has; box.disabled = !has;
      const boxLab = document.createElement("label");
      boxLab.className = "field";
      boxLab.append(box, document.createTextNode(" " + (names[lang] || lang)));
      const dev = document.createElement("select");
      dev.className = "riah-input"; dev.id = "vDev-" + lang;
      dev.setAttribute("aria-label", "Output for " + (names[lang] || lang));
      fillOutputs(dev, s.deviceName, s.device);
      const pair = document.createElement("select");
      pair.className = "riah-input"; pair.id = "vPair-" + lang;
      pair.setAttribute("aria-label", "Channels for " + (names[lang] || lang));
      fillPairs(pair, dev, s.pair, false);
      dev.addEventListener("change", () => {
        dev.title = dev.options[dev.selectedIndex].text;
        fillPairs(pair, dev, Number(pair.value), true);
      });
      dev.addEventListener("pointerdown", refreshOutputs);
      const outCell = document.createElement("div");
      outCell.className = "voice-out";
      outCell.append(dev, pair);
      const vx = document.createElement("select");
      vx.className = "riah-input"; vx.id = "vVoice-" + lang;
      if (!has) vx.add(new Option("No voice installed", ""));
      // The list arrives best first (Premium, then Enhanced, then the compact ones). The label says
      // which is which, because "(Premium)" is the difference between a person and a machine.
      for (const v of voices[lang] || []) vx.add(new Option(v, v));
      if (s.voice) vx.value = s.voice;
      if (has && (suggest[lang] || []).length) {
        vx.title = "More voices sound better: " + suggest[lang].slice(0, 6).join(", ")
          + ". Download them in System Settings → Accessibility → Spoken Content → System Voice → Manage Voices.";
      }
      const test = document.createElement("button");
      test.type = "button"; test.className = "riah-button"; test.textContent = "Test";
      test.addEventListener("click", async () => {
        if (dev.value === MISSING) {
          $("voiceNote").textContent = "That output isn't plugged in.";
          return;
        }
        try {
          const out = dev.value === "" ? null : outputFor(dev);   // found by name: numbers shift
          const r = await post("/api/voice-test", { lang, voice: vx.value || null,
            device: out ? out.id : null, deviceName: out ? out.name : null, pair: Number(pair.value) || 1 });
          $("voiceNote").textContent = r.ok ? "That was " + (names[lang] || lang) + " out of that output."
                                            : (r.error || "Nothing came out.");
        } catch (e) { $("voiceNote").textContent = e.message; }
      });
      row.append(boxLab, outCell, vx, test);
      host.append(row);
      if (!has) {
        const miss = document.createElement("p");
        miss.className = "hint";
        miss.textContent = "This Mac has no " + (names[lang] || lang) + " voice installed yet " +
          "(System Settings → Accessibility → Spoken Content → System Voice → Manage Voices). Lines stay on the screen only.";
        host.append(miss);
      }
    }
    $("voiceNote").textContent = tgts.length ? "" : "Pick a translation language first.";
    // A list of compact voices is what makes this sound like a machine. Say what else the Mac can
    // download — free, already supported, no new engine — instead of leaving it to a tooltip.
    const better = [];
    for (const l of tgts) for (const v of (suggest[l] || [])) if (!better.includes(v)) better.push(v);
    $("voiceSuggest").textContent = better.length
      ? "This Mac can sound much less like a machine: " + better.slice(0, 6).join(", ")
        + (better.length > 6 ? " and more" : "") + ". System Settings → Accessibility → Spoken Content → System Voice → Manage Voices."
      : "";
  }

  // The natural-voice pack: offered only when this build carries the voice engines and the model
  // files are not on this computer yet. One press, one download, then the voice list is refreshed.
  async function refreshVoices() {
    const vox = await fetch("/api/voices").then((r) => r.json()).catch(() => null);
    if (!vox) return;
    voices = vox.voices || {};
    suggest = vox.suggest || {};
    voicesAvailable = !!vox.available;
    renderVoiceRows();
  }
  let packTimer = null;
  async function showVoicePack() {
    const st = await fetch("/api/voice-pack").then((r) => r.json()).catch(() => null);
    const box = $("voicePack");
    if (!st) { box.hidden = true; return; }
    const p = st.progress || {};
    const busy = p.state === "downloading";
    box.hidden = !(st.offer || busy || p.state === "done" || p.state === "failed");
    $("voicePackGo").hidden = !st.offer || busy;
    $("voicePackGo").textContent = p.state === "failed" ? "Try the voice download again"
      : `Get natural voices (about ${st.missingMB} MB, once)`;
    let note = p.detail || "Voices that sound like a person instead of a machine. Free, and they work with no internet once downloaded.";
    if (busy && p.total) note += ` ${Math.floor((100 * p.done) / p.total)}%`;
    $("voicePackNote").textContent = note;
    clearTimeout(packTimer);
    if (busy) packTimer = setTimeout(showVoicePack, 1000);
    else if (p.state === "done") refreshVoices();
  }
  $("voicePackGo").addEventListener("click", async () => {
    try { await post("/api/voice-pack"); } catch (e) { $("voicePackNote").textContent = e.message; }
    showVoicePack();
  });

  async function sendTgts() {
    const src = $("src").value;
    if ($("tgt").value === src && !$("tgt2").value)
      $("detail").textContent = "That's the spoken language, so only the spoken words will show.";
    try { await post("/api/langs", { src, tgts: chosenTgts() }); } catch (e) { showNote(e); }
    renderVoiceRows();
  }
  $("src").addEventListener("change", sendTgts);
  $("tgt").addEventListener("change", sendTgts);
  $("tgt2").addEventListener("change", sendTgts);

  function modelFor(choice, src) {
    if (!choice) return null;
    if (choice === "fast") return src === "en" ? "base.en" : "small";
    return src === "en" ? "small.en" : "large-v3-turbo";
  }

  function choiceFor(model) {
    if (!model) return "";
    return /^(base|small)$|^base\.en$/.test(model) ? "fast" : "accurate";
  }

  // ------------------------------------------------------------------ preview
  // Whole screen: the page fills the miniature. Bar or column: it sits where its window goes.
  let previewLayout = "full";
  let arranging = false;     // the church screen's bar or column shows its move-and-resize frame
  function fitPreview() {
    const box = $("preview"), frame = $("previewFrame");
    const k = box.clientWidth / 1920;
    let w = 1920, h = 1080, x = 0, y = 0;
    if (previewLayout === "bar") { h = Math.round(1080 * area.bar); y = 1080 - h; }
    if (previewLayout === "side") { w = Math.round(1920 * area.side); x = 1920 - w; }
    frame.style.width = w + "px";
    frame.style.height = h + "px";
    frame.style.transform = `translate(${x * k}px, ${y * k}px) scale(${k})`;
  }
  function setPreviewLayout(l) {
    if (l === previewLayout) return;
    previewLayout = l;
    showArea();
    $("preview").dataset.layout = l;
    $("previewFrame").src = l === "full" ? "/screen" : `/screen?layout=${l}`;
    fitPreview();
  }
  new ResizeObserver(fitPreview).observe($("preview"));

  // How much of the screen the bar (height) or column (width) takes: one slider, for whichever is chosen.
  function showArea() {
    const l = previewLayout;
    $("areaField").hidden = l === "full";
    $("arrangeField").hidden = l === "full";
    if (l === "full") return;
    $("areaName").textContent = l === "bar" ? "Bar height" : "Column width";
    $("area").value = area[l];
    $("areaOut").textContent = Math.round(area[l] * 100) + "%";
  }
  $("area").addEventListener("input", (e) => {
    area[previewLayout] = Number(e.target.value);
    $("areaOut").textContent = Math.round(area[previewLayout] * 100) + "%";
    fitPreview();
  });
  // The church-screen window is rebuilt at the new size, so send it once the slider is let go.
  $("area").addEventListener("change", (e) => {
    sendDisplay({ [previewLayout === "bar" ? "barSize" : "sideSize"]: Number(e.target.value) });
  });

  // ------------------------------------------------------------------ display
  function showDisplay(d) {
    if (!d) return;
    if (d.fontScale != null) { $("fontScale").value = d.fontScale; $("sizeOut").textContent = Math.round(d.fontScale * 100) + "%"; }
    if (d.visibleRows != null) $("visibleRows").value = String(d.visibleRows);
    for (const k of ["swap", "labels", "wakeLock", "showSrc"]) if (d[k] != null) $(k).checked = !!d[k];
    if (d.barSize != null) area.bar = Number(d.barSize);
    if (d.sideSize != null) area.side = Number(d.sideSize);
    if (d.layout) { $("layout").value = d.layout; setPreviewLayout(d.layout); }
    if (d.barSize != null || d.sideSize != null) { showArea(); fitPreview(); }
    if (d.arrange != null) {
      arranging = !!d.arrange;
      $("arrange").textContent = arranging ? "Done" : "Move or resize on the church screen";
      $("arrange").setAttribute("aria-pressed", String(arranging));
    }
    if (d.hidden != null) {
      $("hide").textContent = d.hidden ? "Show subtitles" : "Hide subtitles";
      $("hide").setAttribute("aria-pressed", String(!!d.hidden));
      $("hiddenChip").hidden = !d.hidden;   // stays in view so a song's "Hide" isn't forgotten
    }
  }

  // Changes made close together go out as one, so a quick slider drag can't swallow a checkbox.
  let sendTimer = 0;
  let pending = {};
  function sendDisplay(patch, delay = 0) {
    Object.assign(pending, patch);
    clearTimeout(sendTimer);
    sendTimer = setTimeout(() => {
      const out = pending;
      pending = {};
      post("/api/display", out).catch(showNote);
    }, delay);
  }

  $("fontScale").addEventListener("input", (e) => {
    const v = Number(e.target.value);
    $("sizeOut").textContent = Math.round(v * 100) + "%";
    sendDisplay({ fontScale: v }, 60);
  });
  $("visibleRows").addEventListener("change", (e) => sendDisplay({ visibleRows: Number(e.target.value) }));
  $("layout").addEventListener("change", (e) => sendDisplay({ layout: e.target.value, arrange: false }));
  // Move or resize the bar or column with the mouse, right on the church screen (screen.js).
  $("arrange").addEventListener("click", () => sendDisplay({ arrange: !arranging }));
  for (const k of ["swap", "labels", "wakeLock", "showSrc"]) {
    $(k).addEventListener("change", (e) => sendDisplay({ [k]: e.target.checked }));
  }
  $("clear").addEventListener("click", () => post("/api/clear").catch(showNote));
  $("openTranscripts").addEventListener("click", () => post("/api/open-transcripts").catch(showNote));

  // Problem report: the person sends it (Captain, 2026-11-27). It shows exactly what goes, then one
  // press sends it, from every build (no key). A send that doesn't go through saves the same text
  // as a file to email or message. Its messages stay in this box: the status up top is for the
  // service.
  const NOT_SENT = "It couldn't be sent from here, so it's saved instead. ";
  let canSend = false;
  function say(text) { $("problemResult").textContent = text; }
  function showProblemBox(open) {
    $("problemBox").hidden = !open;
    $("problemOpen").hidden = open;
    $("problemOpen").setAttribute("aria-expanded", String(open));
  }
  $("problemOpen").addEventListener("click", async () => {
    say("");
    $("problemFile").hidden = true;
    $("problemSend").disabled = false;
    try {
      const r = await fetch("/api/problem-report").then((x) => {
        if (!x.ok) throw new Error(`HTTP ${x.status}`);
        return x.json();
      });
      canSend = !!r.canSend;
      $("problemText").textContent = r.text || "";
      $("problemSend").textContent = canSend ? "Send to Riah Studio" : "Save as a file";
      $("problemLead").textContent = (canSend ? "This is everything the report holds." :
        "This copy of the app can't send it by itself, so it saves this as a file for you to email or " +
        "message to Riah Studio.") + " Nothing else goes: no sound, no words from the service, no notes, nothing typed.";
      showProblemBox(true);
      $("problemText").focus();
    } catch (e) {
      showProblemBox(true);
      say(plain(e.message));
    }
  });
  $("problemCancel").addEventListener("click", () => { showProblemBox(false); $("problemOpen").focus(); });
  $("problemCopy").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText($("problemText").textContent);
      say("Copied. Paste it into an email or a message to Riah Studio.");
    } catch (e) {
      const range = document.createRange();          // no clipboard here: select it for the person
      range.selectNodeContents($("problemText"));
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
      say(`Selected. Press ${/Mac/i.test(navigator.userAgent) ? "⌘C" : "Ctrl+C"} to copy it.`);
    }
  });
  $("problemSend").addEventListener("click", async () => {
    const btn = $("problemSend");
    btn.disabled = true;
    say(canSend ? "Sending…" : "Saving…");
    try {
      const r = await post("/api/problem-report");
      if (r.text) $("problemText").textContent = r.text;
      const lead = r.why === "failed" ? NOT_SENT : "";
      if (r.sent) {
        say("Sent to Riah Studio. Thank you.");
        $("problemCancel").focus();                 // Send is done with; keep the keyboard in the box
      } else if (r.saved) {
        say(`${lead}It's in your ${r.folder} folder as “${r.file}”. Email or message that file to Riah Studio.`);
        $("problemFile").hidden = false;
        $("problemFile").focus();
      } else {
        say((lead ? "It couldn't be sent or saved from here. " : "It couldn't be saved as a file. ") +
          "Press Copy and paste it into an email or a message to Riah Studio.");
        btn.disabled = false;
      }
    } catch (e) {
      const m = plain(e.message);
      say(m.startsWith("Can't reach") ? m :
        "It couldn't be sent or saved. Press Copy and paste it into an email or a message to Riah Studio.");
      btn.disabled = false;
    }
  });
  $("problemFile").addEventListener("click", () => post("/api/show-problem-file").catch((e) => say(plain(e.message))));
  $("hide").addEventListener("click", () => {
    sendDisplay({ hidden: $("hide").getAttribute("aria-pressed") !== "true" });
  });

  // ------------------------------------------------------------------ actions
  // Plain words for the problems an operator can actually fix.
  function plain(msg) {
    const m = String(msg || "");
    if (/Failed to fetch|NetworkError|Load failed/i.test(m))
      return "Can't reach Riah Church Translate. Is the app still open?";
    if (/^HTTP \d+$/.test(m) || /^(forbidden|bad json|bad length|too large)$/.test(m))
      return "Something went wrong. Close the app and open it again.";
    return m;
  }

  function showError(e) {
    setStatus("error", plain(e && e.message ? e.message : e));
  }
  // Any other button that didn't work: say so, and leave the service exactly as it is.
  function showNote(e) {
    $("detail").textContent = plain(e && e.message ? e.message : e);
  }

  let busyUntil = 0;
  $("startStop").addEventListener("click", async () => {
    const btn = $("startStop");
    if (Date.now() < busyUntil) return;     // a quick double-click is one press
    busyUntil = Date.now() + 1500;
    btn.disabled = true;
    try {
      if (running) {
        try { await post("/api/stop"); } catch (e) { showNote(e); }
      } else {
        const src = $("src").value;
        const pick = chosenInput();
        settings.input = pick.input;
        settings.inputName = pick.inputName;
        settings.voice = voicePlan();
        await post("/api/start", {
          src, tgts: chosenTgts(), input: pick.input, inputName: pick.inputName,
          channel: chosenChannel(),
          mt: $("mt").value, model: modelFor($("model").value, src), churchWords: $("churchWords").checked,
          voice: settings.voice,
        });
      }
    } catch (e) { showError(e); }
    btn.disabled = false;
  });

  // Restart: for the sound person. A new sound input and a fresh hearing in about a second; the
  // church screen keeps what it shows.
  let restartUntil = 0;
  $("restart").addEventListener("click", async () => {
    if (Date.now() < restartUntil) return;
    restartUntil = Date.now() + 1000;
    try { await post("/api/restart"); } catch (e) { showNote(e); }
  });

  $("swapLangs").addEventListener("click", () => {
    const s = $("src"), t = $("tgt");
    const a = s.value, b = t.value;
    if (![...s.options].some((o) => o.value === b)) {
      $("detail").textContent = "The app can't listen to that language yet, so the two can't swap.";
      return;
    }
    s.value = b; t.value = a;
    if ($("tgt2").value === b) $("tgt2").value = "";
    sendTgts();
  });

  $("openScreen").addEventListener("click", async () => {
    try {
      const r = await post("/api/open-screen");
      if (r.opened === "browser")
        window.open(r.layout && r.layout !== "full" ? `/screen?layout=${r.layout}` : "/screen", "riah-church-screen");
    } catch (e) { showNote(e); }
  });

  $("saveHints").addEventListener("click", async () => {
    try {
      await post("/api/glossary", { hints: $("hints").value });
      $("hintsSaved").textContent = running ? "Saved. Used from the next Start." : "Saved.";
    } catch (e) { showNote(e); }
  });

  // ------------------------------------------------------------------ sermon notes
  // The file goes to the app on this computer, which keeps only the names and Bible passages in it.
  const NOTES_MAX = 25 * 1024 * 1024;
  function plural(n, one) { return `${n} ${one}${n === 1 ? "" : "s"}`; }
  function showNotes(n) {
    $("notesInfo").textContent = n
      ? `Using ${n.name}: ${plural(n.names, "name")}, ${plural(n.refs, "Bible passage")}.` : "";
    $("removeNotes").hidden = !n;
  }
  function asBase64(file) {
    return new Promise((ok, no) => {
      const r = new FileReader();
      r.onload = () => ok(String(r.result).split(",", 2)[1] || "");
      r.onerror = () => no(new Error("Couldn't open that file."));
      r.readAsDataURL(file);
    });
  }
  $("notesFile").addEventListener("change", async (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = "";
    if (!file) return;
    if (file.size > NOTES_MAX) {
      $("notesInfo").textContent = "That file is too big for sermon notes (over 25 MB). Try saving just the notes as a Word file or PDF.";
      return;
    }
    $("notesInfo").textContent = "Reading the notes…";
    try {
      showNotes((await post("/api/notes", { name: file.name, data: await asBase64(file) })).notes);
    } catch (err) { $("notesInfo").textContent = plain(err.message); }
  });
  $("removeNotes").addEventListener("click", async () => {
    try { showNotes((await post("/api/notes", { clear: true })).notes); } catch (err) { showNote(err); }
  });

  // ------------------------------------------------------------------ live feed
  function handle(ev) {
    switch (ev.type) {
      case "snapshot":
        setStatus(ev.status.state, ev.status.detail);
        showDisplay(ev.display);
        setLag(ev.stats);
        break;
      case "status": setStatus(ev.state, ev.detail); break;
      case "level": setLevel(ev.level); break;
      case "display": showDisplay(ev.display); break;
      case "line": if (ev.lag != null) setLag({ lag: ev.lag, mtLag: lastMt }); break;
      case "translation": if (ev.lag != null) { lastMt = ev.lag; } break;
      case "pack": setPackProgress(ev); break;
    }
  }
  let lastMt = null;

  function connect() {
    const es = new EventSource("/events");
    es.onmessage = (m) => { try { handle(JSON.parse(m.data)); } catch (e) { console.warn(e); } };
    es.onerror = () => { if (state !== "error") $("detail").textContent = "Reconnecting to the app…"; };
  }

  // A newer dated version is out: a quiet line with one click to the download page. The app asks GitHub once,
  // in the background, a few seconds after it opens, so look again shortly after boot.
  let updateDismissed = false;
  let updateUrl = "https://riahstudio.com/churchtranslate/";
  function showUpdate(u) {
    const note = $("updateNote");
    if (!u || !u.version || updateDismissed) { note.hidden = true; return; }
    if (u.url) updateUrl = u.url;
    $("updateText").textContent = `A newer version (${u.version}) is out.`;
    note.hidden = false;
  }
  function watchForUpdate() {
    for (const secs of [6, 30]) {
      setTimeout(() => {
        if (updateDismissed) return;
        fetch("/api/state").then((r) => r.json()).then((st) => showUpdate(st.update)).catch(() => {});
      }, secs * 1000);
    }
    $("updateGo").addEventListener("click", () => {
      post("/api/open-update").catch(() => {
        $("updateText").textContent = `Couldn't open the browser. The new version is at ${updateUrl}`;
      });
    });
    $("updateLater").addEventListener("click", () => { updateDismissed = true; $("updateNote").hidden = true; });
  }

  async function boot() {
    const [st, ls, devs, outs, vox, pk] = await Promise.all([
      fetch("/api/state").then((r) => r.json()),
      fetch("/api/langs").then((r) => r.json()),
      fetch("/api/devices").then((r) => r.json()).catch(() => []),
      fetch("/api/outputs").then((r) => r.json()).catch(() => []),
      fetch("/api/voices").then((r) => r.json()).catch(() => ({ available: false, voices: {} })),
      post("/api/pack/status").then((r) => r.packs || []).catch(() => []),
    ]);
    settings = st.settings || {};
    langs = ls;
    packs = pk;
    fillLangs();
    outputs = Array.isArray(outs) ? outs : [];
    voices = (vox && vox.voices) || {};
    suggest = (vox && vox.suggest) || {};
    voicesAvailable = !!(vox && vox.available);
    fillInputs(devs, settings.inputName, settings.input);
    fillChannels(settings.channel);
    $("input").addEventListener("change", () => fillChannels(null));
    $("input").addEventListener("pointerdown", refreshInputs);
    $("input").addEventListener("focus", refreshInputs);
    window.addEventListener("focus", refreshInputs);   // back to the app after plugging something in
    window.addEventListener("focus", refreshOutputs);
    $("mt").value = settings.mt || "nllb";
    $("model").value = choiceFor(settings.model);
    $("churchWords").checked = settings.churchWords !== false;
    $("hints").value = (st.glossary && st.glossary.hints) || "";
    showNotes(st.notes);
    showDisplay(st.display);
    setStatus(st.status.state, st.status.detail);
    setLag(st.stats);
    $("version").textContent = `Riah Church Translate ${st.version}`;
    showUpdate(st.update);
    watchForUpdate();
    if (st.lanUrl) $("lanNote").textContent = `Another computer can show the screen at ${st.lanUrl}`;
    fitPreview();
    renderVoiceRows();
    showVoicePack();
    connect();
  }

  boot().catch(showError);
})();
