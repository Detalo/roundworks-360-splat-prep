/* Roundworks – browser UI
   - plain JavaScript, no framework or build step
   - talks to the local Python server (server.py) via JSON
   - state: one `state` object, options persisted in localStorage */
"use strict";

const W = 2048, H = 1024;
const $ = (id) => document.getElementById(id);
const LS = "osv2splat:v1";

const state = {
  status: null,
  info: null,          // probe result
  tool: "paint",
  brush: 48,
  t: 0,
  job: null,           // { id, since }
  jobState: null,
  plan: null,
  log: [],
  dirtyMask: false,
};

/* ---------------------------------------------------------------- api */
// - api(): GET without body, POST with JSON; throws the server's error text
// - toast(): short message at the bottom
async function api(path, body) {
  const opt = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const r = await fetch(path, opt);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `${r.status} ${r.statusText}`);
  return data;
}

function toast(msg) {
  const t = $("toast");
  t.textContent = msg;
  t.setAttribute("data-show", "");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.removeAttribute("data-show"), 2600);
}

/* ---------------------------------------------------------------- time */
// - times shown as m:ss.s, typed as seconds or m:ss
// - fmtDuration(): rough remaining time
function fmtTime(s, dec = 1) {
  if (s == null || isNaN(s)) return "–";
  const m = Math.floor(s / 60);
  const r = s - m * 60;
  return `${m}:${r.toFixed(dec).padStart(dec ? 3 + dec : 2, "0")}`;
}
function parseTime(v) {
  v = String(v || "").trim();
  if (!v) return null;
  if (v.includes(":")) {
    const [m, s] = v.split(":");
    return Number(m) * 60 + Number(s || 0);
  }
  const n = Number(v.replace(",", "."));
  return isNaN(n) ? NaN : n;
}
function fmtDuration(sec) {
  if (!isFinite(sec) || sec < 0) return "";
  if (sec < 60) return `${Math.max(1, Math.round(sec))} s`;
  const m = Math.round(sec / 60);
  if (m < 60) return `${m} min`;
  return `${Math.floor(m / 60)} h ${m % 60} min`;
}
const nf = new Intl.NumberFormat("en-US");

/* ---------------------------------------------------------------- persistence */
// - last file, project and options in localStorage
// - mask stored per recording path
function saveLocal() {
  const o = readOptions();
  const keep = {
    path: $("osv-path").value, project: $("project").value, options: o,
  };
  try { localStorage.setItem(LS, JSON.stringify(keep)); } catch (_) { /* quota */ }
}
function saveMaskLocal() {
  const p = $("osv-path").value;
  if (!p) return;
  try { localStorage.setItem(LS + ":mask:" + p, maskCanvas.toDataURL("image/png")); } catch (_) { /* quota */ }
}
function loadLocal() {
  try { return JSON.parse(localStorage.getItem(LS) || "{}"); } catch (_) { return {}; }
}

/* ---------------------------------------------------------------- options */
// - readOptions(): form -> options sent to the server
// - applyOptions(): saved options -> form
function segValue(id) {
  const b = $(id).querySelector("[aria-checked=true]");
  return b ? b.dataset.value : null;
}
function setSeg(group, value) {
  group.querySelectorAll("[role=radio]").forEach((b) => {
    const on = (b.dataset.value || b.dataset.tool) === value;
    b.setAttribute("aria-checked", on ? "true" : "false");
  });
}
function readOptions() {
  const stages = [...document.querySelectorAll("input[name=stage]:checked")].map((c) => c.value);
  return {
    fps: Number($("fps").value) || 1,
    candidates: Number($("candidates").value) || 1,
    frame_source: $("frame-source").value,
    start: parseTime($("start").value),
    end: parseTime($("end").value),
    colour: $("colour").value,
    lut: $("colour").value === "custom" ? $("lut").value.trim() : "",
    preset: segValue("preset") || "standard",
    lenses: segValue("lenses") || "both",
    size: Number($("size").value),
    min_keep: 1 - (Number($("min-keep").value) || 0) / 100,
    mapper: $("mapper").value,
    matcher: $("matcher").value,
    trainer: $("trainer").value,
    steps: Number($("steps").value) || 30000,
    colmap_device: $("colmap-device").value,
    max_res: Number($("max-res").value) || 0,
    match_exposure: $("match-exposure").checked,
    match_lenses: $("match-lenses").checked,
    pose_check: $("pose-check").checked,
    stages,
  };
}
function applyOptions(o) {
  if (!o) return;
  if (o.fps) $("fps").value = o.fps;
  if (o.candidates) $("candidates").value = o.candidates;
  if (o.frame_source) $("frame-source").value = o.frame_source;
  $("start").value = o.start != null ? fmtTime(o.start) : "";
  $("end").value = o.end != null ? fmtTime(o.end) : "";
  $("lut").value = o.lut || "";
  // options saved before the colour choice existed: a LUT path meant "own LUT", none meant flat D-Log M
  $("colour").value = o.colour || (o.lut ? "custom" : "dji");
  $("lut-row").hidden = $("colour").value !== "custom";
  if (o.preset) setSeg($("preset"), o.preset);
  if (o.lenses) setSeg($("lenses"), o.lenses);
  if (o.size) $("size").value = String(o.size);
  if (o.min_keep != null) $("min-keep").value = Math.round((1 - o.min_keep) * 100);
  if (o.mapper) $("mapper").value = o.mapper;
  if (o.matcher) $("matcher").value = o.matcher;
  if (o.trainer) $("trainer").value = o.trainer;
  if (o.steps) $("steps").value = o.steps;
  if (o.match_exposure != null) $("match-exposure").checked = o.match_exposure;
  if (o.colmap_device) $("colmap-device").value = o.colmap_device;
  if (o.max_res != null) $("max-res").value = String(o.max_res);
  if (o.match_lenses != null) $("match-lenses").checked = o.match_lenses;
  if (o.pose_check != null) $("pose-check").checked = o.pose_check;
  if (o.stages) document.querySelectorAll("input[name=stage]").forEach((c) => { c.checked = o.stages.includes(c.value); });
}

/* ---------------------------------------------------------------- mask */
// - offscreen canvas holds the mask: alpha = ignored area
// - visible canvas shows it hatched with a red rim
// - the canvas wraps at ±180°, so strokes are stamped three times
const maskCanvas = document.createElement("canvas");   // alpha = ignored area
maskCanvas.width = W; maskCanvas.height = H;
const mctx = maskCanvas.getContext("2d");
const view = $("mask-view");
const vctx = view.getContext("2d");
let hatch = null;

function makeHatch() {
  const c = document.createElement("canvas");
  c.width = c.height = 16;
  const x = c.getContext("2d");
  x.fillStyle = "rgba(28,29,31,0.42)";
  x.fillRect(0, 0, 16, 16);
  x.strokeStyle = "rgba(28,29,31,0.9)";
  x.lineWidth = 3;
  x.beginPath();
  for (let i = -16; i <= 32; i += 8) { x.moveTo(i, 16); x.lineTo(i + 16, 0); }
  x.stroke();
  return vctx.createPattern(c, "repeat");
}
const rimCanvas = document.createElement("canvas");
rimCanvas.width = W; rimCanvas.height = H;
const rctx = rimCanvas.getContext("2d");
function drawMaskView() {
  hatch = hatch || makeHatch();
  // red boundary: the mask grown by 3px, minus the mask itself
  rctx.clearRect(0, 0, W, H);
  rctx.globalCompositeOperation = "source-over";
  for (const [dx, dy] of [[-3, 0], [3, 0], [0, -3], [0, 3], [-2, -2], [2, 2], [-2, 2], [2, -2]]) rctx.drawImage(maskCanvas, dx, dy);
  rctx.globalCompositeOperation = "source-in";
  rctx.fillStyle = "#c8372d";
  rctx.fillRect(0, 0, W, H);
  rctx.globalCompositeOperation = "destination-out";
  rctx.drawImage(maskCanvas, 0, 0);
  // hatched interior
  vctx.clearRect(0, 0, W, H);
  vctx.globalCompositeOperation = "source-over";
  vctx.drawImage(maskCanvas, 0, 0);
  vctx.globalCompositeOperation = "source-in";
  vctx.fillStyle = hatch;
  vctx.fillRect(0, 0, W, H);
  vctx.globalCompositeOperation = "source-over";
  vctx.drawImage(rimCanvas, 0, 0);
}
function maskFraction() {
  const d = mctx.getImageData(0, 0, W, H).data;
  let n = 0;
  // sample every 4th pixel in each direction; weight rows by cos(latitude) for true sphere area
  let tot = 0;
  for (let y = 2; y < H; y += 4) {
    const w = Math.cos(((y + 0.5) / H - 0.5) * Math.PI);
    for (let x = 2; x < W; x += 4) {
      tot += w;
      if (d[(y * W + x) * 4 + 3] > 127) n += w;
    }
  }
  return n / tot;
}
function stamp(x, y, r, erase) {
  mctx.globalCompositeOperation = erase ? "destination-out" : "source-over";
  mctx.fillStyle = "#000";
  for (const dx of [0, -W, W]) {
    mctx.beginPath();
    mctx.arc(x + dx, y, r, 0, Math.PI * 2);
    mctx.fill();
  }
  mctx.globalCompositeOperation = "source-over";
}
function strokeTo(a, b, r, erase) {
  const d = Math.hypot(b.x - a.x, b.y - a.y);
  const steps = Math.max(1, Math.ceil(d / (r * 0.35)));
  for (let i = 1; i <= steps; i++) {
    stamp(a.x + ((b.x - a.x) * i) / steps, a.y + ((b.y - a.y) * i) / steps, r, erase);
  }
}
function maskBelow(deg) {
  // latitude < -deg  ->  y > H * (90 + deg) / 180
  const y0 = Math.round((H * (90 + deg)) / 180);
  mctx.fillStyle = "#000";
  mctx.fillRect(0, y0, W, H - y0);
  maskChanged(true);
}
function maskDataURL() {
  const d = mctx.getImageData(0, 0, W, H).data;
  for (let i = 3; i < d.length; i += 4) if (d[i] > 127) return maskCanvas.toDataURL("image/png");
  return null;
}
let planTimer = null;
function maskChanged(commit) {
  drawMaskView();
  if (commit) {
    saveMaskLocal();
    schedulePlan();
  }
}

