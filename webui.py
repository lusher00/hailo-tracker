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

  main { display: grid; grid-template-columns: minmax(0, 1fr) 320px; gap: 12px;
         padding: 12px; align-items: start; }
  @media (max-width: 900px) { main { grid-template-columns: 1fr; } }

  /* One column per camera on a wide screen, stacking as the window narrows. */
  .stages { display: grid; gap: 12px;
            grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); }
  .stages.solo { grid-template-columns: 1fr; }

  .stage { background: #000; border: 1px solid var(--line); border-radius: 6px;
           overflow: hidden; display: flex; flex-direction: column; min-width: 0; }
  /* min-height matters: an <img> whose stream never delivers has no intrinsic
     height, so a dead camera used to collapse to nothing and the panel simply
     vanished — which reads as "the second camera isn't there" rather than
     "the second camera is broken". */
  .shot { position: relative; background: #000; }
  .stage img { width: 100%; min-height: 220px; max-height: 78vh;
               object-fit: contain; display: block; background: #000; }
  .stages:not(.solo) .stage img { max-height: 46vh; }

  /* Bigger video. "wide" drops the settings column below the cameras and
     lifts the height caps; "full" (dbl-click a picture, or its full button)
     gives one camera the whole screen. Esc leaves full screen. */
  body.wide main { grid-template-columns: 1fr; }
  body.wide .stage img { max-height: 92vh; }
  body.wide .stages:not(.solo) .stage img { max-height: 86vh; }
  /* Full screen. The !important on the picture sizes is deliberate: the
     normal height caps above (.stages:not(.solo) .stage img, and the
     body.wide variants) have higher specificity than :fullscreen selectors
     and would otherwise keep winning, leaving a 46vh picture floating in a
     black screen. The stage is a column flexbox: caption bar on top, the
     picture takes whatever height is left. */
  .stage:fullscreen { border: 0; border-radius: 0; height: 100vh; }
  .stage:fullscreen .shot { flex: 1; min-height: 0; }
  .stage:fullscreen img { width: 100% !important; height: 100% !important;
                          max-height: none !important; min-height: 0 !important; }
  .stage img { cursor: zoom-in; }
  .stage:fullscreen img { cursor: zoom-out; }
  /* All cameras full screen at once (header "full" button): the stages grid
     itself goes full screen, one column per camera, each picture filling its
     column's height. With one camera this is the same as that camera's own
     full button. */
  .stages:fullscreen { background: #000; gap: 0; padding: 0;
                       grid-template-columns: repeat(var(--ncam, 1), 1fr); height: 100vh; }
  .stages:fullscreen .stage { border: 0; border-radius: 0; height: 100vh; }
  .stages:fullscreen .shot { flex: 1; min-height: 0; }
  .stages:fullscreen .stage img { width: 100% !important; height: 100% !important;
                                  max-height: none !important; min-height: 0 !important; }
  #wideBtn.on { color: var(--accent); border-color: var(--accent); }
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

  aside { display: flex; flex-direction: column; gap: 12px; }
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
  footer { padding: 10px 14px; color: #4c545e; font-size: 11px; text-align: center; }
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
  <button id="wideBtn" title="video full width, settings below">wide</button>
  <button id="fullBtn" title="all cameras full screen (Esc to leave)">full</button>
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
      <canvas id="lidarCanvas" width="320" height="320"
              style="width:100%;aspect-ratio:1;background:#080b0e;
                     border:1px solid var(--line);border-radius:5px"></canvas>
      <div class="live" style="margin-top:8px">
        <div><span class="k">State</span><span id="lidState">–</span></div>
        <div><span class="k">Ahead &plusmn;15&deg;</span><span id="lidAhead">–</span></div>
        <div><span class="k">Nearest</span><span id="lidNear">–</span></div>
        <div><span class="k">RPM</span><span id="lidRpm">–</span></div>
        <div><span class="k">No return</span><span id="lidInvalid">–</span></div>
        <div><span class="k">Packets/s</span><span id="lidPkts">–</span></div>
        <div><span class="k">Checksum bad/s</span><span id="lidBad">–</span></div>
        <div><span class="k">Fresh points</span><span id="lidFresh">–</span></div>
      </div>
      <label class="row"><span>Range, mm</span>
        <input type="number" id="lidRange" min="500" max="12000" step="500" value="5000"></label>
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
  </aside>
</main>

<footer>
  <a href="/stats">stats</a> &middot; <a href="/events">events</a> &middot;
  <a href="/tracks">tracks</a> &middot; <a href="/cameras">cameras</a> &middot;
  <a href="/snapshot">snapshot</a> &middot;
  <a href="/metrics">metrics</a> &middot; <a href="/healthz">health</a>
</footer>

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
function renderStages() {
  const box = document.getElementById('stages');
  box.className = 'stages' + (CAMERAS.length < 2 ? ' solo' : '');
  box.style.setProperty('--ncam', String(Math.max(1, CAMERAS.length)));
  box.innerHTML = '';

  CAMERAS.forEach(c => {
    const stage = el('figure', 'stage');
    stage.id = 'stage' + c.index;

    const cap = el('figcaption', 'cap');
    const shot = el('div', 'shot');
    const img = document.createElement('img');
    img.src = '/video/' + c.index;
    img.alt = 'Live feed from ' + c.name;
    shot.appendChild(img);

    const dead = el('div', 'dead');
    dead.appendChild(el('b', null, 'no signal'));
    dead.appendChild(el('span', null,
      c.name + ' (' + (c.sensor || 'unknown sensor') + ') is configured but has '
      + 'not produced a frame. Check the log: journalctl -u hailo-tracker -b | grep '
      + c.name));
    shot.appendChild(dead);

    cap.appendChild(el('span', 'who', c.name));
    if (c.sensor) cap.appendChild(el('span', 'sensor', c.sensor));
    // Configured size until the first frame arrives; the poll then overwrites
    // it with the size of what is actually streaming (status "frame").
    const res = el('span', 'sensor', c.width + '×' + c.height);
    res.id = 'capRes' + c.index;
    res.title = 'size of the streamed frame';
    cap.appendChild(res);

    const fps = el('span', 'num', '–');
    fps.id = 'capFps' + c.index;
    cap.appendChild(fps);
    cap.appendChild(el('span', 'sensor', 'fps'));

    const badge = el('span', 'badge off', 'stream');
    badge.id = 'capBadge' + c.index;
    cap.appendChild(badge);

    cap.appendChild(el('span', 'spacer'));

    const snap = el('button', null, 'snap');
    snap.onclick = () => saveSnapshot(c.index);
    cap.appendChild(snap);

    const full = el('button', null, 'full');
    full.title = 'this camera full screen (Esc to leave)';
    full.onclick = () => toggleFull(stage);
    cap.appendChild(full);
    img.addEventListener('dblclick', () => toggleFull(stage));

    stage.appendChild(cap);      // identity first, then the picture
    stage.appendChild(shot);
    box.appendChild(stage);
  });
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

(function wideInit() {
  const btn = document.getElementById('wideBtn');
  const apply = on => {
    document.body.classList.toggle('wide', on);
    btn.classList.toggle('on', on);
    try { localStorage.setItem('ht_wide', on ? '1' : '0'); } catch (e) { /* private mode */ }
  };
  let on = false;
  try { on = localStorage.getItem('ht_wide') === '1'; } catch (e) { /* private mode */ }
  apply(on);
  btn.onclick = () => apply(!document.body.classList.contains('wide'));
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
const lidCanvas = document.getElementById('lidarCanvas');
const lidRangeIn = document.getElementById('lidRange');
let lidFailed = 0;

function lidSet(id, text, color) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = text;
  el.style.color = color || '';
}

// Polar plot, 0 degrees up. Rings every metre, labelled on the vertical so a
// distance can be read off without counting them.
function lidDraw(scan, maxMm) {
  const cv = lidCanvas, ctx = cv.getContext('2d');
  const dpr = window.devicePixelRatio || 1;
  const size = Math.max(160, Math.round(cv.clientWidth));
  if (cv.width !== Math.round(size * dpr)) {
    cv.width = cv.height = Math.round(size * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, size, size);
  const cx = size / 2, cy = size / 2, r = size / 2 - 12;

  ctx.strokeStyle = '#1b2027';
  ctx.fillStyle = '#4c545e';
  ctx.font = '9px ui-monospace, monospace';
  ctx.lineWidth = 1;
  for (let mm = 1000; mm <= maxMm; mm += 1000) {
    const rr = r * mm / maxMm;
    ctx.beginPath(); ctx.arc(cx, cy, rr, 0, Math.PI * 2); ctx.stroke();
    ctx.fillText((mm / 1000) + 'm', cx + 2, cy - rr - 2);
  }
  ctx.beginPath();
  ctx.moveTo(cx, cy - r); ctx.lineTo(cx, cy + r);
  ctx.moveTo(cx - r, cy); ctx.lineTo(cx + r, cy);
  ctx.stroke();
  ctx.fillText('0', cx + 3, cy - r + 9);

  if (!scan) return;
  const d = scan.dist || [];
  for (let a = 0; a < d.length; a++) {
    const mm = d[a];
    if (mm == null || mm <= 0) continue;           // -1 stale, 0 no return
    const t = a * Math.PI / 180;
    const rr = r * Math.min(mm, maxMm) / maxMm;
    const x = cx + Math.sin(t) * rr, y = cy - Math.cos(t) * rr;
    // Beyond the chosen range the point is real but clamped: draw it dim on
    // the rim rather than dropping it, so a wide-open room still looks open.
    // The forward 30 degrees are amber purely so the front of the robot is
    // identifiable at a glance — it is not a warning.
    ctx.fillStyle = mm > maxMm ? '#2c3740'
                  : (a <= 15 || a >= 345) ? '#d9a441' : '#39d98a';
    ctx.fillRect(x - 1, y - 1, 2, 2);
  }
  ctx.fillStyle = '#e6edf3';
  ctx.beginPath(); ctx.arc(cx, cy, 2.5, 0, Math.PI * 2); ctx.fill();
}

function lidStats(scan) {
  const d = scan.dist || [];
  let near = null, nearA = 0, ahead = null;
  for (let a = 0; a < d.length; a++) {
    const mm = d[a];
    if (mm == null || mm <= 0) continue;
    if (near === null || mm < near) { near = mm; nearA = a; }
    if ((a <= 15 || a >= 345) && (ahead === null || mm < ahead)) ahead = mm;
  }
  const fmt = mm => mm === null ? 'clear' : (mm / 1000).toFixed(2) + ' m';
  lidSet('lidAhead', fmt(ahead), ahead !== null && ahead < 400 ? '#e2534a' : '');
  lidSet('lidNear', near === null ? 'clear' : fmt(near) + ' at ' + nearA + '\u00b0');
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
  const maxMm = Math.max(500, Number(lidRangeIn.value) || 5000);
  try {
    const r = await fetch(LIDAR_BASE + '/scan', { cache: 'no-store' });
    const s = await r.json();
    lidFailed = 0;
    const rates = s.rates || {};
    lidSet('lidState',
           !s.ok ? 'serial: ' + (s.serial_error || 'error')
                 // motor is only what the daemon last asked for; spinning is
                 // whether revolutions are actually arriving. An unpowered
                 // scanner swallows startlds$ and looks "running".
                 : !s.spinning ? 'not spinning — check power'
                 : 'running, ' + (rates.revs || 0) + ' rev/s',
           (!s.ok || !s.spinning) ? '#e2534a' : '#39d98a');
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
    lidDraw(s, maxMm);
    lidStats(s);
  } catch (e) {
    lidFailed++;
    lidSet('lidState', 'daemon not reachable on :8081', '#e2534a');
    ['lidAhead', 'lidNear', 'lidRpm', 'lidInvalid', 'lidPkts', 'lidBad', 'lidFresh']
      .forEach(id => lidSet(id, '–'));
    lidDraw(null, maxMm);
  }
  // Back off when it is not there: a missing daemon should cost one request
  // every few seconds, not five.
  setTimeout(pollLidar, lidFailed > 2 ? 5000 : 200);
}

document.getElementById('lidSrc').onchange = e =>
  fetch('/api/config', {method: 'POST', headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({lidar_src: e.target.value})})
    .catch(() => toast('update failed'));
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
