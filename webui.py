#!/usr/bin/env python3

# Copyright (c) 2025 Ryan Lush <ryan.lush@gmail.com>
#
# Free for personal, educational, and open-source use.
# Commercial use requires written permission from the author.
# Contact: ryan.lush@gmail.com
"""
webui.py — the browser UI, kept out of hailo_tracker.py so the pipeline code
stays readable. Single self-contained page: no CDN, no build step, works on a
Pi with no internet.

The stage is built from the camera list the server injects, so one camera or
four is a layout difference rather than a code change.
"""

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Hailo Tracker</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root {
    --bg: #0d0f12; --panel: #161a1f; --line: #262c34;
    --fg: #e6e9ed; --dim: #7d8794; --accent: #24d67c; --warn: #ffb020;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: var(--bg); color: var(--fg);
         font: 13px/1.5 ui-monospace, SFMono-Regular, Menlo, monospace; }

  header { display: flex; align-items: center; gap: 14px; flex-wrap: wrap;
           padding: 10px 14px; background: var(--panel);
           border-bottom: 1px solid var(--line); position: sticky; top: 0; z-index: 10; }
  header h1 { font-size: 14px; color: var(--accent); white-space: nowrap; }
  .pill { font-size: 11px; color: var(--dim); border: 1px solid var(--line);
          border-radius: 99px; padding: 2px 9px; white-space: nowrap; }
  .pill b { color: var(--fg); font-weight: 600; }
  .spacer { margin-left: auto; }
  .mismatch { color: var(--warn, #e0a030); }
  .dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block;
         background: var(--accent); vertical-align: middle; margin-right: 5px; }
  .dot.stale { background: #e2534a; }

  /* The page is a workspace the height of the window: the view panels fill
     everything left of the settings column, and that column scrolls on its
     own. Nothing below the panels, so no dead space under the video. */
  html, body { height: 100%; }
  body { display: flex; flex-direction: column; overflow: hidden; }
  header { flex: none; }
  main { flex: 1; min-height: 0; display: grid;
         grid-template-columns: minmax(0, 1fr) 340px; gap: 10px; padding: 10px; }
  body.noside main { grid-template-columns: minmax(0, 1fr); }
  body.noside aside { display: none; }

  /* The view panels: every camera plus the lidar, each switchable from the
     header. layoutViews() picks the arrangement that gives the pictures the
     most area in the current window and sets the grid template inline. */
  .stages { display: grid; gap: 10px; min-height: 0; min-width: 0; }
  .stages .empty-views { grid-column: 1 / -1; display: flex; align-items: center;
            justify-content: center; color: var(--dim); border: 1px dashed var(--line);
            border-radius: 6px; }

  .stage { background: #000; border: 1px solid var(--line); border-radius: 6px;
           overflow: hidden; display: flex; flex-direction: column;
           min-width: 0; min-height: 0; }
  .stage.hidden { display: none; }
  /* The picture takes whatever height the caption bar leaves. A stream that
     never delivers still has its box, so a dead camera shows "no signal" in a
     panel of the right size rather than collapsing to nothing. */
  .shot { position: relative; background: #000; flex: 1; min-height: 0; }
  .stage img { position: absolute; inset: 0; width: 100%; height: 100%;
               object-fit: contain; display: block; background: #000; cursor: zoom-in; }
  .stage canvas.lidar { position: absolute; inset: 0; width: 100%; height: 100%;
                        display: block; background: #080b0e; cursor: crosshair; }

  /* Full screen: one panel (its full button or a double-click) or all shown
     panels at once (header full button). Esc leaves. */
  .stage:fullscreen { border: 0; border-radius: 0; }
  .stage:fullscreen img { cursor: zoom-out; }
  .stages:fullscreen { background: #000; gap: 2px; padding: 0; }
  .stages:fullscreen .stage { border: 0; border-radius: 0; }

  .viewbar { display: flex; gap: 4px; align-items: center; }
  .viewbar .lbl { font-size: 11px; color: var(--dim); margin-right: 2px; }
  .vbtn { font-size: 11px; padding: 3px 9px; border-radius: 99px; color: var(--dim); }
  .vbtn.on { color: var(--accent); border-color: var(--accent); }
  #sideBtn.on { color: var(--accent); border-color: var(--accent); }

  /* Narrow screens (a phone): back to a normal scrolling page, panels
     stacked at a fixed height, settings underneath. */
  @media (max-width: 900px) {
    body { overflow: auto; display: block; height: auto; }
    main { grid-template-columns: 1fr; }
    .stages { grid-template-columns: 1fr !important; grid-template-rows: none !important; }
    .stage { height: 62vw; min-height: 240px; grid-column: auto !important; grid-row: auto !important; }
    .stage.lidar-stage { height: 92vw; }
  }
  .dead { position: absolute; inset: 0; display: none; flex-direction: column;
          align-items: center; justify-content: center; gap: 6px;
          color: #e2534a; text-align: center; padding: 16px; font-size: 12px; }
  .dead b { font-size: 13px; letter-spacing: .08em; text-transform: uppercase; }
  .dead span { color: var(--dim); max-width: 32ch; line-height: 1.5; }
  .stage.stalled .dead { display: flex; }
  .badge.bad { color: #e2534a; border-color: #e2534a; }

  /* The identity bar goes ABOVE the picture, not below it. A caption under a
     dead camera's zero-height image lands directly on top of the *next*
     camera's picture and reads as its label — which is exactly how the imx477
     appeared to be labelling the imx708's stream. */
  .cap { display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
         padding: 6px 9px; background: var(--panel);
         border-bottom: 1px solid var(--line); font-size: 11px; color: var(--dim); }
  .cap .who { color: var(--fg); font-weight: 600; }
  .cap .sensor { color: var(--dim); }
  .cap .num { color: var(--fg); }
  .cap .spacer { margin-left: auto; }
  .badge { font-size: 10px; letter-spacing: .06em; text-transform: uppercase;
           border: 1px solid var(--line); border-radius: 99px; padding: 1px 7px; }
  .badge.on { color: var(--accent); border-color: var(--accent); }
  .badge.off { color: var(--dim); }
  .cap button { font-size: 10px; padding: 2px 7px; }

  aside { display: flex; flex-direction: column; gap: 10px; min-height: 0;
          overflow-y: auto; padding-right: 2px; }
  aside .card { flex: none; }
  .cap .val { color: var(--fg); }
  .cap.one { flex-wrap: nowrap; white-space: nowrap; }
  .cap.one .info { display: flex; gap: 8px; min-width: 0; overflow: hidden;
                   text-overflow: ellipsis; flex: 1 1 auto; }
  .cap.one .info > * { flex: none; }
  .cap.one .btns { display: flex; gap: 6px; align-items: center; flex: none; }
  .cap .lidwarn { color: #e2534a; }
  .card { background: var(--panel); border: 1px solid var(--line);
          border-radius: 6px; padding: 12px; }
  .card h2 { font-size: 11px; letter-spacing: .09em; text-transform: uppercase;
             color: var(--dim); margin-bottom: 10px; font-weight: 600; }

  label.row { display: flex; align-items: center; justify-content: space-between;
              gap: 8px; padding: 4px 0; cursor: pointer; }
  label.row span { color: var(--dim); }
  input[type=checkbox] { accent-color: var(--accent); width: 15px; height: 15px; cursor: pointer; }
  input[type=text], input[type=number] {
      background: #0d1116; color: var(--fg); border: 1px solid var(--line);
      border-radius: 4px; padding: 6px 8px; font: inherit; }
  input[type=text] { width: 100%; }
  input[type=number] { width: 84px; text-align: right; }
  input[type=range] { accent-color: var(--accent); width: 150px; cursor: pointer; }
  input:focus { outline: none; border-color: var(--accent); }
  .hint { color: #4c545e; font-size: 10.5px; margin-top: 6px; }

  .chips { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 8px;
           max-height: 168px; overflow-y: auto; }
  .chip { font-size: 11px; padding: 3px 8px; border-radius: 99px; cursor: pointer;
          border: 1px solid var(--line); color: var(--dim); user-select: none;
          background: transparent; }
  .chip.on { color: #06110b; font-weight: 700; }

  select { background: #0d1116; color: var(--fg); border: 1px solid var(--line);
           border-radius: 4px; padding: 5px 6px; font: inherit; max-width: 152px; }
  select:focus { outline: none; border-color: var(--accent); }

  .camblock { border: 1px solid var(--line); border-radius: 5px; margin-bottom: 8px; }
  .camblock > summary { cursor: pointer; padding: 7px 9px; list-style: none;
                        display: flex; align-items: center; gap: 8px; }
  .camblock > summary::-webkit-details-marker { display: none; }
  .camblock > summary::before { content: '\25B8'; color: var(--dim); }
  .camblock[open] > summary::before { content: '\25BE'; }
  .camblock .body { padding: 2px 9px 9px; border-top: 1px solid var(--line); }
  .note { color: #4c545e; font-size: 10.5px; margin-top: 8px; line-height: 1.45; }

  button { font: inherit; background: #1e242b; color: var(--fg); cursor: pointer;
           border: 1px solid var(--line); border-radius: 4px; padding: 6px 10px; }
  button:hover { border-color: var(--accent); color: var(--accent); }
  .btn-row { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 10px; }

  table { width: 100%; border-collapse: collapse; font-size: 11.5px; }
  th { text-align: left; color: var(--dim); font-weight: 600; padding: 3px 0;
       border-bottom: 1px solid var(--line); }
  td { padding: 3px 0; border-bottom: 1px solid #1b2027; }
  td.num { text-align: right; color: var(--dim); }
  .empty { color: var(--dim); font-style: italic; padding: 6px 0; }

  .live { display: flex; flex-direction: column; gap: 3px; }
  .live div { display: flex; justify-content: space-between; }
  .live .k { color: var(--dim); }

  .toast { position: fixed; bottom: 16px; left: 50%; transform: translateX(-50%);
           background: var(--accent); color: #06110b; font-weight: 600;
           padding: 8px 16px; border-radius: 6px; opacity: 0;
           transition: opacity .25s; pointer-events: none; }
  .toast.show { opacity: 1; }
  footer { padding: 4px 0 8px; color: #4c545e; font-size: 11px; text-align: center; }
  footer a { color: #667; }
</style>
</head>
<body>

<header>
  <h1>&#x1F4F9; Hailo Tracker</h1>
  <span class="pill"><span class="dot" id="dot"></span><b id="hFps">–</b> fps total</span>
  <span class="pill"><b id="hMs">–</b> ms NPU</span>
  <span class="pill"><b id="hLive">0</b> tracked now</span>
  <span class="pill" id="hModel">–</span>
  <span class="spacer"></span>
  <span class="viewbar" id="viewBar" title="which panels to show"><span class="lbl">show</span></span>
  <button id="sideBtn" title="show or hide the settings column">settings</button>
  <button id="fullBtn" title="all shown panels full screen (Esc to leave)">full</button>
  <span class="pill" id="hUptime">–</span>
</header>

<main>
  <div class="stages" id="stages"></div>

  <aside>
    <div class="card">
      <h2>Cameras</h2>
      <div id="camRows"></div>
      <div class="hint">Detection is shared across cameras &mdash; one NPU, one
        class filter. Turning it on for a second camera halves the frames each
        one gets inferred on.</div>
    </div>

    <div class="card">
      <h2>Follow</h2>
      <div class="live">
        <div><span class="k">Bone link</span><span id="fLink">–</span></div>
        <div><span class="k">Bone battery</span><span id="fVolt">–</span></div>
        <div><span class="k">Bone control</span><span id="fCtl">–</span></div>
        <div><span class="k">Target</span><span id="fTarget">–</span></div>
        <div><span class="k">Command</span><span id="fCmd">–</span></div>
      </div>
      <label class="row"><span>Follow</span>
        <input type="checkbox" id="fEnabled"></label>
      <label class="row"><span>announce</span>
        <input type="checkbox" id="fAnnounce" title="play the class name on the Pi speaker when a new target is locked"></label>
      <label class="row"><span>announce_volume <span id="fVolVal" class="num"></span></span>
        <input type="range" id="fVolume" min="0" max="100" step="5"
               title="announcement level, percent; applied to each clip by robot-linkd"></label>
      <label class="row"><span>Classes, ranked</span>
        <input type="text" id="fClasses" placeholder="cat, dog, animal" autocomplete="off"></label>
      <label class="row"><span>rear_cameras</span>
        <input type="text" id="fRear" placeholder="1" autocomplete="off"
               title="camera indices that look backward: steer and drive are negated when following from one"></label>
      <div id="fFields"></div>
      <div class="hint">The Pi only proposes. The Bone applies it only while its
        Pi-drive gate is open and the stick is centred; no commands are sent
        while the Bone link is down. A higher-ranked class takes over from a
        lower one. <b>animal</b> = any animal. Picking a Follow camera turns
        detection on for it. Settings persist except Follow,
        which is always off after a restart.</div>
    </div>

    <div class="card">
      <h2>Detection</h2>
      <label class="row">
        <span>Confidence</span>
        <input type="number" id="conf" min="0.05" max="0.95" step="0.05" value="0.40">
      </label>

      <label class="row"><span>Labels</span>
        <input type="checkbox" id="showLabels" checked></label>
      <label class="row"><span>Track IDs</span>
        <input type="checkbox" id="showIds" checked></label>
      <label class="row"><span>Motion trails</span>
        <input type="checkbox" id="showTrails"></label>
      <label class="row"><span>Confirmed only</span>
        <input type="checkbox" id="confirmedOnly" checked></label>
      <label class="row"><span>Show ROI</span>
        <input type="checkbox" id="showRoi"></label>
    </div>

    <div class="card">
      <h2>Classes</h2>
      <input type="text" id="filter" placeholder="filter 80 classes…" autocomplete="off">
      <div class="chips" id="chips"></div>
      <div class="btn-row">
        <button id="btnAll">All</button>
        <button id="btnNone">None</button>
        <button id="btnPets">Pets</button>
        <button id="btnPeople">People</button>
      </div>
    </div>

    <div class="card">
      <h2>Live</h2>
      <div class="live">
        <div><span class="k">Frames</span><span id="sFrames">–</span></div>
        <div><span class="k">Dropped</span><span id="sDropped">–</span></div>
        <div><span class="k">Camera restarts</span><span id="sErrors">–</span></div>
        <div><span class="k">Total tracks</span><span id="sTracks">–</span></div>
      </div>
      <div class="btn-row">
        <button id="btnCsv">Export CSV</button>
      </div>
    </div>

    <div class="card" id="lidarCard">
      <h2>Lidar</h2>
      <div class="live">
        <div><span class="k">State</span><span id="lidState">–</span></div>
        <div><span class="k">Ahead &plusmn;15&deg;</span><span id="lidAhead">–</span></div>
        <div><span class="k">Nearest</span><span id="lidNear">–</span></div>
        <div><span class="k">RPM</span><span id="lidRpm">–</span></div>
        <div><span class="k">No return</span><span id="lidInvalid">–</span></div>
        <div><span class="k">Packets/s</span><span id="lidPkts">–</span></div>
        <div><span class="k">Checksum bad/s</span><span id="lidBad">–</span></div>
        <div><span class="k">Fresh points</span><span id="lidFresh">–</span></div>
      </div>
      <label class="row"><span>Plot range, mm</span>
        <input type="number" id="lidRange" min="500" max="12000" step="500" value="5000"></label>
      <div class="hint">The lidar panel is the top-down view: robot forward is
        up, rings every metre, each camera's field of view shaded. Scroll on it
        to zoom, hover for bearing and distance.</div>
      <div class="btn-row">
        <button id="lidStart">Start motor</button>
        <button id="lidStop">Stop motor</button>
      </div>
      <h2 style="margin-top:14px">Camera overlay</h2>
      <div id="lidCams"></div>
      <label class="row"><span>lidar_src</span>
        <select id="lidSrc">
          <option value="dist_med">dist_med</option>
          <option value="dist">dist</option>
        </select></label>
      <label class="row"><span>lidar_max_mm</span>
        <input type="number" id="lidMax" min="200" max="16000" step="100" value="5000"></label>
      <div class="hint">lidar_overlay draws the scan into that camera's picture:
        red near, blue at lidar_max_mm, nearest point in view labelled.
        dist_med is the median of the last few revolutions (steady, about
        half a second behind anything moving); dist is the newest revolution,
        raw. Where the scanner sits relative to each camera is set in that
        camera's block under Cameras (hfov, lidar_yaw, lidar_*_mm,
        cam_tilt).</div>
      <div class="hint">Served by the lidar daemon on this Pi, port 8081 &mdash;
        separate from the tracker, so it keeps working if either one is
        restarted. Distance is 14-bit millimetres; a sample the scanner flags
        as no-return reads 0 and is not plotted. RPM is counted from the scan
        itself, with the module's own figure in brackets. Nothing here steers
        the robot.</div>
    </div>

    <div class="card">
      <h2>Recent events</h2>
      <table>
        <thead><tr><th>Time</th><th>Cam</th><th>Object</th>
                   <th class="num">Dur</th><th class="num">Conf</th></tr></thead>
        <tbody id="events"><tr><td colspan="5" class="empty">waiting…</td></tr></tbody>
      </table>
    </div>

    <footer>
      <a href="/stats">stats</a> &middot; <a href="/events">events</a> &middot;
      <a href="/tracks">tracks</a> &middot; <a href="/cameras">cameras</a> &middot;
      <a href="/snapshot">snapshot</a> &middot;
      <a href="/metrics">metrics</a> &middot; <a href="/healthz">health</a>
    </footer>
  </aside>
</main>

<div class="toast" id="toast"></div>

<script>
const COCO = __COCO__;
const COLORS = __COLORS__;
let CAMERAS = __CAMERAS__;
let selected = new Set(__TRACKED__);
let detect = {};                 // camera index -> bool
let pushTimer = null;
let camsDirty = false;           // has the user actually touched a detect box?
let camSig = null;               // server's camera list, to notice it changing

CAMERAS.forEach(c => { detect[c.index] = !!c.detect; });

function toast(msg) {
  const t = document.getElementById('toast');
  t.textContent = msg; t.classList.add('show');
  setTimeout(() => t.classList.remove('show'), 1600);
}

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

// ---------- camera stages ----------
// Which panels are hidden, by key: 'cam0', 'cam1', ... and 'lidar'. Stored as
// the hidden set so a camera that appears later shows up by default.
let hiddenViews = new Set();
try { hiddenViews = new Set(JSON.parse(localStorage.getItem('ht_hidden') || '[]')); }
catch (e) { /* private mode or junk: show everything */ }
function saveHidden() {
  try { localStorage.setItem('ht_hidden', JSON.stringify([...hiddenViews])); } catch (e) {}
}
function viewKeys() {
  return CAMERAS.map(c => 'cam' + c.index).concat(['lidar']);
}
function viewName(key) {
  if (key === 'lidar') return 'lidar';
  const c = CAMERAS.find(c => 'cam' + c.index === key);
  return c ? c.name : key;
}

function renderViewBar() {
  const bar = document.getElementById('viewBar');
  bar.querySelectorAll('.vbtn').forEach(b => b.remove());
  viewKeys().forEach(k => {
    const b = el('button', 'vbtn' + (hiddenViews.has(k) ? '' : ' on'), viewName(k));
    b.onclick = () => {
      hiddenViews.has(k) ? hiddenViews.delete(k) : hiddenViews.add(k);
      saveHidden();
      renderViewBar();
      applyViews();
    };
    bar.appendChild(b);
  });
}

// Show/hide panels, and stop the MJPEG stream of a hidden camera so it costs
// the Pi nothing (an <img> with a live src keeps pulling frames even when not
// displayed).
function applyViews() {
  const box = document.getElementById('stages');
  box.querySelectorAll('.stage').forEach(s => {
    const hide = hiddenViews.has(s.dataset.view);
    s.classList.toggle('hidden', hide);
    const img = s.querySelector('img');
    if (img) {
      if (hide && img.getAttribute('src')) img.removeAttribute('src');
      if (!hide && !img.getAttribute('src')) img.src = img.dataset.src;
    }
  });
  let none = box.querySelector('.empty-views');
  const shown = box.querySelectorAll('.stage:not(.hidden)').length;
  if (!shown && !none) {
    none = el('div', 'empty-views', 'no panels shown — pick some with the show buttons above');
    box.appendChild(none);
  } else if (shown && none) none.remove();
  layoutViews();
}

// Choose the column count that gives the shown panels the most picture area
// in the space available. Cameras are about 16:9 or 4:3, the lidar plot is
// square, so with two cameras and the lidar a wide window gets one row of
// three, a squarer one two rows.
function layoutViews() {
  const box = document.getElementById('stages');
  const panels = [...box.querySelectorAll('.stage:not(.hidden)')];
  const n = Math.max(1, panels.length);
  const W = box.clientWidth, H = box.clientHeight;
  if (!W || !H) return;
  const aspects = panels.map(p => {
    if (p.dataset.view === 'lidar') return 1;
    const c = CAMERAS.find(c => 'cam' + c.index === p.dataset.view);
    return c && c.width && c.height ? c.width / c.height : 4 / 3;
  });
  const CAP = 30, GAP = 10;     // caption bar height, grid gap
  // Score = sum of log(area): every panel gets a fair share instead of the
  // square lidar plot swallowing the screen because it has the most area.
  const fit = (cw, ch, a) => { const w = Math.min(cw, ch * a); return Math.log(Math.max(1, w * (w / a))); };
  // Plain grid: every panel the same size, filled row by row.
  let best = { cols: 1, side: 0 }, bestArea = -Infinity;
  for (let cols = 1; cols <= n; cols++) {
    const rows = Math.ceil(n / cols);
    const cw = (W - GAP * (cols - 1)) / cols;
    const ch = (H - GAP * (rows - 1)) / rows - CAP;
    if (cw <= 0 || ch <= 0) continue;
    let area = 0;
    aspects.forEach(a => { area += fit(cw, ch, a); });
    // An empty cell is wasted screen: count it against the layout.
    if (rows * cols > n) area -= 0.15 * (rows * cols - n);
    if (area > bestArea + 1e-3) { bestArea = area; best = { cols, side: 0 }; }
  }
  // Lidar as a full-height column on the right, cameras gridded to its left.
  // The plot is square, so its column is as wide as the panel is tall.
  const lidarShown = panels.some(p => p.dataset.view === 'lidar');
  const camAspects = aspects.filter((_, i) => panels[i].dataset.view !== 'lidar');
  if (lidarShown && camAspects.length) {
    // Try a range of widths for the lidar column, up to square.
    for (let f = 0.3; f <= 0.601; f += 0.05) {
    const side = Math.round(Math.min(H - CAP, W * f));
    const rest = W - side - GAP;
    for (let cols = 1; cols <= camAspects.length && rest > 0; cols++) {
      const rows = Math.ceil(camAspects.length / cols);
      const cw = (rest - GAP * (cols - 1)) / cols;
      const ch = (H - GAP * (rows - 1)) / rows - CAP;
      if (cw <= 0 || ch <= 0) continue;
      let area = fit(side, H - CAP, 1);
      camAspects.forEach(a => { area += fit(cw, ch, a); });
      if (rows * cols > camAspects.length) area -= 0.15 * (rows * cols - camAspects.length);
      if (area > bestArea + 1e-3) { bestArea = area; best = { cols, side, rows }; }
    }
    }
  }
  const lidarStage = document.getElementById('stageLidar');
  if (best.side) {
    box.style.gridTemplateColumns =
      'repeat(' + best.cols + ', minmax(0, 1fr)) ' + best.side + 'px';
    box.style.gridTemplateRows = 'repeat(' + best.rows + ', minmax(0, 1fr))';
    if (lidarStage) { lidarStage.style.gridColumn = '-2 / -1';
                      lidarStage.style.gridRow = '1 / -1'; }
  } else {
    const rows = Math.ceil(n / best.cols);
    box.style.gridTemplateColumns = 'repeat(' + best.cols + ', minmax(0, 1fr))';
    box.style.gridTemplateRows = 'repeat(' + rows + ', minmax(0, 1fr))';
    if (lidarStage) { lidarStage.style.gridColumn = ''; lidarStage.style.gridRow = ''; }
  }
  requestAnimationFrame(lidRedraw);
}
window.addEventListener('resize', layoutViews);
document.addEventListener('fullscreenchange', () => setTimeout(layoutViews, 50));

function renderStages() {
  const box = document.getElementById('stages');
  box.className = 'stages';
  box.innerHTML = '';

  CAMERAS.forEach(c => {
    const stage = el('figure', 'stage');
    stage.id = 'stage' + c.index;
    stage.dataset.view = 'cam' + c.index;

    const cap = el('figcaption', 'cap one');
    const info = el('span', 'info');
    const btns = el('span', 'btns');
    const shot = el('div', 'shot');
    const img = document.createElement('img');
    img.dataset.src = '/video/' + c.index;   // applyViews() sets src if shown
    img.alt = 'Live feed from ' + c.name;
    shot.appendChild(img);

    const dead = el('div', 'dead');
    dead.appendChild(el('b', null, 'no signal'));
    dead.appendChild(el('span', null,
      c.name + ' (' + (c.sensor || 'unknown sensor') + ') is configured but has '
      + 'not produced a frame. Check the log: journalctl -u hailo-tracker -b | grep '
      + c.name));
    shot.appendChild(dead);

    info.appendChild(el('span', 'who', c.name));
    if (c.sensor) info.appendChild(el('span', 'sensor', c.sensor));
    // Configured size until the first frame arrives; the poll then overwrites
    // it with the size of what is actually streaming (status "frame").
    const res = el('span', 'sensor', c.width + '×' + c.height);
    res.id = 'capRes' + c.index;
    res.title = 'size of the streamed frame';
    info.appendChild(res);

    const fps = el('span', 'num', '–');
    fps.id = 'capFps' + c.index;
    info.appendChild(fps);
    info.appendChild(el('span', 'sensor', 'fps'));

    const badge = el('span', 'badge off', 'stream');
    badge.id = 'capBadge' + c.index;
    info.appendChild(badge);

    const snap = el('button', null, 'snap');
    snap.onclick = () => saveSnapshot(c.index);
    btns.appendChild(snap);

    const full = el('button', null, 'full');
    full.title = 'this camera full screen (Esc to leave)';
    full.onclick = () => toggleFull(stage);
    btns.appendChild(full);
    cap.appendChild(info);
    cap.appendChild(btns);
    img.addEventListener('dblclick', () => toggleFull(stage));

    stage.appendChild(cap);      // identity first, then the picture
    stage.appendChild(shot);
    box.appendChild(stage);
  });

  box.appendChild(buildLidarStage());
  renderViewBar();
  applyViews();
}

// The lidar as a panel of its own, same frame as a camera so it tiles beside
// them and goes full screen the same way.
function buildLidarStage() {
  const stage = el('figure', 'stage lidar-stage');
  stage.id = 'stageLidar';
  stage.dataset.view = 'lidar';
  const cap = el('figcaption', 'cap one');
  const info = el('span', 'info');
  info.appendChild(el('span', 'who', 'lidar'));
  const st = el('span', 'sensor', '–'); st.id = 'lpState'; info.appendChild(st);
  info.appendChild(el('span', 'sensor', 'ahead'));
  const ah = el('span', 'val', '–'); ah.id = 'lpAhead'; info.appendChild(ah);
  const hv = el('span', 'sensor', ''); hv.id = 'lpHover'; info.appendChild(hv);
  cap.appendChild(info);
  const btns = el('span', 'btns');
  const zin = el('button', null, '−');
  zin.title = 'zoom in (or scroll on the plot)';
  zin.onclick = () => lidZoom(-1);
  const zout = el('button', null, '+');
  zout.title = 'zoom out';
  zout.onclick = () => lidZoom(1);
  const rng = el('span', 'val', ''); rng.id = 'lpRange';
  btns.appendChild(zin); btns.appendChild(rng); btns.appendChild(zout);
  const full = el('button', null, 'full');
  full.title = 'lidar full screen (Esc to leave)';
  full.onclick = () => toggleFull(stage);
  btns.appendChild(full);
  cap.appendChild(btns);

  const shot = el('div', 'shot');
  const cv = document.createElement('canvas');
  cv.className = 'lidar';
  cv.id = 'lidarCanvas';
  cv.addEventListener('wheel', e => { e.preventDefault(); lidZoom(e.deltaY > 0 ? 1 : -1); },
                      { passive: false });
  cv.addEventListener('mousemove', e => lidHover(e));
  cv.addEventListener('mouseleave', () => { lidMouse = null; lidSet('lpHover', ''); });
  cv.addEventListener('dblclick', () => toggleFull(stage));
  shot.appendChild(cv);
  stage.appendChild(cap);
  stage.appendChild(shot);
  return stage;
}

// One element at a time: a stage (that camera alone) or the stages grid
// (every camera side by side). The webkit-prefixed names cover Safari builds
// that still lack the unprefixed Fullscreen API on non-<video> elements.
function fullscreenEl() {
  return document.fullscreenElement || document.webkitFullscreenElement || null;
}
function toggleFull(target) {
  const cur = fullscreenEl();
  if (cur) {
    const leave = document.exitFullscreen || document.webkitExitFullscreen;
    if (leave) { try { const r = leave.call(document); if (r && r.catch) r.catch(() => {}); } catch (e) {} }
    if (cur === target) return;          // plain toggle off
    // Switching from one target to another: wait for the exit before entering.
    document.addEventListener('fullscreenchange', () => enterFull(target), { once: true });
    return;
  }
  enterFull(target);
}
function enterFull(target) {
  const req = target.requestFullscreen || target.webkitRequestFullscreen;
  if (!req) { toast('full screen is not available in this browser'); return; }
  try { const r = req.call(target); if (r && r.catch) r.catch(() => {}); } catch (e) {}
}
document.getElementById('fullBtn').onclick = () => toggleFull(document.getElementById('stages'));

(function sideInit() {
  const btn = document.getElementById('sideBtn');
  const apply = on => {
    document.body.classList.toggle('noside', !on);
    btn.classList.toggle('on', on);
    try { localStorage.setItem('ht_side', on ? '1' : '0'); } catch (e) { /* private mode */ }
    layoutViews();
  };
  let on = true;
  try { on = localStorage.getItem('ht_side') !== '0'; } catch (e) { /* private mode */ }
  btn.onclick = () => apply(document.body.classList.contains('noside'));
  // Defer: layoutViews() needs the lidar helpers defined further down.
  setTimeout(() => apply(on), 0);
})();

// ---------- per-camera controls ----------
//
// Two kinds of setting live in here and they behave differently. Anything
// rpicam-vid reads at launch — resolution, framerate, rotation, exposure —
// can only change by relaunching capture, so those are staged and sent on
// Apply. Detection and the software effect take hold on the next frame, so
// they fire the moment you change them.
function numField(box, label, id, value, step, placeholder) {
  const row = el('label', 'row');
  row.appendChild(el('span', null, label));
  const inp = document.createElement('input');
  inp.type = 'number';
  inp.id = id;
  inp.step = step || 'any';
  inp.value = (value === null || value === undefined) ? '' : value;
  if (placeholder) inp.placeholder = placeholder;
  row.appendChild(inp);
  box.appendChild(row);
  return inp;
}

function selField(box, label, id, options, value) {
  const row = el('label', 'row');
  row.appendChild(el('span', null, label));
  const sel = document.createElement('select');
  sel.id = id;
  options.forEach(o => {
    const opt = document.createElement('option');
    opt.value = o.value;
    opt.textContent = o.label;
    if (String(o.value) === String(value)) opt.selected = true;
    sel.appendChild(opt);
  });
  row.appendChild(sel);
  box.appendChild(row);
  return sel;
}

function boolField(box, label, id, value) {
  const row = el('label', 'row');
  row.appendChild(el('span', null, label));
  const cb = document.createElement('input');
  cb.type = 'checkbox';
  cb.id = id;
  cb.checked = !!value;
  row.appendChild(cb);
  box.appendChild(row);
  return cb;
}

function renderCamRows() {
  const box = document.getElementById('camRows');
  box.innerHTML = '';

  CAMERAS.forEach(c => {
    const i = c.index;
    const block = el('details', 'camblock');

    const sum = document.createElement('summary');
    sum.appendChild(el('span', 'who', c.name));
    if (c.sensor) sum.appendChild(el('span', 'sensor', c.sensor));
    sum.appendChild(el('span', 'spacer'));
    sum.appendChild(el('span', 'sensor', 'detect'));
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = !!detect[i];
    cb.onclick = e => e.stopPropagation();   // don't toggle the disclosure
    cb.onchange = () => { detect[i] = cb.checked; camsDirty = true; queuePush(); };
    sum.appendChild(cb);
    block.appendChild(sum);

    const body = el('div', 'body');

    // Real sensor modes, straight from libcamera. Anything else means the ISP
    // crops and scales, so say so rather than pretending it is native.
    const modes = (c.modes || []).map(m => ({
      value: m.width + 'x' + m.height,
      label: m.width + '\u00d7' + m.height,
    }));
    const cur = c.width + 'x' + c.height;
    if (!modes.some(m => m.value === cur)) {
      modes.unshift({value: cur, label: c.width + '\u00d7' + c.height + ' (scaled)'});
    }
    selField(body, 'Resolution', 'cRes' + i, modes, cur);
    numField(body, 'Framerate', 'cFps' + i, c.framerate, '1');
    selField(body, 'Rotate', 'cRot' + i,
             [0, 90, 180, 270].map(v => ({value: v, label: v + '\u00b0'})), c.rotate);
    boolField(body, 'Flip horizontal', 'cHf' + i, c.hflip);
    boolField(body, 'Flip vertical', 'cVf' + i, c.vflip);

    numField(body, 'Shutter \u00b5s', 'cSh' + i, c.shutter, '100', 'auto');
    numField(body, 'Gain', 'cGain' + i, c.gain, '0.1', 'auto');
    numField(body, 'EV', 'cEv' + i, c.ev, '0.1', '0');
    numField(body, 'Brightness', 'cBr' + i, c.brightness, '0.05', '0');
    numField(body, 'Contrast', 'cCon' + i, c.contrast, '0.05', '1');
    numField(body, 'Saturation', 'cSat' + i, c.saturation, '0.05', '1');
    numField(body, 'Sharpness', 'cShp' + i, c.sharpness, '0.05', '1');
    selField(body, 'White balance', 'cAwb' + i,
             (c.awb_modes || ['']).map(v => ({value: v, label: v || 'default'})), c.awb);

    const eff = selField(body, 'Effect', 'cEff' + i,
             (c.effects || ['none']).map(v => ({value: v, label: v})), c.effect);
    eff.onchange = () => pushCamera(i, {effect: eff.value});

    // Lidar overlay geometry. Applies on the next frame, no capture restart,
    // so each one is sent as soon as it is committed (Enter or leaving the box).
    body.appendChild(el('div', 'note', 'lidar overlay geometry'));
    [['hfov', '0.5'], ['lidar_yaw', '1'], ['lidar_fwd_mm', '5'],
     ['lidar_right_mm', '5'], ['lidar_up_mm', '5'], ['cam_tilt', '0.5']]
      .forEach(([key, step]) => {
        const inp = numField(body, key, 'cL_' + key + i, c[key], step);
        inp.onchange = () => {
          const v = parseFloat(inp.value);
          if (!isFinite(v)) { inp.value = c[key]; return; }
          const patch = {}; patch[key] = v;
          c[key] = v;
          pushCamera(i, patch);
        };
      });

    const row = el('div', 'btn-row');
    const apply = el('button', null, 'Apply');
    apply.onclick = () => applyCamera(i);
    row.appendChild(apply);
    body.appendChild(row);

    body.appendChild(el('div', 'note',
      'Apply restarts this camera\u2019s capture \u2014 about a second of black, ' +
      'the other camera is untouched. Effect and detect take hold on the next ' +
      'frame. Blank shutter or gain means auto.'));

    block.appendChild(body);
    box.appendChild(block);
  });
  renderLidarCams();
}

// One lidar_overlay box per camera, in the Lidar card. Fires immediately.
function renderLidarCams() {
  const box = document.getElementById('lidCams');
  if (!box) return;
  box.innerHTML = '';
  CAMERAS.forEach(c => {
    const row = el('label', 'row');
    const name = el('span');
    name.appendChild(el('b', null, c.name + ' '));
    name.appendChild(document.createTextNode('lidar_overlay'));
    row.appendChild(name);
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = !!c.lidar_overlay;
    cb.onchange = () => {
      c.lidar_overlay = cb.checked;
      pushCamera(c.index, {lidar_overlay: cb.checked});
    };
    row.appendChild(cb);
    box.appendChild(row);
  });
}

async function pushCamera(index, patch) {
  const body = {cameras: {}};
  body.cameras[index] = patch;
  try {
    const r = await fetch('/api/config', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body),
    });
    const j = await r.json();
    if (!j.changed || !j.changed.length) toast('nothing changed');
  } catch (e) { toast('camera update failed'); }
}

function applyCamera(i) {
  const val = id => document.getElementById(id).value.trim();
  const parts = val('cRes' + i).split('x');
  pushCamera(i, {
    width: parseInt(parts[0], 10),
    height: parseInt(parts[1], 10),
    framerate: parseInt(val('cFps' + i), 10) || 30,
    rotate: parseInt(val('cRot' + i), 10) || 0,
    hflip: document.getElementById('cHf' + i).checked,
    vflip: document.getElementById('cVf' + i).checked,
    shutter: val('cSh' + i),
    gain: val('cGain' + i),
    ev: val('cEv' + i),
    brightness: val('cBr' + i),
    contrast: val('cCon' + i),
    saturation: val('cSat' + i),
    sharpness: val('cShp' + i),
    awb: val('cAwb' + i),
    effect: val('cEff' + i),
  });
  toast('cam' + i + ': restarting capture');
}

// The server's camera list changed under us — a restart that found different
// hardware, most likely. Rebuild the panels rather than leaving a stale view
// that silently disagrees with what is actually running.
async function refreshCameras() {
  try {
    const c = await (await fetch('/api/config')).json();
    CAMERAS = c.cameras || CAMERAS;
    if (!camsDirty) CAMERAS.forEach(cam => { detect[cam.index] = !!cam.detect; });
    renderStages();
    renderCamRows();
    refreshFollowCameras();
  } catch (e) { /* next poll will try again */ }
}

// The Follow panel's Camera dropdown is built once, from whatever CAMERAS held
// at that moment. A camera that came up later (or a different order after a
// restart) was missing from it, so it could not be selected, and
// fillFollowConfig() setting a value with no matching option left the select
// showing the first entry -- which read as "it won't let me pick cam0".
// Rebuild the options in place whenever the camera list changes, keeping the
// current value, and never bind a value that has no option.
function followCameraOptions() {
  return CAMERAS.map(c => ({ value: c.index,
                             label: (c.name || ('cam' + c.index)) + (c.sensor ? ' ' + c.sensor : '') }));
}
function refreshFollowCameras() {
  const cam = document.getElementById('fCamera');
  if (!cam) return;
  const keep = cam.value;
  cam.innerHTML = '';
  followCameraOptions().forEach(o => {
    const opt = document.createElement('option');
    opt.value = o.value;
    opt.textContent = o.label;
    cam.appendChild(opt);
  });
  if ([...cam.options].some(o => o.value === String(keep))) cam.value = keep;
}
function setFollowCamera(cam, value) {
  if (![...cam.options].some(o => o.value === String(value))) {
    const opt = document.createElement('option');
    opt.value = value;
    opt.textContent = 'cam' + value;
    cam.appendChild(opt);
  }
  cam.value = value;
}

async function saveSnapshot(index) {
  try {
    const r = await fetch('/api/snapshot', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({camera: index}),
    });
    const j = await r.json();
    toast(j.saved ? 'Saved ' + j.saved : 'Nothing to save');
  } catch (e) { toast('Snapshot failed'); }
}

// ---------- class chips ----------
function renderChips() {
  const q = document.getElementById('filter').value.trim().toLowerCase();
  const box = document.getElementById('chips');
  box.innerHTML = '';
  COCO.forEach((name, i) => {
    if (q && !name.includes(q)) return;
    const n = el('span', 'chip' + (selected.has(i) ? ' on' : ''), name);
    if (selected.has(i)) n.style.background = COLORS[i];
    n.onclick = () => {
      selected.has(i) ? selected.delete(i) : selected.add(i);
      renderChips(); queuePush();
    };
    box.appendChild(n);
  });
}

function setClasses(names) {
  selected = new Set(names.map(n => COCO.indexOf(n)).filter(i => i >= 0));
  renderChips(); queuePush();
}

document.getElementById('filter').oninput = renderChips;
document.getElementById('btnAll').onclick = () => {
  selected = new Set(COCO.map((_, i) => i)); renderChips(); queuePush();
};
document.getElementById('btnNone').onclick = () => {
  selected = new Set(); renderChips(); queuePush();
};
document.getElementById('btnPets').onclick = () => setClasses(['cat', 'dog', 'bird']);
document.getElementById('btnPeople').onclick = () => setClasses(['person']);

// ---------- config push ----------
function queuePush() {
  clearTimeout(pushTimer);
  pushTimer = setTimeout(pushConfig, 250);
}

async function pushConfig() {
  // Empty selection means "everything" server-side, so send the full list
  // explicitly when the user has picked some but not all.
  const all = selected.size === COCO.length;
  const body = {
    conf_thresh: clampConf(),
    tracked_classes: all ? [] : [...selected].map(i => COCO[i]),
    show_labels: document.getElementById('showLabels').checked,
    show_ids: document.getElementById('showIds').checked,
    show_trails: document.getElementById('showTrails').checked,
    confirmed_only: document.getElementById('confirmedOnly').checked,
    show_roi: document.getElementById('showRoi').checked,
  };

  // Only send camera state when the user actually toggled a detect box.
  //
  // This used to go out with every config push, which meant any settings
  // change — moving the confidence, clicking a class chip — re-asserted this
  // tab's idea of which cameras should be detecting. A tab left open across a
  // restart, or one that loaded while a camera was missing, would then quietly
  // switch detection off on the server the next time you touched anything.
  if (camsDirty) {
    const cams = {};
    CAMERAS.forEach(c => { cams[c.index] = {detect: !!detect[c.index]}; });
    body.cameras = cams;
    camsDirty = false;
  }

  try {
    await fetch('/api/config', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body),
    });
  } catch (e) { toast('config failed'); }
}

const conf = document.getElementById('conf');

function clampConf() {
  let v = parseFloat(conf.value);
  if (!isFinite(v)) v = 0.40;
  return Math.min(0.95, Math.max(0.05, v));
}

conf.onchange = () => { conf.value = clampConf().toFixed(2); queuePush(); };
['showLabels', 'showIds', 'showTrails', 'confirmedOnly', 'showRoi']
  .forEach(id => document.getElementById(id).onchange = queuePush);

document.getElementById('btnCsv').onclick = () => { window.location = '/events.csv'; };

// ---------- polling ----------
function fmtDur(s) {
  if (s === null || s === undefined) return '–';
  if (s < 60) return s.toFixed(0) + 's';
  return Math.floor(s / 60) + 'm' + String(Math.round(s % 60)).padStart(2, '0');
}

async function poll() {
  try {
    const s = await (await fetch('/stats')).json();
    document.getElementById('hFps').textContent = s.fps.toFixed(1);
    document.getElementById('hMs').textContent = s.inference_ms.toFixed(1);
    document.getElementById('hLive').textContent = s.live_tracks;
    document.getElementById('hModel').textContent = s.model;
    document.getElementById('hUptime').textContent = 'up ' + fmtDur(s.uptime_s);
    document.getElementById('sFrames').textContent = s.frames.toLocaleString();
    document.getElementById('sDropped').textContent = s.dropped.toLocaleString();
    document.getElementById('sErrors').textContent = s.capture_errors;
    document.getElementById('sTracks').textContent = s.total_tracks.toLocaleString();
    document.getElementById('dot').className = 'dot' + (s.healthy ? '' : ' stale');

    const list = s.cameras || [];
    // Resolution is part of the shape: after an Apply the panels and the
    // control values both need rebuilding from what the server now has.
    // This used to be checked only when the detect signature changed, so an
    // Apply that changed just the resolution never refreshed CAMERAS and the
    // dropdown kept showing (and re-rendering) the old size.
    const shape = list.map(c => c.index + ':' + c.sensor + ':' + c.resolution).join(',');
    const known = CAMERAS.map(c => c.index + ':' + c.sensor + ':' +
                                   c.width + 'x' + c.height).join(',');
    if (shape !== known) { refreshCameras(); return setTimeout(poll, 2000); }
    const sig = list.map(c => c.index + ':' + c.sensor + ':' + c.detect).join(',');
    if (sig !== camSig) {
      camSig = sig;
      // Same cameras, detection changed elsewhere — resync the checkboxes.
      if (!camsDirty) {
        list.forEach(c => { detect[c.index] = !!c.detect; });
        renderCamRows();
      }
    }

    list.forEach(c => {
      const f = document.getElementById('capFps' + c.index);
      if (f) f.textContent = c.fps.toFixed(1);
      const r = document.getElementById('capRes' + c.index);
      if (r) {
        const actual = (c.frame || '').replace('x', '\u00d7');
        const asked = (c.resolution || '').replace('x', '\u00d7');
        r.textContent = actual || asked;
        // Rotation by 90/270 swaps the two, so compare the sorted pair.
        const norm = v => v.split('\u00d7').map(Number).sort((a, b) => a - b).join('x');
        r.classList.toggle('mismatch', !!actual && norm(actual) !== norm(asked));
        r.title = actual && norm(actual) !== norm(asked)
          ? 'streaming ' + actual + ', configured ' + asked
          : 'size of the streamed frame';
      }

      // A camera with no frames is the one thing this page must never render
      // as an absence. Say it is broken, and say where to look.
      const stage = document.getElementById('stage' + c.index);
      if (stage) stage.classList.toggle('stalled', !c.healthy);

      const b = document.getElementById('capBadge' + c.index);
      if (b) {
        if (!c.healthy) {
          b.className = 'badge bad';
          b.textContent = 'no signal';
        } else {
          b.className = 'badge ' + (c.detect ? 'on' : 'off');
          b.textContent = c.detect
            ? c.inference_ms.toFixed(0) + ' ms · ' + c.live_tracks + ' obj'
            : 'stream';
        }
      }
    });
  } catch (e) {
    document.getElementById('dot').className = 'dot stale';
  }

  try {
    const ev = await (await fetch('/events?limit=12')).json();
    const tb = document.getElementById('events');
    if (!ev.length) {
      tb.innerHTML = '<tr><td colspan="5" class="empty">no events yet</td></tr>';
    } else {
      tb.innerHTML = ev.map(e => {
        const t = (e.started_iso || '').split('T')[1] || '';
        const i = COCO.indexOf(e.class);
        const c = i >= 0 ? COLORS[i] : '#888';
        return '<tr><td>' + t + '</td>' +
               '<td>' + (e.camera === undefined ? '–' : e.camera) + '</td>' +
               '<td><span style="color:' + c + '">' + e.class + '</span></td>' +
               '<td class="num">' + fmtDur(e.duration_s) + '</td>' +
               '<td class="num">' + (e.max_conf ? Math.round(e.max_conf * 100) + '%' : '–') + '</td></tr>';
      }).join('');
    }
  } catch (e) { /* stream is what matters; table can wait */ }

  setTimeout(poll, 2000);
}

// ---------- follow ----------
const FOLLOW_FIELDS = [
  ['target_size', 'Target size (frame)', 0.01],
  ['steer_gain',  'Steer gain',          0.1],
  ['drive_gain',  'Drive gain',          0.1],
  ['max_steer',   'Max steer',           0.05],
  ['max_drive',   'Max drive',           0.05],
  ['deadband',    'Deadband',            0.01],
  ['ttl_ms',      'Command TTL (ms)',    50],
];
let followBuilt = false;

function followSet(id, text, colour) {
  const n = document.getElementById(id);
  n.textContent = text;
  n.style.color = colour || '';
}

function fillFollowConfig(cfg) {
  const act = document.activeElement;
  const en = document.getElementById('fEnabled');
  en.checked = !!cfg.enabled;
  const an = document.getElementById('fAnnounce');
  if (an && act !== an) an.checked = !!cfg.announce;
  const vol = document.getElementById('fVolume');
  if (vol && act !== vol && cfg.announce_volume !== undefined) {
    vol.value = cfg.announce_volume;
    document.getElementById('fVolVal').textContent = cfg.announce_volume + '%';
  }
  const cl = document.getElementById('fClasses');
  if (act !== cl) cl.value = (cfg.classes || []).join(', ');
  const rc = document.getElementById('fRear');
  if (rc && act !== rc) rc.value = (cfg.rear_cameras || []).join(', ');
  const cam = document.getElementById('fCamera');
  if (cam && act !== cam) setFollowCamera(cam, cfg.camera);
  FOLLOW_FIELDS.forEach(([k]) => {
    const inp = document.getElementById('f_' + k);
    if (inp && act !== inp) inp.value = cfg[k];
  });
}

function buildFollow(cfg) {
  const box = document.getElementById('fFields');
  box.innerHTML = '';
  const cam = selField(box, 'Camera', 'fCamera', followCameraOptions(), cfg.camera);
  setFollowCamera(cam, cfg.camera);
  cam.addEventListener('change', () => {
    pushFollow({ camera: parseInt(cam.value, 10) });
    cam.blur();   // let the next poll's fillFollowConfig() show what the server took
  });
  FOLLOW_FIELDS.forEach(([k, label, step]) => {
    const inp = numField(box, label, 'f_' + k, cfg[k], step);
    inp.addEventListener('change', () => {
      const v = parseFloat(inp.value);
      if (!isNaN(v)) pushFollow({ [k]: v });
    });
  });
  document.getElementById('fEnabled').addEventListener('change',
    e => pushFollow({ enabled: e.target.checked }));
  document.getElementById('fAnnounce').addEventListener('change',
    e => pushFollow({ announce: e.target.checked }));
  const vol = document.getElementById('fVolume');
  vol.addEventListener('input',
    () => { document.getElementById('fVolVal').textContent = vol.value + '%'; });
  vol.addEventListener('change',
    () => { pushFollow({ announce_volume: parseInt(vol.value, 10) }); vol.blur(); });
  document.getElementById('fClasses').addEventListener('change',
    e => pushFollow({ classes: e.target.value }));
  document.getElementById('fRear').addEventListener('change',
    e => pushFollow({ rear_cameras: e.target.value }));
  followBuilt = true;
}

async function pushFollow(patch) {
  try {
    const r = await fetch('/api/follow', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch) });
    const j = await r.json();
    fillFollowConfig(j.follow.config);
    toast(j.changed.length ? 'follow: ' + j.changed.join(', ') : 'follow: no change');
  } catch (e) { toast('follow update failed'); }
}

async function pollFollow() {
  try {
    const f = await (await fetch('/api/follow')).json();
    if (!followBuilt) buildFollow(f.config);
    fillFollowConfig(f.config);
    const ok = 'var(--accent)', bad = 'var(--warn)';
    const b = f.bone;
    if (!b.robot_linkd) followSet('fLink', 'robot-linkd not running', bad);
    else followSet('fLink', b.link_up ? 'up' : 'down', b.link_up ? ok : bad);
    followSet('fVolt', b.voltage == null ? '–' : b.voltage.toFixed(2) + ' V');
    // What balance_bot is doing with our commands, relayed by robot-link.
    const CTL = {
      'applying':         ['obeying Pi', ok],
      'no command':       ['gate open, waiting for commands', ok],
      'stick':            ['stick has control', bad],
      'gate closed':      ['gate closed (dashboard Pi Drive)', bad],
      'disarmed':         ['disarmed', bad],
      'balance_bot down': ['balance_bot not running', bad],
      'no telemetry':     ['no word from balance_bot', bad],
    };
    if (!b.link_up) followSet('fCtl', '–');
    else if (b.control == null) followSet('fCtl', 'unknown (Bone not reporting)', bad);
    else {
      const c = CTL[b.control.state] || [b.control.state || '?', bad];
      followSet('fCtl', c[0], c[1]);
    }
    const t = f.target;
    followSet('fTarget', t ? t.class + ' #' + t.id + '  size ' + (t.size * 100).toFixed(1) + '%'
                           : (f.enabled ? 'searching: ' + (f.why || '…') : 'off'),
              t ? ok : (f.enabled ? bad : ''));
    if (!f.enabled) followSet('fCmd', 'off');
    else if (f.sending) followSet('fCmd', 'x ' + f.command.x.toFixed(2) + '  y ' + f.command.y.toFixed(2), ok);
    else followSet('fCmd', b.link_up ? 'not sending' : 'held: no Bone', bad);
  } catch (e) { /* the video matters more than this card */ }
  setTimeout(pollFollow, 1000);
}

// ---------- lidar ----------
// The daemon owns the serial port and lives beside this app on the same Pi,
// so the only unknown is the port. Everything here is read-only apart from
// the two motor buttons.
const LIDAR_BASE = location.protocol + '//' + location.hostname + ':8081';
const lidRangeIn = document.getElementById('lidRange');
let lidFailed = 0;
let lidLast = null;       // newest scan, so a resize or zoom can redraw at once
let lidMouse = null;      // {x, y} over the plot, CSS pixels
let lidGeom = null;       // {cx, cy, r, maxMm} of the last draw, for hover
try { const v = Number(localStorage.getItem('ht_lidrange')); if (v >= 500) lidRangeIn.value = v; }
catch (e) { /* private mode */ }

function lidMax() { return Math.max(500, Number(lidRangeIn.value) || 5000); }
function lidRedraw() { lidDraw(lidLast, lidMax()); }
lidRangeIn.addEventListener('change', () => {
  try { localStorage.setItem('ht_lidrange', String(lidMax())); } catch (e) {}
  lidRedraw();
});

// Zoom in 0.5 m steps up to 3 m, then 1 m steps.
function lidZoom(dir) {
  let v = lidMax();
  const step = (dir > 0 ? v >= 3000 : v > 3000) ? 1000 : 500;
  v = Math.min(12000, Math.max(500, v + dir * step));
  lidRangeIn.value = v;
  try { localStorage.setItem('ht_lidrange', String(v)); } catch (e) {}
  lidRedraw();
}

function lidHover(e) {
  const r = e.target.getBoundingClientRect();
  lidMouse = { x: e.clientX - r.left, y: e.clientY - r.top };
  lidRedraw();
}

// Near red, through yellow and green, to far blue: the same scale the camera
// overlay uses, so a dot means the same distance in both.
function lidColour(mm, maxMm) {
  const x = Math.max(0, Math.min(1, mm / maxMm));
  return 'hsl(' + Math.round(x * 235) + ',90%,55%)';
}

// The array the camera overlay uses (lidar_src), falling back to raw.
function lidArray(scan) {
  const src = document.getElementById('lidSrc').value;
  const a = scan[src];
  return (a && a.length === 360) ? a : (scan.dist || []);
}

function lidSet(id, text, color) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = text;
  el.style.color = color || '';
}

// Top-down plot, robot forward up, angles clockwise as the daemon reports
// them. Fills whatever rectangle the panel has: the plot circle is sized to
// the shorter side and the corners show the range beyond it.
const CAM_FOV_COLOURS = ['#2fb8c8', '#b07cf0', '#e0a030', '#e06c9f'];
function lidDraw(scan, maxMm) {
  const cv = document.getElementById('lidarCanvas');
  if (!cv || !cv.clientWidth || !cv.clientHeight) return;
  const ctx = cv.getContext('2d');
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth, H = cv.clientHeight;
  if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) {
    cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);
  const cx = W / 2, cy = H / 2, r = Math.min(W, H) / 2 - 14;
  const reach = Math.hypot(W, H) / 2;          // to the corners
  const px = mm => r * mm / maxMm;
  lidGeom = { cx, cy, r, maxMm };
  const big = Math.min(W, H) > 420;
  const fs = big ? 11 : 9;
  ctx.font = fs + 'px ui-monospace, SFMono-Regular, Menlo, monospace';
  ctx.lineWidth = 1;

  // Each camera's field of view, from the lidar_yaw and hfov the overlay
  // uses: a wrong wedge here is a wrong overlay there.
  CAMERAS.forEach((c, i) => {
    if (!c.hfov) return;
    const col = CAM_FOV_COLOURS[i % CAM_FOV_COLOURS.length];
    const yaw = (Number(c.lidar_yaw) || 0) * Math.PI / 180;
    const half = Number(c.hfov) * Math.PI / 360;
    // Canvas angle 0 is +x; ours is 0 = up, clockwise.
    const a0 = yaw - half - Math.PI / 2, a1 = yaw + half - Math.PI / 2;
    ctx.beginPath(); ctx.moveTo(cx, cy); ctx.arc(cx, cy, reach, a0, a1); ctx.closePath();
    ctx.globalAlpha = 0.07; ctx.fillStyle = col; ctx.fill();
    ctx.globalAlpha = c.lidar_overlay ? 0.55 : 0.25; ctx.strokeStyle = col; ctx.stroke();
    ctx.globalAlpha = 1;
    const lx = cx + Math.sin(yaw) * (r - 18), ly = cy - Math.cos(yaw) * (r - 18);
    ctx.fillStyle = col; ctx.textAlign = 'center';
    // Cameras pointing the same way share a wedge: stack their names.
    const same = CAMERAS.slice(0, i).filter(o => o.hfov &&
      Math.abs(((Number(o.lidar_yaw) || 0) - (Number(c.lidar_yaw) || 0) + 540) % 360 - 180) < 10).length;
    ctx.fillText(c.name, lx, ly + 4 + same * (fs + 4));
    ctx.textAlign = 'left';
  });

  // Range rings: every metre, every half metre when zoomed in close.
  const ringStep = maxMm <= 2000 ? 500 : 1000;
  ctx.strokeStyle = '#1d242c';
  ctx.fillStyle = '#56606b';
  for (let mm = ringStep; mm * r / maxMm < reach; mm += ringStep) {
    const rr = px(mm);
    ctx.beginPath(); ctx.arc(cx, cy, rr, 0, Math.PI * 2);
    ctx.strokeStyle = mm === maxMm ? '#2c3540' : '#1d242c'; ctx.stroke();
    ctx.fillText((mm / 1000) + ' m', cx + 3, cy + rr - 3);
  }
  ctx.strokeStyle = '#1d242c';
  ctx.beginPath();
  ctx.moveTo(cx, 0); ctx.lineTo(cx, H); ctx.moveTo(0, cy); ctx.lineTo(W, cy);
  ctx.stroke();
  ctx.fillStyle = '#56606b';
  ctx.fillText('front', cx + 4, 12);

  // The robot: a small arrowhead pointing forward.
  ctx.fillStyle = '#e6edf3';
  ctx.beginPath();
  ctx.moveTo(cx, cy - 8); ctx.lineTo(cx + 5, cy + 5); ctx.lineTo(cx, cy + 2);
  ctx.lineTo(cx - 5, cy + 5); ctx.closePath(); ctx.fill();

  if (!scan) {
    ctx.fillStyle = '#e2534a'; ctx.textAlign = 'center';
    ctx.fillText('no scan from the lidar daemon', cx, cy + 28);
    ctx.textAlign = 'left';
    return;
  }

  const d = lidArray(scan);
  const dot = big ? 2.2 : 1.5;
  let near = null, nearA = 0;
  const pts = [];
  for (let a = 0; a < d.length; a++) {
    const mm = d[a];
    if (mm == null || mm <= 0) continue;           // -1 stale, 0 no return
    pts.push([a, mm]);
    if (near === null || mm < near) { near = mm; nearA = a; }
  }
  // Join neighbouring returns that are close together into a faint outline,
  // which reads as walls and furniture rather than dust.
  ctx.strokeStyle = 'rgba(120,140,160,0.25)';
  ctx.beginPath();
  for (let i = 0; i < pts.length; i++) {
    const [a, mm] = pts[i], [pa, pmm] = pts[(i + pts.length - 1) % pts.length];
    const t = a * Math.PI / 180, pt = pa * Math.PI / 180;
    const x = cx + Math.sin(t) * px(mm), y = cy - Math.cos(t) * px(mm);
    const gapA = (a - pa + 360) % 360;
    if (gapA <= 2 && Math.abs(mm - pmm) < Math.max(150, 0.08 * mm)) {
      ctx.moveTo(cx + Math.sin(pt) * px(pmm), cy - Math.cos(pt) * px(pmm));
      ctx.lineTo(x, y);
    }
  }
  ctx.stroke();
  pts.forEach(([a, mm]) => {
    const t = a * Math.PI / 180;
    const x = cx + Math.sin(t) * px(mm), y = cy - Math.cos(t) * px(mm);
    if (x < -2 || y < -2 || x > W + 2 || y > H + 2) return;
    ctx.fillStyle = mm > maxMm ? '#3a4652' : lidColour(mm, maxMm);
    ctx.beginPath(); ctx.arc(x, y, dot, 0, Math.PI * 2); ctx.fill();
  });

  // The nearest return, ringed and labelled.
  if (near !== null) {
    const t = nearA * Math.PI / 180;
    const x = cx + Math.sin(t) * px(near), y = cy - Math.cos(t) * px(near);
    ctx.strokeStyle = '#ffffff'; ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.arc(x, y, dot + 4, 0, Math.PI * 2); ctx.stroke();
    ctx.lineWidth = 1;
    const label = (near / 1000).toFixed(2) + ' m @ ' + nearA + '°';
    const tw = ctx.measureText(label).width;
    const lx = Math.min(Math.max(4, x + 9), W - tw - 8), ly = Math.max(fs + 4, y - 9);
    ctx.fillStyle = 'rgba(0,0,0,0.7)'; ctx.fillRect(lx - 3, ly - fs, tw + 6, fs + 5);
    ctx.fillStyle = '#ffffff'; ctx.fillText(label, lx, ly);
  }

  // Hover readout: bearing and distance under the pointer, plus the return
  // on that bearing.
  if (lidMouse) {
    const dx = lidMouse.x - cx, dy = cy - lidMouse.y;
    const bearing = Math.round((Math.atan2(dx, dy) * 180 / Math.PI + 360) % 360) % 360;
    const dist = Math.hypot(dx, dy) * maxMm / r;
    const hit = d[bearing];
    lidSet('lpHover', bearing + '° ' + (dist / 1000).toFixed(2) + ' m' +
           (hit > 0 ? '  return ' + (hit / 1000).toFixed(2) + ' m' : ''));
    ctx.strokeStyle = 'rgba(255,255,255,0.25)';
    ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(lidMouse.x, lidMouse.y); ctx.stroke();
  }
}

function lidStats(scan) {
  const d = lidArray(scan);
  let near = null, nearA = 0, ahead = null;
  for (let a = 0; a < d.length; a++) {
    const mm = d[a];
    if (mm == null || mm <= 0) continue;
    if (near === null || mm < near) { near = mm; nearA = a; }
    if ((a <= 15 || a >= 345) && (ahead === null || mm < ahead)) ahead = mm;
  }
  const fmt = mm => mm === null ? 'clear' : (mm / 1000).toFixed(2) + ' m';
  const aheadCol = ahead !== null && ahead < 400 ? '#e2534a' : '';
  const nearTxt = near === null ? 'clear' : fmt(near) + ' at ' + nearA + '\u00b0';
  lidSet('lidAhead', fmt(ahead), aheadCol);
  lidSet('lidNear', nearTxt);
  lidSet('lpAhead', fmt(ahead), aheadCol);
}

async function lidControl(motor) {
  try {
    await fetch(LIDAR_BASE + '/control', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ motor }),
    });
  } catch (e) { toast('lidar daemon not reachable'); }
}

async function pollLidar() {
  const maxMm = lidMax();
  lidSet('lpRange', (maxMm / 1000) + ' m');
  try {
    const r = await fetch(LIDAR_BASE + '/scan', { cache: 'no-store' });
    const s = await r.json();
    lidFailed = 0;
    const rates = s.rates || {};
    const state = (
           !s.ok ? 'serial: ' + (s.serial_error || 'error')
                 // motor is only what the daemon last asked for; spinning is
                 // whether revolutions are actually arriving. An unpowered
                 // scanner swallows startlds$ and looks "running".
                 : !s.spinning ? 'not spinning — check power'
                 : 'running, ' + (rates.revs || 0) + ' rev/s');
    const stateCol = (!s.ok || !s.spinning) ? '#e2534a' : '#39d98a';
    lidSet('lidState', state, stateCol);
    lidSet('lpState', state.replace(/, .*/, ''), stateCol);
    lidSet('lidRpm', s.rpm ? s.rpm.toFixed(0) + (s.rpm_reported ? '  (says ' + s.rpm_reported.toFixed(0) + ')' : '') : '–');
    // Half the samples flagged is ordinary indoors; all of them means the
    // laser is blocked or everything is out of range.
    {
      const per = (rates.packets || 0) * 4;
      const pct = per ? 100 * (rates.invalid || 0) / per : null;
      lidSet('lidInvalid', pct === null ? '–' : pct.toFixed(0) + '% of samples',
             pct !== null && pct > 90 ? '#e2534a' : '');
    }
    lidSet('lidPkts', String(rates.packets ?? '–'));
    lidSet('lidBad', String(rates.checksum_bad ?? '–'),
           (rates.checksum_bad || 0) > 0 ? '#e2534a' : '');
    lidSet('lidFresh', s.points_fresh + ' / 360',
           s.points_fresh < 300 ? '#e2534a' : '');
    lidLast = s;
    lidDraw(s, maxMm);
    lidStats(s);
  } catch (e) {
    lidFailed++;
    lidSet('lidState', 'daemon not reachable on :8081', '#e2534a');
    lidSet('lpState', 'daemon not reachable on :8081', '#e2534a');
    lidLast = null;
    ['lpAhead', 'lidAhead', 'lidNear', 'lidRpm', 'lidInvalid', 'lidPkts', 'lidBad', 'lidFresh']
      .forEach(id => lidSet(id, '–'));
    lidDraw(null, maxMm);
  }
  // Back off when it is not there: a missing daemon should cost one request
  // every few seconds, not five.
  setTimeout(pollLidar, lidFailed > 2 ? 5000 : 200);
}

document.getElementById('lidSrc').onchange = e => (lidRedraw(),
  fetch('/api/config', {method: 'POST', headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({lidar_src: e.target.value})})
    .catch(() => toast('update failed')));
document.getElementById('lidMax').onchange = e => {
  const v = parseInt(e.target.value, 10);
  if (!(v >= 200 && v <= 16000)) { toast('lidar_max_mm: 200 to 16000'); return; }
  fetch('/api/config', {method: 'POST', headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({lidar_max_mm: v})})
    .catch(() => toast('update failed'));
};
document.getElementById('lidStart').addEventListener('click', () => lidControl('start'));
document.getElementById('lidStop').addEventListener('click', () => lidControl('stop'));

// ---------- init ----------
(async () => {
  try {
    const c = await (await fetch('/api/config')).json();
    conf.value = c.conf_thresh.toFixed(2);
    document.getElementById('showLabels').checked = c.show_labels;
    document.getElementById('showIds').checked = c.show_ids;
    document.getElementById('showTrails').checked = c.show_trails;
    document.getElementById('confirmedOnly').checked = c.confirmed_only;
    document.getElementById('showRoi').checked = c.show_roi;
    if (c.lidar_src) document.getElementById('lidSrc').value = c.lidar_src;
    if (c.lidar_max_mm) document.getElementById('lidMax').value = c.lidar_max_mm;
    selected = new Set((c.tracked_classes.length ? c.tracked_classes : COCO)
                        .map(n => COCO.indexOf(n)).filter(i => i >= 0));
    (c.cameras || []).forEach(cam => { detect[cam.index] = !!cam.detect; });
  } catch (e) { /* fall back to template defaults */ }
  renderStages();
  renderCamRows();
  renderChips();
  poll();
  pollFollow();
  pollLidar();
})();
</script>
</body>
</html>"""


def render(coco_classes, css_colors, tracked_ids, cameras=None):
    """Inline the class list, palette and camera list so the page needs no
    extra round-trip before it can draw itself."""
    import json
    if not cameras:
        cameras = [{"index": 0, "name": "cam0", "sensor": "",
                    "width": 0, "height": 0, "detect": True}]
    return (PAGE
            .replace("__COCO__", json.dumps(coco_classes))
            .replace("__COLORS__", json.dumps(css_colors))
            .replace("__CAMERAS__", json.dumps(cameras))
            .replace("__TRACKED__", json.dumps(sorted(tracked_ids))))