/* pointer painting */
const print = $("print");
const cursor = $("cursor");
let painting = null;
function toImage(ev) {
  const r = print.getBoundingClientRect();
  return { x: ((ev.clientX - r.left) / r.width) * W, y: ((ev.clientY - r.top) / r.height) * H, scale: r.width / W };
}
print.addEventListener("pointerdown", (ev) => {
  if (!state.info || state.tool === "look" || ev.button !== 0) return;
  print.setPointerCapture(ev.pointerId);
  const p = toImage(ev);
  painting = { last: p, erase: state.tool === "erase" || ev.altKey };
  stamp(p.x, p.y, state.brush, painting.erase);
  drawMaskView();
});
print.addEventListener("pointermove", (ev) => {
  const p = toImage(ev);
  if (state.info && state.tool !== "look") {
    const r = print.getBoundingClientRect();
    cursor.style.display = "block";
    cursor.style.left = `${ev.clientX - r.left}px`;
    cursor.style.top = `${ev.clientY - r.top}px`;
    const d = state.brush * 2 * p.scale;
    cursor.style.width = cursor.style.height = `${d}px`;
  }
  if (!painting) return;
  strokeTo(painting.last, p, state.brush, painting.erase);
  painting.last = p;
  drawMaskView();
});
function endPaint() {
  if (!painting) return;
  painting = null;
  maskChanged(true);
}
print.addEventListener("pointerup", endPaint);
print.addEventListener("pointercancel", endPaint);
print.addEventListener("pointerleave", () => { cursor.style.display = "none"; });

/* ---------------------------------------------------------------- overlay */
// - SVG on top of the picture: grid, view outlines, unused lens
function svgEl(tag, attrs) {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  return e;
}
function drawOverlay() {
  const svg = $("overlay");
  svg.replaceChildren();
  if ($("show-grid").checked) {
    for (let lon = -180; lon <= 180; lon += 30) {
      const x = ((lon + 180) / 360) * W;
      svg.append(svgEl("line", { x1: x, y1: 0, x2: x, y2: H, class: lon === 0 ? "grid eq" : "grid" }));
    }
    for (let lat = -60; lat <= 60; lat += 30) {
      const y = ((90 - lat) / 180) * H;
      svg.append(svgEl("line", { x1: 0, y1: y, x2: W, y2: y, class: lat === 0 ? "grid eq" : "grid" }));
      const t = svgEl("text", { x: 8, y: y - 6, class: "gridlabel" });
      t.textContent = `${lat > 0 ? "+" : ""}${lat}°`;
      svg.append(t);
    }
  }
  // dim the half of the sphere whose lens is not used (front lens = middle of the preview)
  const lensChoice = segValue("lenses") || "both";
  if (state.info && lensChoice !== "both") {
    const rects = lensChoice === "front" ? [[0, W / 4], [3 * W / 4, W / 4]] : [[W / 4, W / 2]];
    for (const [x, w] of rects) svg.append(svgEl("rect", { x, y: 0, width: w, height: H, class: "unused-lens" }));
  }
  if (!$("show-views").checked || !state.plan) return;
  const used = state.plan.views.filter((v) => v.used);
  const unused = state.plan.views.filter((v) => !v.used);
  for (const v of [...unused, ...used]) {
    // unwrap across the ±180° seam, then draw at three horizontal offsets
    const pts = [];
    let px = null;
    for (const [x0, y] of v.points) {
      let x = x0;
      if (px !== null) { while (x - px > W / 2) x -= W; while (px - x > W / 2) x += W; }
      pts.push([x, y]); px = x;
    }
    const cx = pts.reduce((s, p) => s + p[0], 0) / pts.length;
    const cy = pts.reduce((s, p) => s + p[1], 0) / pts.length;
    for (const off of [-W, 0, W]) {
      const d = pts.map((p) => `${(p[0] + off).toFixed(1)},${p[1].toFixed(1)}`).join(" ");
      svg.append(svgEl("polygon", { points: d, class: v.used ? "strip" : "strip unused", "data-view": v.name }));
      const lx = cx + off;
      if (lx > 20 && lx < W - 20) {
        const t = svgEl("text", { x: lx, y: cy, "text-anchor": "middle", "dominant-baseline": "middle", class: v.used ? "label" : "label unused", "data-view": v.name });
        t.textContent = v.used ? v.name.replace("_", " ") : `${v.name.replace("_", " ")} skipped`;
        svg.append(t);
      }
    }
  }
}

/* ---------------------------------------------------------------- plan */
// - asks the server which views survive the mask and how many images a run makes
// - debounced: runs shortly after the last change
function schedulePlan() {
  clearTimeout(planTimer);
  planTimer = setTimeout(refreshPlan, 180);
}
async function refreshPlan() {
  if (!state.info) return updateStrip();
  const o = readOptions();
  try {
    state.plan = await api("/api/plan", {
      path: state.info.path, preset: o.preset, lenses: o.lenses, fps: o.fps, start: o.start, end: o.end,
      frame_source: o.frame_source, candidates: o.candidates,
      min_keep: o.min_keep, mask: maskDataURL(),
    });
  } catch (e) {
    state.plan = null;
    toast(e.message);
  }
  drawOverlay();
  renderViewList();
  updateStrip();
  updateNotes();
  updateRunButton();
}
function isolate(name) {
  const svg = $("overlay");
  svg.classList.toggle("isolate", !!name);
  svg.querySelectorAll("[data-view]").forEach((el) => el.classList.toggle("hot", el.dataset.view === name));
}
function renderViewList() {
  const box = $("view-list");
  box.replaceChildren();
  if (!state.plan) return;
  for (const v of state.plan.views) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "vchip";
    b.dataset.used = v.used ? "true" : "false";
    const n = document.createElement("b"); n.textContent = v.name.replace("_", " ");
    const k = document.createElement("span"); k.textContent = v.used ? `${Math.round(v.keep * 100)} %` : "skipped";
    b.append(n, k);
    b.title = v.used ? `${Math.round(v.keep * 100)} % of this view is kept` : "Mostly masked, so this view is skipped";
    for (const ev of ["mouseenter", "focus"]) b.addEventListener(ev, () => { if ($("show-views").checked) isolate(v.name); });
    for (const ev of ["mouseleave", "blur"]) b.addEventListener(ev, () => isolate(null));
    box.append(b);
  }
}

/* ---------------------------------------------------------------- colour */
// - path of the LUT the preview uses
// - DJI's LUT is downloaded by the server on first use
let djiLutPromise = null;
async function previewLut() {
  const c = $("colour").value;
  if (c === "custom") return $("lut").value.trim();
  if (c !== "dji") return "";
  if (state.status && state.status.dji_lut) return state.status.dji_lut;
  // first use: the server downloads DJI's LUT once (1 MB)
  $("colour-note").textContent = "Downloading DJI's Osmo 360 LUT (1 MB, once) …";
  djiLutPromise = djiLutPromise || api("/api/lut/dji", {}).then((r) => {
    state.status.dji_lut = r.path;
    return r.path;
  }).catch((e) => { djiLutPromise = null; throw e; });
  try {
    const p = await djiLutPromise;
    updateNotes();
    return p;
  } catch (e) {
    $("colour-note").innerHTML = '<span class="bad">Could not download DJI\'s LUT.</span> Check the internet connection, or choose another option.';
    return "";
  }
}

/* ---------------------------------------------------------------- import progress */
// - bar over the picture while a recording opens
// Reading the file 0-15 %, first frame 15-35 %, scrub previews 35-100 %.
const prep = { path: null, hideTimer: null };
function prepSet(frac, step, phase) {
  const el = $("prep");
  clearTimeout(prep.hideTimer);
  el.hidden = false;
  if (phase) {
    el.dataset.phase = phase;
    $("prep-title").textContent = phase === "previews" ? "Making scrub previews" : "Preparing the recording";
  }
  const pct = Math.round(Math.max(0, Math.min(1, frac)) * 100);
  $("prep-fill").style.transform = `scaleX(${pct / 100})`;
  $("prep-pct").textContent = `${pct} %`;
  el.setAttribute("aria-valuenow", pct);
  if (step != null) $("prep-step").textContent = step;
}
function prepEnd(ok = true) {
  if (!prep.path) return;
  prep.path = null;
  if (ok) prepSet(1, "Ready.", "done"); else $("prep").dataset.phase = "done";
  prep.hideTimer = setTimeout(() => { $("prep").hidden = true; }, 320);
}
function prepThumbs(th) {
  if (prep.path !== th.path || $("prep").dataset.phase !== "previews") return;
  if (th.done) { prepEnd(); return; }
  const total = th.times.length;
  prepSet(0.35 + 0.65 * (total ? th.ready / total : 0),
    total ? `${th.ready} of ${total} keyframes. The picture can be used meanwhile.` : "Starting …");
}

let frameReq = 0;
let frameImg = null;
function showImage(img, fade = false) {
  img.alt = "360° preview frame";
  img.draggable = false;
  // leftovers of an unfinished crossfade go first
  print.querySelectorAll("img").forEach((o) => { if (o !== frameImg) o.remove(); });
  if (fade && frameImg && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    // the keyframe preview is not exactly the loaded frame: fade the exact one in on top
    const old = frameImg;
    img.classList.add("fade-in");
    old.after(img);
    const finish = () => { img.classList.remove("fade-in"); if (old !== frameImg) old.remove(); };
    img.addEventListener("animationend", finish, { once: true });
    setTimeout(finish, 400);  // animations pause in a hidden tab; don't leave the preview behind
  } else if (frameImg) frameImg.replaceWith(img);
  else print.prepend(img);
  frameImg = img;
}
async function loadFrame(t) {
  if (!state.info) return;
  const id = ++frameReq;
  // with a keyframe preview on screen, it stays sharp-less but undimmed until the exact frame arrives
  const thumbUp = print.hasAttribute("data-thumb");
  if (!thumbUp) print.setAttribute("data-loading", "");
  const slow = setTimeout(() => { if (id === frameReq && !thumbUp && !prep.path) $("print-loading").hidden = false; }, 350);
  const lut = await previewLut();
  syncThumbs(state.info.path, lut);
  const url = `/api/frame?path=${encodeURIComponent(state.info.path)}&t=${t.toFixed(2)}${lut ? "&lut=" + encodeURIComponent(lut) : ""}`;
  const img = new Image();
  img.decoding = "async";
  try {
    // fetch instead of img.src, so a failure shows the server's reason instead of a guess
    const r = await fetch(url);
    if (!r.ok) {
      const err = (await r.json().catch(() => ({}))).error || `${r.status} ${r.statusText}`;
      throw new Error(`Could not read the frame at ${fmtTime(t)}: ${String(err).split("\n")[0].trim().slice(0, 300)}`);
    }
    const src = URL.createObjectURL(await r.blob());
    try {
      await new Promise((res, rej) => { img.onload = res; img.onerror = () => rej(new Error("The frame arrived but could not be shown.")); img.src = src; });
    } finally {
      URL.revokeObjectURL(src);  // the decoded picture stays on screen
    }
    if (id !== frameReq) return;
    showImage(img, print.hasAttribute("data-thumb"));
    print.removeAttribute("data-thumb");
  } catch (e) {
    if (id === frameReq) { toast(e.message); print.removeAttribute("data-thumb"); }  // no exact frame is coming
  } finally {
    clearTimeout(slow);
    if (id === frameReq) { print.removeAttribute("data-loading"); $("print-loading").hidden = true; }
  }
}

/* keyframe previews: made once per recording and LUT in the background (see thumbs.py);
   scrubbing shows the nearest one at once, then loadFrame brings the exact frame */
async function syncThumbs(path, lut) {
  const key = `${path}
${lut}`;
  if (state.thumbs && state.thumbs.key === key) return;
  const th = state.thumbs = { key, path, lut, times: [], ready: 0, done: false };
  let fails = 0;
  while (state.thumbs === th && !th.done) {
    try {
      Object.assign(th, await api("/api/thumbs", { path, lut }));
      fails = 0;
      prepThumbs(th);
    } catch (_) {
      if (++fails >= 5) { if (prep.path === path) prepEnd(false); break; }  // previews are optional
    }
    if (!th.done) await new Promise((ok) => setTimeout(ok, 700 * (fails + 1)));
  }
}
function showThumb(t) {
  const th = state.thumbs;
  if (!th || !th.ready || !state.info || th.path !== state.info.path) return;
  let best = 0;
  for (let i = 1; i < th.ready; i++) if (Math.abs(th.times[i] - t) < Math.abs(th.times[best] - t)) best = i;
  if (Math.abs(th.times[best] - t) > 1.6) return;  // previews still being made: don't show one far away
  if (th.shown === best && print.hasAttribute("data-thumb")) return;
  th.shown = best;
  const id = frameReq;
  const img = new Image();
  img.decoding = "async";
  img.onload = () => {
    if (id !== frameReq || th !== state.thumbs || th.shown !== best) return;  // an exact frame or a newer preview won
    showImage(img);
    print.setAttribute("data-thumb", "");
  };
  img.src = `/api/thumb?path=${encodeURIComponent(th.path)}&i=${best}${th.lut ? "&lut=" + encodeURIComponent(th.lut) : ""}`;
}

/* ---------------------------------------------------------------- open file */
// - probe the file, restore its mask and options, load the first frame
// - the newest open wins when several overlap
let openSeq = 0;  // the newest openPath wins; an older one still loading (e.g. the restore at start) gives up
async function openPath(path, { quiet = false } = {}) {
  path = (path || "").trim();
  if (!path) return;
  const seq = ++openSeq;
  $("osv-path").removeAttribute("aria-invalid");
  prep.path = path;
  prepSet(0.03, "Reading the recording …", "start");
  try {
    const info = await api("/api/probe", { path });
    if (seq !== openSeq) return;
    prep.path = info.path;  // the server's spelling of the path, as used for the previews
    prepSet(0.15, "Loading the first frame …");
    const isNew = !state.info || state.info.path !== info.path;
    $("osv-note").textContent = "";
    state.info = info;
    $("osv-path").value = info.path;
    if (!$("project").value || $("project").dataset.auto === "1") {
      $("project").value = info.suggested_project;
      $("project").dataset.auto = "1";
    }
    const name = info.path.split(/[\\/]/).pop();
    const L = info.lenses[0];
    $("facts").innerHTML = "";
    const b = document.createElement("b"); b.textContent = name;
    $("facts").append(b, ` · ${fmtTime(info.duration, 0)} · ${info.kind === "video" ? "" : "2 × "}${L.width}×${L.height} · ${Math.round(info.fps)} fps · ${info.bit_depth}-bit`);
    document.body.dataset.kind = info.kind || "osv";
    if (info.kind === "video") {
      const t = document.createElement("span"); t.textContent = " · plain video";
      t.title = "One view per frame; COLMAP estimates the lens from the footage.";
      $("facts").append(t);
      if (Math.abs(info.width / info.height - 2) < 0.02) {
        const w = document.createElement("span"); w.className = "warn"; w.textContent = " · looks like a 360° export; open the .OSV instead";
        $("facts").append(w);
      }
      // DJI's LUT is for D-Log M; a phone video normally has finished colours
      if (isNew && $("colour").value === "dji") { $("colour").value = "normal"; $("colour").dispatchEvent(new Event("change")); }
    } else if (!info.calibrated) {
      const w = document.createElement("span"); w.className = "warn"; w.textContent = " · no lens calibration found, using a generic model";
      $("facts").append(w);
    }
    // the camera says which colour profile it recorded with: pick the matching conversion
    // (an own LUT stays: it was chosen on purpose)
    const want = { dlog: "dji", normal: "normal" }[info.colour_profile];
    if (isNew && want && $("colour").value !== "custom" && $("colour").value !== want) {
      $("colour").value = want;
      $("colour").dispatchEvent(new Event("change", { bubbles: true }));
    }
    print.dataset.state = "ready";
    $("btn-info").hidden = info.kind === "video";
    details.path = null;  // new file: read its details again on next open
    print.dataset.tool = state.tool;
    const tr = $("time");
    tr.disabled = false; tr.max = info.duration.toFixed(1);
    state.t = Math.min(state.t, info.duration);
    if (!state.t) state.t = Math.min(info.duration / 3, 20);
    tr.value = state.t;
    $("btn-set-start").disabled = $("btn-set-end").disabled = false;
    // restore this file's mask
    mctx.clearRect(0, 0, W, H);
    const saved = localStorage.getItem(LS + ":mask:" + info.path);
    if (saved) {
      const im = new Image();
      await new Promise((res) => { im.onload = res; im.onerror = res; im.src = saved; });
      mctx.drawImage(im, 0, 0, W, H);
    }
    drawMaskView();
    updateTime();
    updateRange();
    loadFrame(state.t).then(() => {
      if (prep.path !== info.path) return;
      prepSet(0.35, "Starting …", "previews");
      const th = state.thumbs;
      if (th && th.path === info.path) prepThumbs(th);  // already made earlier: ends at once
    });
    await refreshPlan();
    refreshProject();
    updateRunButton();
    saveLocal();
    checkExposure(info.path, isNew && !quiet);
  } catch (e) {
    if (seq !== openSeq) return;
    prepEnd(false);
    $("osv-path").setAttribute("aria-invalid", "true");
    const note = document.createElement("span");
    note.className = "bad";
    note.textContent = e.message.split("\n")[0];
    $("osv-note").replaceChildren(note);
    updateRunButton();
    if (!quiet) toast(e.message);
  }
}

// A newly opened recording with constant exposure gets "Even out exposure" switched off;
// one whose exposure changes gets it switched on. The user can change it afterwards.
async function checkExposure(path, preset) {
  const note = $("exposure-note");
  note.textContent = "";
  let r;
  try { r = await api("/api/exposure", { path }); } catch (_) { return; }
  if (!state.info || state.info.path !== path || !r.data) return;
  if (preset) {
    $("match-exposure").checked = r.varies;
    saveLocal();
  }
  note.textContent = r.varies
    ? `Exposure changes by ${r.range_stops.toFixed(1)} stops in this recording` +
      (r.range_stops > 2 ? "; the correction evens out up to ±2 stops." : ".")
    : "Exposure stays the same through this recording, so evening it out is not needed.";
}

/* ---------------------------------------------------------------- notes & strip */
// - notes under the settings and the numbers in the bottom strip
// - kept in sync with options, plan and project folder
function updateTime() {
  $("time-out").textContent = fmtTime(state.t);
  $("margin-data").textContent = state.info ? `${fmtTime(state.t)} · frame ${nf.format(Math.round(state.t * state.info.fps))} of ${nf.format(state.info.frames)}` : "";
  $("d-time").textContent = state.info ? fmtTime(state.t) : "–";
}
function updateRange() {
  const r = $("scrub-range");
  if (!state.info) { r.style.left = "0"; r.style.right = "0"; return; }
  const o = readOptions();
  const d = state.info.duration;
  const s = Math.max(0, Math.min(o.start || 0, d));
  const e = Math.max(s, Math.min(o.end == null || isNaN(o.end) ? d : o.end, d));
  r.style.left = `${(s / d) * 100}%`;
  r.style.right = `${100 - (e / d) * 100}%`;
}
function updateStrip() {
  const p = state.plan;
  $("d-frames").textContent = p ? nf.format(p.frames) : "–";
  $("d-views").textContent = p ? `${p.used} / ${p.views.length}` : "–";
  $("d-masked").textContent = p ? `${Math.round(maskFraction() * 100)} %` : "–";
  $("d-images").textContent = p ? nf.format(p.images) : "–";
}
// matching time grows with the number of image pairs; the plan counts them for each option
function timesSlower(pairs) {
  const r = pairs.exhaustive / Math.max(1, pairs.sequential);
  if (r < 1.5) return "about as long";
  return `~${nf.format(r >= 100 ? Math.round(r / 10) * 10 : Math.round(r))}× as long`;
}
function updateMatcherEstimate() {
  const pairs = state.plan && state.plan.pairs;
  const sel = $("matcher");
  const every = sel.querySelector('option[value="exhaustive"]');
  const mn = $("matcher-note");
  if (!pairs || !pairs.sequential) {
    every.textContent = "Every pair (much slower)";
    mn.textContent = "";
    return;
  }
  every.textContent = `Every pair (${timesSlower(pairs)})`;
  mn.innerHTML = sel.value === "exhaustive"
    ? `Every pair compares <b>${nf.format(pairs.exhaustive)}</b> image pairs instead of ${nf.format(pairs.sequential)}: `
      + `matching takes ${timesSlower(pairs)} as Video pairs. The gap grows with the square of the image count.`
    : "If the splat shows ghosts or doubled objects, try <b>Every pair</b>.";
}
// time estimate for Frames and COLMAP: built-in rates, refined by this computer's finished runs
let estimateTimer;
function scheduleEstimate() {
  clearTimeout(estimateTimer);
  estimateTimer = setTimeout(refreshEstimate, 250);
}
function fmtSpan([lo, hi]) {
  if (hi < 60) return "under a minute";
  const a = fmtDuration(Math.max(lo, 60)), b = fmtDuration(hi);
  if (a === b) return `~${a}`;
  // "4–7 min" rather than "4 min–7 min" when both ends are minutes
  return a.endsWith(" min") && b.endsWith(" min") && !a.includes(" h") && !b.includes(" h")
    ? `${a.slice(0, -4)}–${b}` : `${a} – ${b}`;
}
function planAmounts() {
  const p = state.plan;
  return p && p.pairs ? { frames: p.frames, images: p.images, decoded: p.decoded, in_mp: p.in_mp, frame_mode: p.frame_mode, pairs: p.pairs } : null;
}
async function refreshEstimate() {
  const tn = $("time-note");
  const o = readOptions();
  const p = state.plan;
  if (!p || !p.pairs || !o.stages.some((k) => k === "extract" || k === "colmap")) { tn.textContent = ""; return; }
  try {
    const e = await api("/api/estimate", {
      options: o, decoder: state.info && state.info.decoder,
      plan: planAmounts(),
    });
    const parts = [];
    if (e.frames) parts.push(`Frames ${fmtSpan(e.frames)}`);
    if (e.colmap) parts.push(`COLMAP ${fmtSpan(e.colmap)}`);
    tn.innerHTML = parts.length
      ? `Estimated time: <b class="nb">${parts.join('</b>, <b class="nb">')}</b>.`
        + (e.learned ? "" : " Rough until a run on this computer has finished; it learns from every run.")
      : "";
  } catch (err) { tn.textContent = ""; }
}
function toolInfo(key) { return state.status && state.status.tools[key]; }
function updateNotes() {
  const preset = segValue("preset");
  const pr = state.status && state.status.presets[preset];
  if (pr) $("preset-note").textContent = `${pr.views / 2} pinhole views per lens, ${pr.fov}° each.`;

  const c = toolInfo("colmap");
  const cn = $("colmap-note");
  if (c && !c.found) cn.innerHTML = '<span class="bad">COLMAP not found.</span> Install it or set its path under Programs.';
  else if (c) {
    cn.textContent = c.gpu_note || "";
  }

  updateMatcherEstimate();
  scheduleEstimate();

  const cn2 = $("colour-note");
  const col = $("colour").value;
  const prof = state.info && state.info.colour_profile;
  const seen = { dlog: "Recorded in D-Log M (read from the file). ", normal: "Recorded with normal colours (read from the file). " }[prof] || "";
  const odd = (prof === "dlog" && col === "normal") || (prof === "normal" && (col === "dji" || col === "dlog"));
  if (!(col === "dji" && !(state.status && state.status.dji_lut) && djiLutPromise)) {
    cn2.textContent = seen + (odd ? (prof === "dlog" ? "Choose DJI LUT for natural colours. " : "The DJI LUT would make it too strong; choose Normal colours. ") : "") + {
      dji: "For recordings made in D-Log M. Converted with DJI's official Osmo 360 LUT, downloaded from DJI on first use.",
      normal: "For recordings made with the normal colour profile. Recommended.",
      dlog: "Keeps the flat D-Log M look. Only useful if you grade the splat yourself later.",
      custom: "Any .cube LUT, applied before the images are written.",
    }[col] || "";
  }

  const fn = $("frame-note");
  const fsrc = $("frame-source").value;
  if (state.plan && state.plan.frame_mode === "motion") {
    $("candidates").disabled = true;
    fn.textContent = `${fsrc === "auto" ? "Auto: " : ""}frames by movement, from the camera's motion data: `
      + `one per ${(1 / (Number($("fps").value) || 1)).toFixed(1).replace(/\.0$/, "")} s of walking, more while turning, `
      + `none while standing. The sharpest frame near each moment is kept.`;
  } else if (state.plan && state.plan.frame_mode) {
    const kf = state.plan.frame_mode === "keyframes";
    $("candidates").disabled = kf;
    const rate = state.plan.frame_rate;
    const still = state.plan.frame_still || 0;
    fn.textContent = kf
      ? `${fsrc === "auto" ? "Auto: " : ""}only keyframes are decoded, ${rate} per second. About 4× faster; no sharpest-of choice.`
        + (still ? ` ${still} taken while standing still are left out (camera's motion data).` : "")
      : `${fsrc === "auto" ? "Auto: " : ""}every frame is decoded and the sharpest of ${$("candidates").value} is kept. Slower, but any frame rate.`
        + (fsrc === "keyframes" ? " This file has no usable keyframe index." : "");
  } else fn.textContent = fsrc === "keyframes" ? "Keyframes only: fast, at most one per second on the Osmo 360." : "";

  const lc = segValue("lenses") || "both";
  $("match-lenses").disabled = lc !== "both";  // nothing to match with a single lens
  $("lens-note").textContent = lc === "both" ? ""
    : `Only the ${lc} lens is used; the darkened half of the preview is left out.`
      + (lc === "front" ? " Front = the middle of the preview." : " Back = the left and right edges of the preview.");

  const dn = $("decode-note");
  if (state.info && state.info.decoder_label) {
    dn.textContent = state.info.decoder === "cpu"
      ? "Video decoding runs on the CPU: no working GPU decoder was found for this file."
      : `Video decoding on the GPU: ${state.info.decoder_label}.`;
  } else dn.textContent = "";

  const tr = $("trainer").value;
  const ti = toolInfo(tr);
  const tn = $("trainer-note");
  if (tr === "lichtfeld" && state.status && state.status.platform === "mac") {
    tn.innerHTML = '<span class="bad">LichtFeld Studio needs an NVIDIA GPU and does not run on macOS.</span> Use Brush here, or copy the project folder to a Windows or Linux PC.';
  } else if (ti && !ti.found) {
    tn.innerHTML = `<span class="bad">${ti.label} not found.</span> Set its path under Programs. The project folder works with it either way.`;
  } else tn.textContent = ti ? `Opens ${ti.label} with the project folder when training starts.` : "";

  const st = readOptions().stages;
  const sn = $("stage-note");
  const fr = state.plan ? state.plan.frames : null;
  if (!st.length) sn.textContent = "Choose at least one stage.";
  else if (st.includes("extract") && fr !== null && fr < 3) sn.innerHTML = `<span class="bad">Only ${fr} frame${fr === 1 ? "" : "s"} in this range.</span> COLMAP needs at least 3, better 10 or more: choose a longer range or more frames per second.`;
  else if (st.includes("extract") && fr !== null && fr < 10) sn.textContent = `Only ${fr} frames. That is enough for a quick test, but COLMAP is more reliable with 10 or more.`;
  else if (!st.includes("extract") && state.project && !state.project.frames) sn.innerHTML = '<span class="bad">This project has no frames yet.</span> Include Frames.';
  else if (st.includes("train") && !st.includes("colmap") && state.project && !state.project.sparse) sn.innerHTML = '<span class="bad">This project has no COLMAP model yet.</span> Include COLMAP.';
  else if (st.includes("extract") && state.project && state.project.frames) sn.textContent = "Frames will be extracted again and replace the existing ones.";
  else sn.textContent = "";
}
async function refreshProject() {
  const p = $("project").value.trim();
  const out = $("project-state");
  state.project = null;
  if (!p) { out.textContent = ""; setReport(null); setTimings(null); updateNotes(); return; }
  try {
    const s = await api("/api/project", { project: p });
    state.project = s;
    setReport(s.report);
    if (!(state.jobState && state.jobState.status === "running")) setTimings(s.timings || null);
    if (!s.exists) out.textContent = "New folder, created on Run.";
    else if (!s.frames) out.textContent = "Folder exists, no frames yet.";
    else {
      out.innerHTML = `Existing project: <b>${nf.format(s.frames)}</b> frames × <b>${s.views}</b> views` +
        (s.sparse ? `, model with <b>${nf.format(s.registered)}</b> images and <b>${nf.format(s.points || 0)}</b> points.` : ", no COLMAP model yet.");
    }
  } catch (e) { out.textContent = ""; }
  updateNotes();
  updateRunButton();
}
function updateToolbar() {
  const off = !state.info;
  document.querySelectorAll(".toolbar button, .toolbar input").forEach((el) => { el.disabled = off; });
  document.querySelector(".toolbar").classList.toggle("is-off", off);
}
function updateRunButton() {
  updateToolbar();
  const o = readOptions();
  const running = state.jobState && state.jobState.status === "running";
  const needsSource = o.stages.includes("extract");
  const tooFew = needsSource && state.plan && state.plan.frames < 3;
  // the path field must still name the open recording, or Run would process a different file
  const sameFile = state.info && $("osv-path").value.trim() === state.info.path;
  const ok = o.stages.length && $("project").value.trim() && (!needsSource || sameFile) && !running && !tooFew;
  $("btn-run").disabled = !ok;
  $("btn-run").textContent = running ? "Running…" : "Run";
  $("btn-cancel").hidden = !running;
  if (!running) resetCancel();
}

/* ---------------------------------------------------------------- run */
// - start a run, poll its state, show progress, ETA and log
async function run(stagesOverride) {
  const o = readOptions();
  if (stagesOverride) o.stages = stagesOverride;
  if (isNaN(o.start) || isNaN(o.end)) { toast("Start and end must be times like 1:20 or seconds."); return; }
  if (!$("project").value.trim()) { toast("Choose a project folder first."); return; }
  try {
    const r = await api("/api/run", {
      path: state.info ? state.info.path : "", project: $("project").value.trim(), options: o,
      mask: o.stages.includes("extract") ? maskDataURL() : null,
      decoder: state.info && state.info.decoder, plan: planAmounts(),
    });
    state.job = { id: r.id, since: 0 };
    shownLeft = null;
    state.log = [];
    $("result").hidden = true;
    setTimings(null);
    saveLocal();
    poll();
  } catch (e) { toast(e.message); }
}
async function poll() {
  if (!state.job) return;
  let s;
  try { s = await api(`/api/job?id=${state.job.id}&since=${state.job.since}`); } catch (e) { setTimeout(poll, 2000); return; }
  state.job.since = s.log_total;
  state.log.push(...s.log);
  state.jobState = s;
  renderJob(s);
  appendLog(s.log);
  if (s.status === "running") setTimeout(poll, 1000);
  else finishJob(s);
}
// time left for the whole run: the server's value (plan + how the run is going) arrives in steps,
// e.g. once per matching block; count down smoothly and move toward each new value gradually
let shownLeft = null;
function smoothLeft(server, elapsed) {
  if (server == null) { shownLeft = null; return null; }
  if (!shownLeft || elapsed < shownLeft.elapsed) { shownLeft = { v: server, elapsed }; return server; }
  const counted = Math.max(0, shownLeft.v - (elapsed - shownLeft.elapsed));
  const v = counted + (server - counted) * 0.15;
  shownLeft = { v, elapsed };
  return v;
}
function fmtLeft(sec) {
  if (sec < 45) return "under a minute";
  const at = new Date(Date.now() + sec * 1000);
  return `~${fmtDuration(sec)} (${at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })})`;
}
function renderJob(s) {
  const box = $("run-stages");
  box.replaceChildren();
  $("run-label").textContent = s.status === "running"
    ? `Running · ${fmtDuration(s.elapsed)}` + (s.left != null ? ` · finishes in ${fmtLeft(smoothLeft(s.left, s.elapsed))}` : "")
    : "Last run";
  for (const st of s.stages) {
    const el = document.createElement("div");
    el.className = "stage";
    el.dataset.status = st.status;
    const pct = Math.round(st.progress * 100);
    const word = { pending: "waiting", running: `${pct} %`, done: st.seconds != null ? `done · ${fmtDuration(st.seconds)}` : "done", error: "failed", cancelled: "cancelled" }[st.status];
    const n = document.createElement("span"); n.className = "n"; n.textContent = `${st.label} ${word}`;
    const m = document.createElement("span"); m.className = "m"; m.textContent = st.status === "running" ? st.message : "";
    const meter = document.createElement("span"); meter.className = "meter";
    const i = document.createElement("i"); i.style.transform = `scaleX(${st.progress})`; meter.append(i);
    el.append(n, meter, m);
    box.append(el);
  }
  updateRunButton();
}
function appendLog(lines, unread = true) {
  const pre = $("log");
  const verbose = $("log-verbose").checked;
  const atBottom = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 30;
  for (const l of lines) {
    const error = !l.v && /error|failed|fehl/i.test(l.msg);
    // messages that arrive while the log is closed are counted on its button
    if (unread && !l.v && $("log-drawer").hidden) markUnread(error);
    if (l.v && !verbose) continue;
    const span = document.createElement("span");
    if (l.v) span.className = "v";
    if (error) span.className = "e";
    span.textContent = `${fmtTime(l.t, 0).padStart(5)}  ${l.msg}\n`;
    pre.append(span);
  }
  if (atBottom) pre.scrollTop = pre.scrollHeight;
}
let unreadLog = 0;
function markUnread(error) {
  unreadLog += 1;
  const c = $("log-count");
  c.hidden = false;
  c.textContent = unreadLog > 99 ? "99+" : String(unreadLog);
  if (error) $("btn-log").dataset.alert = "error";
}
function clearUnread() {
  unreadLog = 0;
  $("log-count").hidden = true;
  delete $("btn-log").dataset.alert;
}
function rebuildLog() {
  $("log").replaceChildren();
  appendLog(state.log, false);
}
function finishJob(s) {
  setTimings(s.timings || null);
  scheduleEstimate();  // a finished run has just taught the estimate
  const res = $("result");
  const txt = $("result-text");
  res.hidden = false;
  res.dataset.kind = s.status === "done" ? "ok" : "error";
  $("btn-train").hidden = true;
  if (s.status === "done" && s.result.colmap) setReport(s.result.colmap.report);
  if (s.status === "done") {
    const parts = [];
    const r = s.result;
    if (r.extract) parts.push(`${nf.format(r.extract.images)} images from ${nf.format(r.extract.frames)} frames`);
    if (r.colmap) parts.push(`COLMAP placed ${nf.format(r.colmap.registered)} of ${nf.format(r.colmap.total)} images (${Math.round((r.colmap.registered / Math.max(1, r.colmap.total)) * 100)} %), ${nf.format(r.colmap.points)} points` + (r.colmap.models > 1 ? `, largest of ${r.colmap.models} partial models` : "")
      + (r.colmap.replaced ? `, ${nf.format(r.colmap.replaced)} frame(s) placed again` : "")
      + (r.colmap.removed ? `, ${nf.format(r.colmap.removed)} frame(s) off the camera path removed` : ""));
    if (r.train) parts.push(`${r.train.trainer === "lichtfeld" ? "LichtFeld Studio" : "Brush"} is training in its own window`);
    txt.textContent = parts.join(" · ") + ".";
    if (r.colmap && !r.train) $("btn-train").hidden = false;
    if (r.colmap && r.colmap.registered / Math.max(1, r.colmap.total) < 0.6) {
      txt.textContent += " Under 60 % placed: try more frames per second, the Dense layout, or the Incremental mapper.";
    }
    if (r.colmap && r.colmap.warning) {
      txt.textContent += " " + r.colmap.warning;
      res.dataset.kind = "error";
    }
  } else if (s.status === "cancelled") {
    txt.textContent = "Run cancelled. Finished stages are kept.";
    res.dataset.kind = "ok";
  } else {
    txt.textContent = s.error || "The run failed.";
    setLog(true);
  }
  refreshProject();
}

/* ---------------------------------------------------------------- programs */
// - list of found programs; paths and trainer commands can be set
function renderTools() {
  const box = $("tool-list");
  box.replaceChildren();
  const s = state.status;
  for (const key of ["ffmpeg", "ffprobe", "colmap", "brush", "lichtfeld"]) {
    const t = s.tools[key];
    const row = document.createElement("label");
    row.className = "tool";
    const name = document.createElement("span"); name.className = "name"; name.textContent = t.label;
    const st = document.createElement("span");
    const optional = key === "brush" || key === "lichtfeld";
    st.className = "state" + (!t.found && !optional ? " missing" : "");
    st.textContent = t.found ? (t.version ? t.version.replace(/\(.*$/, "").trim() : "found") : optional ? "not found (optional)" : "missing";
    const inp = document.createElement("input");
    inp.type = "text"; inp.dataset.tool = key; inp.spellcheck = false;
    inp.value = (s.settings.paths && s.settings.paths[key]) || "";
    inp.placeholder = t.path || "Path to the program";
    row.append(name, st, inp);
    box.append(row);
  }
  const gpuRow = document.createElement("div");
  gpuRow.className = "tool";
  const gn = document.createElement("span"); gn.className = "name"; gn.textContent = "NVIDIA GPU";
  const gs = document.createElement("span"); gs.className = "state";
  gs.textContent = s.tools.nvidia || (s.platform === "mac" ? "not available on macOS" : "none found");
  gpuRow.append(gn, gs);
  box.append(gpuRow);
  $("tpl-brush").value = s.templates.brush;
  $("tpl-lichtfeld").value = s.templates.lichtfeld;
  const missing = ["ffmpeg", "ffprobe", "colmap"].filter((k) => !s.tools[k].found);
  if (missing.length) $("programs").open = true;
}
async function saveTools() {
  const paths = {};
  document.querySelectorAll("#tool-list input").forEach((i) => { if (i.value.trim()) paths[i.dataset.tool] = i.value.trim(); });
  try {
    const r = await api("/api/settings", { paths, templates: { brush: $("tpl-brush").value, lichtfeld: $("tpl-lichtfeld").value } });
    state.status.tools = r.tools;
    state.status.templates = r.templates;
    state.status.settings.paths = paths;
    renderTools();
    updateNotes();
    toast("Programs saved.");
  } catch (e) { toast(e.message); }
}

/* ---------------------------------------------------------------- wiring */
// - event handlers for toolbar, settings, keyboard and log
function setTool(t) {
  state.tool = t;
  setSeg(document.querySelector(".toolbar .seg"), t);
  print.dataset.tool = t;
  if (t === "look") cursor.style.display = "none";
}
document.querySelectorAll(".toolbar .seg button").forEach((b) => b.addEventListener("click", () => setTool(b.dataset.tool)));
$("preset").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
  setSeg($("preset"), b.dataset.value);
  schedulePlan(); saveLocal();
}));
$("lenses").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
  setSeg($("lenses"), b.dataset.value);
  schedulePlan(); saveLocal(); updateNotes();
}));
$("brush").addEventListener("input", (e) => { state.brush = Number(e.target.value); $("brush-out").textContent = e.target.value; });
$("btn-below").addEventListener("click", () => maskBelow(Number($("below-deg").value) || 45));
$("btn-clear").addEventListener("click", () => { mctx.clearRect(0, 0, W, H); maskChanged(true); });
$("show-views").addEventListener("change", drawOverlay);
$("show-grid").addEventListener("change", drawOverlay);

let scrubTimer = null;
$("time").addEventListener("input", (e) => {
  state.t = Number(e.target.value);
  updateTime();
  showThumb(state.t);
  clearTimeout(scrubTimer);
  scrubTimer = setTimeout(() => loadFrame(state.t), 250);
});
$("btn-set-start").addEventListener("click", () => { $("start").value = fmtTime(state.t); onOptionsChanged(); });
$("btn-set-end").addEventListener("click", () => { $("end").value = fmtTime(state.t); onOptionsChanged(); });

function onOptionsChanged() {
  for (const id of ["start", "end"]) {
    const v = parseTime($(id).value);
    $(id).setAttribute("aria-invalid", v !== null && isNaN(v) ? "true" : "false");
  }
  updateRange();
  schedulePlan();
  updateNotes();
  updateRunButton();
  saveLocal();
}
$("settings").addEventListener("change", (e) => {
  if (e.target.closest("#programs")) return;
  if (e.target.id === "osv-path") return openPath(e.target.value);
  if (e.target.id === "project") { $("project").dataset.auto = "0"; refreshProject(); }
  if (e.target.id === "lut") loadFrame(state.t);
  if (e.target.id === "colour") { $("lut-row").hidden = e.target.value !== "custom"; loadFrame(state.t); }
  onOptionsChanged();
});
$("settings").addEventListener("submit", (e) => e.preventDefault());
$("osv-path").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); openPath(e.target.value); } });
$("osv-path").addEventListener("input", () => {
  const typed = $("osv-path").value.trim();
  $("osv-note").innerHTML = state.info && typed && typed !== state.info.path
    ? 'Press <b>Enter</b> to open this file. Run stays off until it is open.' : "";
  updateRunButton();
});

document.querySelectorAll("[data-pick]").forEach((b) => b.addEventListener("click", async () => {
  b.disabled = true;
  try {
    const r = await api("/api/pick", { kind: b.dataset.pick });
    if (!r.path) return;
    const target = $(b.dataset.target);
    target.value = r.path;
    target.dispatchEvent(new Event("change", { bubbles: true }));
  } catch (e) { toast(e.message); } finally { b.disabled = false; }
}));
async function pickOsv() {
  const r = await api("/api/pick", { kind: "osv" }).catch((e) => { toast(e.message); return {}; });
  if (r.path) openPath(r.path);
}
$("btn-open").addEventListener("click", pickOsv);
$("btn-open-empty").addEventListener("click", pickOsv);
$("btn-run").addEventListener("click", () => run());
let cancelArmed = null;
function resetCancel() {
  clearTimeout(cancelArmed);
  cancelArmed = null;
  $("btn-cancel").textContent = "Cancel run";
  $("btn-cancel").disabled = false;
}
$("btn-cancel").addEventListener("click", async () => {
  if (!state.job) return;
  if (!cancelArmed) {
    // two-step: a long run should never stop on a stray click
    const cur = state.jobState && state.jobState.stages.find((x) => x.status === "running");
    $("btn-cancel").textContent = `Stop ${cur ? cur.label : "run"}?`;
    cancelArmed = setTimeout(resetCancel, 4000);
    return;
  }
  clearTimeout(cancelArmed);
  $("btn-cancel").disabled = true;
  $("btn-cancel").textContent = "Stopping…";
  await api("/api/cancel", { id: state.job.id }).catch(() => {});
});
/* ---------------------------------------------------------------- pose check report */
// - top view of the camera path and the points, as colmap/posecheck.json describes it
// - frames the check changed are marked; the list beside it names each one and why
const STATUS_WORD = { confirmed: "checked again", placed: "placed again", removed: "removed", doubtful: "kept, does not fit" };
const SVGNS = "http://www.w3.org/2000/svg";
function svgEl(tag, attrs) {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
}
function setReport(rep) {
  state.report = rep || null;
  const btn = $("btn-report");
  btn.hidden = !rep;
  if (!rep) { setReportOpen(false); return; }
  const changed = rep.frames.filter((f) => f.status === "placed" || f.status === "removed" || f.status === "doubtful").length;
  $("report-count").hidden = !changed;
  $("report-count").textContent = String(changed);
  if (rep.frames.some((f) => f.status === "removed" || f.status === "doubtful")) btn.dataset.alert = "warn";
  else delete btn.dataset.alert;
  if (!$("report-drawer").hidden) drawReport();
}
function drawReport() {
  const rep = state.report;
  if (!rep) return;
  const svg = $("report-map");
  svg.replaceChildren();
  const frames = rep.frames.filter((f) => f.x != null);
  // extent: every frame, and the points without the farthest few (they would squash the path)
  const xs = frames.map((f) => f.x).concat(frames.filter((f) => f.from).map((f) => f.from[0]));
  const ys = frames.map((f) => f.y).concat(frames.filter((f) => f.from).map((f) => f.from[1]));
  const px = rep.points.map((p) => p[0]).sort((a, b) => a - b);
  const py = rep.points.map((p) => p[1]).sort((a, b) => a - b);
  const q = (arr, t) => arr.length ? arr[Math.floor((arr.length - 1) * t)] : undefined;
  // the walk is what matters: the points add context around it, at most 1.5x its size on each side
  const pathLo = [Math.min(...xs), Math.min(...ys)], pathHi = [Math.max(...xs), Math.max(...ys)];
  const room = 1.5 * Math.max(pathHi[0] - pathLo[0], pathHi[1] - pathLo[1], 1e-6);
  const lo = [Math.max(Math.min(pathLo[0], q(px, 0.1) ?? Infinity), pathLo[0] - room),
              Math.max(Math.min(pathLo[1], q(py, 0.1) ?? Infinity), pathLo[1] - room)];
  const hi = [Math.min(Math.max(pathHi[0], q(px, 0.9) ?? -Infinity), pathHi[0] + room),
              Math.min(Math.max(pathHi[1], q(py, 0.9) ?? -Infinity), pathHi[1] + room)];
  const span = Math.max(hi[0] - lo[0], hi[1] - lo[1], 1e-6);
  const W = 1000, pad = 40;
  const s = (W - 2 * pad) / span;
  const H = Math.max(240, (hi[1] - lo[1]) * s + 2 * pad);
  const X = (x) => pad + (x - lo[0]) * s;
  const Y = (y) => H - pad - (y - lo[1]) * s;   // north up
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const dots = (pts, cls) => {
    const d = pts.filter((p) => X(p[0]) > -50 && X(p[0]) < W + 50 && Y(p[1]) > -50 && Y(p[1]) < H + 50)
      .map((p) => `M${X(p[0]).toFixed(1)} ${Y(p[1]).toFixed(1)}h0`).join("");
    if (d) svg.append(svgEl("path", { d, class: cls }));
  };
  dots(rep.points, "r-points");
  if ($("report-dropped").checked) dots(rep.dropped || [], "r-dropped");
  const kept = frames.filter((f) => f.status !== "removed");
  if (kept.length > 1) {
    svg.append(svgEl("polyline", { class: "r-path", points: kept.map((f) => `${X(f.x).toFixed(1)},${Y(f.y).toFixed(1)}`).join(" ") }));
  }
  for (const f of frames) {
    const g = svgEl("g", { class: `r-frame r-${f.status}`, "data-key": f.key });
    const cx = X(f.x), cy = Y(f.y);
    if (f.from) {
      g.append(svgEl("line", { x1: X(f.from[0]), y1: Y(f.from[1]), x2: cx, y2: cy, class: "r-move" }));
      g.append(svgEl("circle", { cx: X(f.from[0]), cy: Y(f.from[1]), r: 5, class: "r-was" }));
    }
    if (f.status === "removed") {
      g.append(svgEl("path", { d: `M${cx - 6} ${cy - 6}l12 12M${cx + 6} ${cy - 6}l-12 12`, class: "r-cross" }));
    } else {
      g.append(svgEl("circle", { cx, cy, r: f.status === "ok" ? 4 : 6, class: "r-dot" }));
    }
    const title = svgEl("title", {});
    title.textContent = `${f.key} · ${fmtTime(f.time, 1)}${f.reason ? " · " + f.reason : ""}`;
    g.append(title);
    svg.append(g);
  }
  if (kept.length) {
    const t = svgEl("text", { x: X(kept[0].x) + 9, y: Y(kept[0].y) - 9, class: "r-label" });
    t.textContent = "start";
    svg.append(t);
  }
  // list and facts
  const list = $("report-list");
  list.replaceChildren();
  const notable = rep.frames.filter((f) => f.status !== "ok");
  if (!notable.length) {
    const li = document.createElement("li");
    li.className = "r-none";
    li.textContent = `All ${rep.frames.length} frames fit. Nothing was changed.`;
    list.append(li);
  }
  for (const f of notable) {
    const li = document.createElement("li");
    li.dataset.key = f.key;
    li.dataset.status = f.status;
    li.tabIndex = 0;
    const head = document.createElement("b");
    head.textContent = `${f.key} · ${fmtTime(f.time, 1)} · ${STATUS_WORD[f.status] || f.status}`;
    const why = document.createElement("span");
    why.textContent = f.reason;
    li.append(head, why);
    const hot = (on) => svg.querySelector(`[data-key="${f.key}"]`)?.classList.toggle("hot", on);
    li.addEventListener("mouseenter", () => hot(true));
    li.addEventListener("mouseleave", () => hot(false));
    li.addEventListener("focus", () => hot(true));
    li.addEventListener("blur", () => hot(false));
    list.append(li);
  }
  const facts = [];
  facts.push(["Orientation", rep.orientation || "no orientation data in the recording; path and points only"]);
  if (rep.lean_max != null) facts.push(["Bending", `leans at most ${rep.lean_max.toFixed(1)}° over the walk`]);
  if (rep.cloud) {
    const n = Object.values(rep.cloud.removed || {}).reduce((a, b) => a + b, 0);
    facts.push(["Points", n ? `${nf.format(n)} of ${nf.format(rep.cloud.total)} removed: ` +
      Object.entries(rep.cloud.removed).map(([k, v]) => `${nf.format(v)} ${k}`).join(", ") : `all ${nf.format(rep.cloud.total)} kept`]);
  }
  facts.push(["Top view", `“up” ${rep.up}`]);
  const dl = $("report-facts");
  dl.replaceChildren();
  for (const [k, v] of facts) {
    const dt = document.createElement("dt"); dt.textContent = k;
    const dd = document.createElement("dd"); dd.textContent = v;
    dl.append(dt, dd);
  }
  const placed = rep.frames.filter((f) => f.status === "placed").length;
  const removed = rep.frames.filter((f) => f.status === "removed").length;
  $("report-sum").textContent = `${rep.frames.length} frames · ${placed} placed again · ${removed} removed`;
}
function setReportOpen(open) {
  if (open) { setLog(false); setTimingsOpen(false); }
  $("report-drawer").hidden = !open;
  $("btn-report").setAttribute("aria-expanded", String(open));
  if (open) drawReport();
}
$("btn-report").addEventListener("click", () => setReportOpen($("report-drawer").hidden));
$("btn-close-report").addEventListener("click", () => { setReportOpen(false); $("btn-report").focus(); });
$("report-dropped").addEventListener("change", drawReport);

function setLog(open) {
  if (open && !$("report-drawer").hidden) setReportOpen(false);
  if (open && !$("timings-drawer").hidden) setTimingsOpen(false);
  $("log-drawer").hidden = !open;
  $("btn-log").setAttribute("aria-expanded", String(open));
  if (open) { $("log").scrollTop = $("log").scrollHeight; clearUnread(); }
}
$("btn-log").addEventListener("click", () => setLog($("log-drawer").hidden));
$("btn-close-log").addEventListener("click", () => { setLog(false); $("btn-log").focus(); });
addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || document.querySelector(":popover-open")) return;
  if (!$("log-drawer").hidden) setLog(false);
  if (!$("report-drawer").hidden) setReportOpen(false);
  if (!$("timings-drawer").hidden) setTimingsOpen(false);
});
function setTimingsOpen(open) {
  if (open) { setLog(false); setReportOpen(false); }
  $("timings-drawer").hidden = !open;
  $("btn-timings").setAttribute("aria-expanded", String(open));
}
function setTimings(t) {
  $("timings").textContent = t ? t.text : "";
  $("btn-timings").hidden = !t;
  if (!t) setTimingsOpen(false);
}
$("btn-timings").addEventListener("click", () => setTimingsOpen($("timings-drawer").hidden));
$("btn-close-timings").addEventListener("click", () => { setTimingsOpen(false); $("btn-timings").focus(); });
$("btn-copy-timings").addEventListener("click", () => {
  navigator.clipboard.writeText($("timings").textContent).then(() => toast("Timings copied."), () => toast("Could not copy."));
});
$("log-verbose").addEventListener("change", rebuildLog);
$("btn-copy-log").addEventListener("click", () => {
  navigator.clipboard.writeText(state.log.map((l) => l.msg).join("\n")).then(() => toast("Log copied."), () => toast("Could not copy."));
});
$("btn-folder").addEventListener("click", () => api("/api/open", { path: $("project").value.trim() }).catch((e) => toast(e.message)));
$("btn-train").addEventListener("click", () => run(["train"]));
$("btn-save-tools").addEventListener("click", saveTools);

document.addEventListener("keydown", (e) => {
  if (e.target.closest("input, select, textarea") || e.metaKey || e.ctrlKey) return;
  if (e.key === "b" || e.key === "B") setTool("paint");
  else if (e.key === "e" || e.key === "E") setTool("erase");
  else if (e.key === "v" || e.key === "V") setTool("look");
  else if (e.key === "[" || e.key === "]") {
    const v = Math.max(6, Math.min(200, state.brush + (e.key === "]" ? 8 : -8)));
    $("brush").value = v; state.brush = v; $("brush-out").textContent = v;
  }
});

/* ---------------------------------------------------------------- recording details */
// - popover with camera settings read from the file
const details = { path: null, el: $("details") };

function placeDetails() {
  const r = $("btn-info").getBoundingClientRect();
  const w = details.el.offsetWidth || 440;
  details.el.style.left = `${Math.max(12, Math.min(r.left, innerWidth - w - 12))}px`;
  details.el.style.top = `${r.bottom + 6}px`;
}

function dl(rows) {
  const list = document.createElement("dl");
  for (const [k, v] of rows) {
    if (v == null || v === "") continue;
    const dt = document.createElement("dt"); dt.textContent = k;
    const dd = document.createElement("dd");
    if (v instanceof Node) dd.append(v); else dd.textContent = v;
    list.append(dt, dd);
  }
  return list;
}
function section(title, ...children) {
  const sec = document.createElement("section");
  const h = document.createElement("h2"); h.textContent = title;
  sec.append(h, ...children);
  return sec;
}
function setting(sm, unitWord) {
  const span = document.createElement("span");
  if (!sm) { span.textContent = "not recorded"; return span; }
  const mode = document.createElement("span");
  mode.className = sm.fixed ? "mode fixed" : "mode";
  mode.textContent = sm.fixed ? "Fixed" : "Auto";
  span.append(mode, sm.fixed ? sm.value : `${sm.min} – ${sm.max}`);
  if (!sm.fixed) {
    const sub = document.createElement("small");
    sub.textContent = ` · mostly ${sm.value} (${Math.round(sm.share_common * 100)} %), changed ${nf.format(sm.changes)}×`;
    span.append(sub);
  }
  return span;
}
function renderDetails(d) {
  const el = details.el;
  el.replaceChildren();
  const f = d.file, v = d.video, c = d.camera;
  const when = f.recorded ? new Date(f.recorded).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }) : null;
  el.append(section("Recording", dl([
    ["File", f.name],
    ["Recorded", when],
    ["Camera", f.device],
    ["Duration", `${fmtTime(v.duration, 1)} · ${nf.format(v.frames)} frames at ${Math.round(v.fps)} fps`],
    ["Video", `${v.size} · ${v.codec} · ${v.bit_depth}-bit`],
    ["Data rate", f.bitrate_mbps ? `${f.bitrate_mbps} Mbit/s · ${(f.size_bytes / 1e9).toFixed(2)} GB` : null],
    ["Audio", d.audio],
  ])));
  if (c) {
    const sec = section("Exposure and colour", dl([
      ["ISO", setting(c.iso)],
      ["Shutter", setting(c.shutter)],
      ["White balance", setting(c.wb)],
      ["Exposure range", c.exposure_range_stops != null ? `${c.exposure_range_stops} stops between darkest and brightest setting` : null],
      ["Both lenses", c.lenses_same_share >= 0.999 ? "always the same ISO and shutter"
        : `same ISO and shutter in ${Math.round(c.lenses_same_share * 100)} % of frames`],
    ]));
    const auto = [c.iso, c.shutter].some((x) => x && !x.fixed);
    const advice = document.createElement("p");
    advice.className = "advice";
    advice.textContent = auto
      ? `Exposure was automatic. The tool evens this out (Frames → Even out exposure), but splats come out cleaner when ISO and shutter are locked in the camera's manual (PRO) mode${c.wb && !c.wb.fixed ? ", with a fixed white balance" : ""}.`
      : (c.wb && !c.wb.fixed ? "Exposure was locked. White balance was automatic; locking it as well keeps colours the same in every frame." : "ISO, shutter and white balance were all locked: ideal for splats.");
    sec.append(advice);
    el.append(sec);
  } else {
    el.append(section("Exposure and colour", dl([["Settings", "not found in this file"]])));
  }
  const lensRows = [["Calibration", d.calibrated ? "read from the file" : "not found, a generic model is used"]];
  (d.lenses || []).forEach((L, i) => lensRows.push([i === 0 ? "Front lens" : "Back lens",
    `f ${L.fx} px · centre ${L.cx}, ${L.cy}`]));
  if (c && c.imu_per_frame) lensRows.push(["Motion sensor", `${c.imu_per_frame} orientation samples per frame`]);
  el.append(section("Lenses and sensors", dl(lensRows)));
}

details.el.addEventListener("toggle", async (e) => {
  if (e.newState !== "open" || !state.info) return;
  placeDetails();
  const path = state.info.path;
  if (details.path === path) return;
  details.el.replaceChildren();
  const wait = document.createElement("p");
  wait.className = "loading";
  wait.textContent = "Reading the recording's settings…";
  details.el.append(wait);
  try {
    const d = await api("/api/details", { path });
    if (state.info && state.info.path === path) { renderDetails(d); details.path = path; placeDetails(); }
  } catch (err) {
    wait.textContent = `Could not read the details: ${err.message}`;
  }
});
addEventListener("resize", () => { if (details.el.matches(":popover-open")) placeDetails(); });

/* ---------------------------------------------------------------- help (i buttons) */
// - one shared popover; texts are fixed HTML written below
// [anchor, title, paragraphs]; anchor: "#id" = the field holding that control, "legend:Name" or "summary:Name".
// Texts are fixed HTML written here, never user input.
const HELP = [
  ["#osv-path", "Recording", [
    "The recording from the DJI Osmo 360. An OSV holds both fisheye lenses as separate video tracks plus each lens's factory calibration, so nothing has to be stitched or calibrated.",
    "Open it with <b>Browse</b>, the <b>Open…</b> button, or paste the path.",
    "Ordinary videos (phone, action cam) work too: one view per frame, and COLMAP estimates the lens from the footage."]],
  ["#project", "Project folder", [
    "Everything the run produces goes here: the pinhole images, masks, the COLMAP model in <b>sparse/0</b> and the trainer output in <b>splat</b>.",
    "Left empty, a folder named after the recording is created next to the OSV. Pick an existing project to re-run only some stages."]],
  ["#fps", "Frames per second", [
    "How many moments per second of video become pictures. <b>1–2</b> is plenty at walking speed; more helps where the camera turns quickly.",
    "Every frame becomes one image per view, so this multiplies the image count and the COLMAP time."]],
  ["#candidates", "Pick sharpest of", [
    "For each output frame, this many neighbouring frames are decoded and the sharpest one is kept. That reduces motion blur.",
    "Only used when every frame is decoded. Keyframes only has nothing to choose from."]],
  ["#start", "Start", [
    "Where in the video to begin, as <b>m:ss</b> or seconds. Empty means the beginning.",
    "Scrub the preview and use <b>Set start here</b> to skip setting the camera down or walking off."]],
  ["#end", "End", [
    "Where in the video to stop, as <b>m:ss</b> or seconds. Empty means the end of the recording.",
    "<b>Set end here</b> under the preview fills it in."]],
  ["#frame-source", "Frame source", [
    "<b>Keyframes only:</b> the camera stores one complete picture per second. Decoding only those is about 4× faster, but allows at most one frame per second and no sharpness picking.",
    "<b>Every frame:</b> decodes the whole video. Any frame rate, with the sharpest of several candidates kept.",
    "<b>By movement:</b> uses the motion data the camera records (Osmo 360). While walking, <b>Per second</b> frames per second; while standing none; while turning one per 30° (an ordinary camera: 15°), also between keyframes. For very fast turns. Decodes the whole video, so it is slower, and the frames between keyframes are a little softer.",
    "<b>Auto:</b> keyframes up to one per second, every frame above that. With the camera's motion data (Osmo 360), keyframes taken while you stood still are left out: the same spot adds nothing, and it saves COLMAP time."]],
  ["#match-exposure", "Even out exposure over time", [
    "Auto exposure changes the shutter a lot during a walk, so the same wall looks brighter or darker depending on where the camera pointed.",
    "The file records ISO and shutter for every frame. Each frame is brought to the median exposure of the chosen range, at most ±2 stops. The preview stays uncorrected.",
    "When you open a recording, this is switched on if its exposure changes and off if it stays the same. You can change it afterwards."]],
  ["#match-lenses", "Match back lens to front lens", [
    "The back lens comes out a few percent darker than the front, even with identical exposure.",
    "The difference is measured per frame in the narrow strip both lenses see and corrected, so the splat shows no brightness seam."]],
  ["#colour", "Colour profile of the recording", [
    "Tell the tool how the video was filmed, so colours and the brightness correction come out right.",
    "<b>D-Log M → Rec.709:</b> applies DJI's official LUT (downloaded once from DJI). <b>Normal colours:</b> no conversion; the recommended way to film for splats. <b>D-Log M, keep flat:</b> to grade later yourself. <b>Own .cube LUT:</b> any other LUT."]],
  ["#lut", "LUT file", [
    "A <b>.cube</b> colour lookup table applied to every frame before the views are cut out."]],
  ["legend:Views", "Views", [
    "Each fisheye lens is cut into several flat pinhole pictures, the kind COLMAP and the trainers expect.",
    "<b>Light:</b> 3 per lens. <b>Standard:</b> 5 per lens, right for most scenes. <b>Dense:</b> 9 per lens with the diagonals; use it when COLMAP places less than about 60 % of the images.",
    "The chips below show how much of each view stays visible after the mask."]],
  ["#lenses", "Lenses", [
    "<b>Both</b> uses the full 360°. <b>Front only</b> or <b>Back only</b> writes just that lens's views, so you can stand behind the camera and stay out of the splat entirely.",
    "The preview darkens the half that is left out: the front lens is the middle, the back lens the left and right edges."]],
  ["#size", "Image size", [
    "Width and height in pixels of each pinhole view. Larger keeps finer detail but makes COLMAP and training slower and uses more disk space."]],
  ["#min-keep", "Skip views masked over", [
    "A view that is mostly covered by the mask (for example the one looking straight down at you) adds little and can confuse COLMAP.",
    "Views where more than this share is masked are not written at all."]],
  ["#mapper", "Mapper", [
    "How COLMAP works out where every picture was taken.",
    "<b>Global:</b> solves all poses at once. Fast, and the right choice for most walks. <b>Incremental:</b> adds pictures one by one. Slower, but often gets further when the global mapper places too few images."]],
  ["#matcher", "Matching", [
    "Which pairs of pictures COLMAP compares to find shared points.",
    "<b>Video pairs:</b> only neighbouring frames, and only views looking in similar directions. The fastest. <b>Every pair:</b> compares everything with everything. Finds more connections, but can take very long: the time grows with the square of the image count.",
    "The menu shows how much longer than Video pairs it takes, counted from the image pairs of the current settings.",
    "<b>Ghosts or doubled objects in the splat?</b> Try Every pair. Video pairs never compares the front lens with the back lens a few frames apart, or a place you walk past twice, so those views are only loosely tied together."]],
  ["#colmap-device", "Compute on", [
    "<b>GPU if usable</b> uses an NVIDIA card with the COLMAP CUDA build when the build supports the card, and falls back to the CPU automatically otherwise.",
    "<b>CPU only</b> skips the GPU from the start. On the CPU, COLMAP uses at most 4096 features per image, about 5x faster for the same result."]],
  ["#pose-check", "Check camera poses and points", [
    "After COLMAP, checks every frame's pose, so no frame with a wrong pose ends up as an offset in the splat: its orientation against the one the camera recorded itself (Osmo 360, other DJI cameras, GoPro, phones that store it), its position against the camera path, and how many of COLMAP's points hold it, and how sharp it is. With an Osmo 360 recording it also finds a model that bends over the walk. Afterwards it removes doubtful points, so training does not start from them. The <b>Pose check</b> button below shows what it did.",
    "A wrong frame is placed again on its own; if it is still wrong, it is removed. When the path breaks into two parts, the smaller part is removed. Removed frames move to <b>images_removed</b>, with the reason in <b>removed_frames.txt</b>, and come back on the next COLMAP run.",
    "Untick it to keep the model exactly as COLMAP made it."]],
  ["#trainer", "Trainer", [
    "The program that trains the Gaussian splat from the COLMAP project.",
    "<b>Brush</b> runs on any GPU (Metal on macOS) and shows the splat while it trains. <b>LichtFeld Studio</b> needs an NVIDIA GPU."]],
  ["#steps", "Steps", [
    "How long the trainer optimises. 30,000 is a good default; fewer steps finish sooner with less detail.",
    "Brush also saves a result halfway."]],
  ["#max-res", "Training resolution", [
    "Images are scaled down to this size for training. <b>1024 px</b> makes Brush about 4× faster, at the cost of fine detail. <b>Full</b> uses the image size from Views."]],
  ["legend:Run these stages", "Run these stages", [
    "Every stage can run on its own and reuses what is already in the project folder.",
    "Untick <b>Frames</b> to re-run only COLMAP with other settings, or untick Frames and COLMAP to only start training."]],
  ["summary:Programs", "Programs", [
    "Where FFmpeg, COLMAP, Brush and LichtFeld Studio were found, and which version. Enter a path to use a different copy.",
    "The command lines below start the trainers. Placeholders: <b>{exe}</b> program, <b>{data}</b> project folder, <b>{out}</b> output, <b>{steps}</b>, <b>{half}</b> half the steps, <b>{maxres}</b> training resolution. If a trainer rejects a flag after an update, check its <b>--help</b> and adjust."]],
];

const help = { el: $("help"), btn: null };
function helpHost(anchor) {
  if (anchor.startsWith("#")) {
    const ctl = $(anchor.slice(1));
    return ctl && (ctl.closest(".check") || ctl.closest(".field"));
  }
  const [tag, name] = anchor.split(":");
  return [...document.querySelectorAll(tag)].find((e) => e.textContent.trim() === name);
}
function placeHelp() {
  const r = help.btn.getBoundingClientRect();
  const w = help.el.offsetWidth || 340, h = help.el.offsetHeight || 200;
  help.el.style.left = `${Math.max(12, Math.min(r.left - 12, innerWidth - w - 12))}px`;
  const below = r.bottom + 6;
  help.el.style.top = `${below + h > innerHeight - 12 ? Math.max(12, r.top - h - 6) : below}px`;
}
function showHelp(btn, title, paras) {
  if (help.btn === btn && help.el.matches(":popover-open")) { help.el.hidePopover(); return; }
  $("help-title").textContent = title;
  $("help-body").innerHTML = paras.map((t) => `<p>${t}</p>`).join("");
  if (help.btn) help.btn.setAttribute("aria-expanded", "false");
  help.btn = btn;
  btn.setAttribute("aria-expanded", "true");
  if (!help.el.matches(":popover-open")) help.el.showPopover();
  placeHelp();
}
help.el.addEventListener("toggle", (e) => {
  if (e.newState === "closed" && help.btn) help.btn.setAttribute("aria-expanded", "false");
});
addEventListener("resize", () => { if (help.el.matches(":popover-open")) placeHelp(); });
// the popover is fixed; close it when the settings scroll away under it
for (const target of [document.querySelector(".panel"), window]) {
  target.addEventListener("scroll", () => { if (help.el.matches(":popover-open")) help.el.hidePopover(); }, { passive: true });
}
for (const [anchor, title, paras] of HELP) {
  const host = helpHost(anchor);
  if (!host) continue;
  // a <span>, not a <button>: a button inside a <label> would become the label's control
  const i = document.createElement("span");
  i.className = "info"; i.textContent = "i"; i.tabIndex = 0;
  i.setAttribute("role", "button"); i.setAttribute("aria-label", `About ${title}`); i.setAttribute("aria-expanded", "false");
  // preventDefault: no label activation (checkbox toggle) and no <details> toggle
  const open = (e) => { e.preventDefault(); e.stopPropagation(); showHelp(i, title, paras); };
  let wasOpen = false;
  i.addEventListener("pointerdown", () => { wasOpen = help.btn === i && help.el.matches(":popover-open"); });
  i.addEventListener("click", (e) => {
    if (wasOpen) { e.preventDefault(); e.stopPropagation(); wasOpen = false; if (help.el.matches(":popover-open")) help.el.hidePopover(); return; }
    open(e);
  });
  i.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") open(e); });
  const text = [...host.childNodes].find((n) => n.nodeType === 3 && n.textContent.trim());
  if (text && host.classList.contains("field")) {
    // keep the label text and its icon on one line above the control
    const head = document.createElement("span");
    head.className = "field-head";
    text.replaceWith(head);
    head.append(text.textContent.trim(), i);
  } else host.append(i);
}

/* ---------------------------------------------------------------- update from a release zip */
// - the zip goes to the server, which says what it holds; installing restarts the server,
//   and the page reloads once the new version answers
function updateMsg(text, kind) {
  $("update-msg").textContent = text;
  if (kind) $("update-msg").dataset.kind = kind; else delete $("update-msg").dataset.kind;
}
$("version").addEventListener("click", () => {
  $("update-current").textContent = state.status ? state.status.version : "";
  $("update").togglePopover();
});
$("update-file").addEventListener("change", async () => {
  const f = $("update-file").files[0];
  $("btn-update").hidden = true;
  if (!f) return;
  $("update-file-name").textContent = f.name;
  updateMsg("Checking the zip…");
  try {
    const r = await fetch("/api/update/upload", { method: "POST", headers: { "Content-Type": "application/zip" }, body: f });
    const info = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(info.error || `${r.status} ${r.statusText}`);
    if (info.newer) {
      updateMsg(`Version ${info.version}, newer than ${info.current}.`, "ok");
      $("btn-update").textContent = "Install and restart";
    } else {
      updateMsg(info.same ? `This is version ${info.version}, the one already installed.`
                          : `Version ${info.version} is older than ${info.current}. Installing it goes back.`, "warn");
      $("btn-update").textContent = info.same ? "Install again" : "Go back to this version";
    }
    $("btn-update").hidden = false;
  } catch (e) {
    updateMsg(e.message, "error");
  }
  $("update-file").value = "";
});
$("btn-update").addEventListener("click", async () => {
  const running = state.jobState && state.jobState.status === "running";
  if (running) { updateMsg("A run is still going. Let it finish or cancel it, then update.", "error"); return; }
  $("btn-update").disabled = true;
  updateMsg("Installing…");
  try {
    const res = await api("/api/update/apply", {});
    if (!res.restart) {
      updateMsg(`Installed ${res.to}. Close Roundworks and start it again to use it.`, "ok");
      return;
    }
    updateMsg(`Installed ${res.to}. Restarting…`);
    const deadline = Date.now() + 90000;
    const wait = async () => {
      try {
        const st = await api("/api/status");
        if (st.version !== res.from) { sessionStorage.setItem("roundworks-updated", st.version); location.reload(); return; }
        if (st.update && st.update.last && st.update.last.result === "rolled back") {
          updateMsg(`${res.to} did not start, so ${res.from} was put back.`, "error");
          $("btn-update").disabled = false;
          return;
        }
      } catch (e) { /* restarting */ }
      if (Date.now() < deadline) setTimeout(wait, 1000);
      else updateMsg("Roundworks did not come back. Start it again with the launcher.", "error");
    };
    setTimeout(wait, 1500);
  } catch (e) {
    updateMsg(e.message, "error");
    $("btn-update").disabled = false;
  }
});
function announceUpdate(st) {
  // say once what the last update did
  if (sessionStorage.getItem("roundworks-updated") === st.version) {
    sessionStorage.removeItem("roundworks-updated");
    toast(`Updated to ${st.version}.`);
    return;
  }
  const last = st.update && st.update.last;
  if (!last || last.result !== "rolled back") return;
  const key = `${last.result}:${last.from}:${last.to}`;
  if (localStorage.getItem("roundworks-update-seen") === key) return;
  localStorage.setItem("roundworks-update-seen", key);
  toast(`${last.to} did not start, so ${last.from} was put back.`);
}

/* ---------------------------------------------------------------- boot */
// - load status, restore last session
(async function boot() {
  try {
    state.status = await api("/api/status");
  } catch (e) {
    $("facts").textContent = "Server not reachable";
    document.querySelector(".empty-title").textContent = "The local server is not running";
    document.querySelector(".empty-text").textContent = "Start Roundworks again with the launcher (Start Roundworks.command on macOS, .bat on Windows), then reload this page.";
    $("btn-open-empty").textContent = "Reload";
    const rb = $("btn-open-empty").cloneNode(true);
    $("btn-open-empty").replaceWith(rb);
    rb.addEventListener("click", () => location.reload());
    $("btn-open").disabled = true;
    return;
  }
  $("version").textContent = `v${state.status.version}`;
  announceUpdate(state.status);
  renderTools();
  const saved = loadLocal();
  applyOptions(saved.options);
  if (saved.project) { $("project").value = saved.project; $("project").dataset.auto = "0"; }
  // reopen the last recording, unless the user already opened one while the page was starting
  if (saved.path && !openSeq) { $("osv-path").value = saved.path; await openPath(saved.path, { quiet: true }); }
  if (!state.info && $("project").value) refreshProject();
  updateNotes();
  updateRunButton();
  // reattach to a run that is still going (page reload)
  const jobs = await api("/api/jobs").catch(() => ({ running: [] }));
  if (jobs.running.length) {
    state.job = { id: jobs.running[0].id, since: 0 };
    poll();
  }
})();
