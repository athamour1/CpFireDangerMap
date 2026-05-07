"""
HTTP server for the fire risk app.

Two modes (controlled by the ENABLE_EDITOR env var):

  * ENABLE_EDITOR=true (default)
        GET /                          → interactive coordinate editor
        GET /daily_map.jpg
        GET /region_coordinates.json
        GET /overlay_polygons.json
        GET /api/risks                 → JSON danger level per region
        GET /api/risks?refresh=1       → re-download the map, recompute

  * ENABLE_EDITOR=false
        GET /                          → small status page
        GET /api/risks                 → JSON danger level per region
        GET /api/risks?refresh=1       → re-download the map, recompute
        (editor + raw asset routes return 404)
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import socketserver
import threading
from datetime import date, datetime
from pathlib import Path

from .config import BASE_URL, LOCAL_IMAGE_NAME, OUTPUT_DIR, OUTPUT_JSON_NAME, RISK_COLORS

PACKAGE_DIR = Path(__file__).resolve().parent
COORDS_FILE = PACKAGE_DIR / "region_coordinates.json"
OVERLAY_FILE = PACKAGE_DIR / "overlay_polygons.json"
BASE_URL_FOR_ARCHIVE = BASE_URL


def _editor_enabled() -> bool:
    """ENABLE_EDITOR env var. Defaults to true. Accepts 1/true/yes/on (case-insensitive)."""
    raw = os.environ.get("ENABLE_EDITOR", "true").strip().lower()
    return raw in {"1", "true", "yes", "on"}


_ISO_DATE_RE = __import__("re").compile(r"^\d{4}-\d{2}-\d{2}$")


def _is_iso_date(s: str) -> bool:
    return bool(s and _ISO_DATE_RE.match(s))


INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Fire Risk Map — Coordinate Editor</title>
<style>
  :root { color-scheme: dark; }
  body {
    margin: 0;
    background: #111;
    color: #eee;
    font-family: system-ui, sans-serif;
  }
  header {
    padding: 0.6rem 1rem;
    background: #1c1c1c;
    border-bottom: 1px solid #333;
    display: flex;
    flex-wrap: wrap;
    gap: 0.75rem;
    align-items: center;
    position: sticky;
    top: 0;
    z-index: 10;
  }
  header h1 { font-size: 1rem; margin: 0; }
  header label { font-size: 0.85rem; user-select: none; }
  header button {
    background: #2d6cdf;
    color: #fff;
    border: none;
    padding: 0.4rem 0.8rem;
    border-radius: 3px;
    cursor: pointer;
    font-size: 0.85rem;
  }
  header button:hover { background: #4a85ee; }
  header button.danger { background: #b03a3a; }
  header button.danger:hover { background: #d04a4a; }
  #status {
    font-family: monospace;
    font-size: 0.8rem;
    opacity: 0.85;
    margin-left: auto;
  }
  #layout {
    display: flex;
    align-items: flex-start;
    gap: 1rem;
    padding: 1rem;
  }
  #stage {
    position: relative;
    flex: 1 1 auto;
    min-width: 0;
    user-select: none;
    padding: 200px;
    box-sizing: border-box;
    background:
      linear-gradient(45deg, #181818 25%, transparent 25%),
      linear-gradient(-45deg, #181818 25%, transparent 25%),
      linear-gradient(45deg, transparent 75%, #181818 75%),
      linear-gradient(-45deg, transparent 75%, #181818 75%);
    background-size: 16px 16px;
    background-position: 0 0, 0 8px, 8px -8px, -8px 0;
    background-color: #0e0e0e;
    border: 1px dashed #333;
    border-radius: 4px;
  }
  #map {
    display: block;
    max-width: 60vw;
    max-height: 75vh;
    width: auto;
    height: auto;
    margin: 0 auto;
    box-shadow: 0 0 0 1px #444, 0 4px 18px rgba(0,0,0,0.6);
  }
  #sidebar {
    flex: 0 0 320px;
    max-height: calc(100vh - 6rem);
    overflow-y: auto;
    background: #1a1a1a;
    border: 1px solid #333;
    border-radius: 4px;
    padding: 0.6rem;
    position: sticky;
    top: 4rem;
  }
  #sidebar h2 {
    font-size: 0.9rem;
    margin: 0 0 0.5rem 0;
    color: #ccc;
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  #sidebar h2 span { font-weight: normal; opacity: 0.7; font-size: 0.8rem; }
  #addForm {
    display: flex;
    gap: 0.3rem;
    margin-bottom: 0.6rem;
    padding-bottom: 0.6rem;
    border-bottom: 1px solid #333;
  }
  #addForm input {
    flex: 1;
    background: #0d0d0d;
    color: #eee;
    border: 1px solid #444;
    border-radius: 3px;
    padding: 0.3rem 0.4rem;
    font-size: 0.8rem;
    min-width: 0;
  }
  #addForm button {
    background: #2d8c3a;
    color: #fff;
    border: none;
    padding: 0.3rem 0.6rem;
    border-radius: 3px;
    cursor: pointer;
    font-size: 0.8rem;
    white-space: nowrap;
  }
  #addForm button:hover { background: #3aaa48; }
  #addForm button#add10Btn { background: #2d6cdf; }
  #addForm button#add10Btn:hover { background: #4a85ee; }
  #pointList { list-style: none; margin: 0; padding: 0; font-size: 0.8rem; }
  #pointList li {
    display: flex;
    align-items: center;
    gap: 0.3rem;
    padding: 0.25rem 0.3rem;
    border-radius: 3px;
    cursor: pointer;
  }
  #pointList li:hover { background: #262626; }
  #pointList li.active { background: #2d6cdf33; outline: 1px solid #2d6cdf; }
  #pointList li.dirty .name { color: #ffaa00; }
  #pointList .name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  #pointList .xy { font-family: monospace; opacity: 0.7; font-size: 0.75rem; }
  #pointList .del {
    background: transparent;
    color: #b03a3a;
    border: none;
    cursor: pointer;
    padding: 0 0.3rem;
    font-size: 0.9rem;
    line-height: 1;
  }
  #pointList .del:hover { color: #ff5555; }
  .marker.active { box-shadow: 0 0 0 3px #2d6cdf, 0 0 6px rgba(0,0,0,0.7); }
  #overlay {
    position: absolute;
    left: 0;
    top: 0;
    width: 100%;
    height: 100%;
    pointer-events: none;
    overflow: visible;
  }
  #overlay path {
    fill: rgba(45, 108, 223, 0.12);
    stroke: #2d6cdf;
    stroke-width: 1;
    vector-effect: non-scaling-stroke;
  }
  #overlay path.hl {
    fill: rgba(255, 170, 0, 0.25);
    stroke: #ffaa00;
    stroke-width: 2;
  }
  .corner {
    position: absolute;
    width: 18px;
    height: 18px;
    margin: -9px 0 0 -9px;
    background: #00d4ff;
    border: 2px solid #fff;
    border-radius: 4px;
    cursor: grab;
    box-shadow: 0 0 6px rgba(0,0,0,0.7);
    touch-action: none;
    z-index: 6;
  }
  .corner.dragging { cursor: grabbing; transform: scale(1.3); }
  .corner-label {
    position: absolute;
    transform: translate(12px, -50%);
    font-size: 10px;
    background: rgba(0,0,0,0.7);
    color: #00d4ff;
    padding: 1px 4px;
    border-radius: 3px;
    pointer-events: none;
    font-family: monospace;
  }
  #overlayPanel {
    position: sticky;
    bottom: 0;
    background: #1c1c1c;
    border-top: 1px solid #333;
    padding: 0.5rem 1rem;
    display: flex;
    flex-wrap: wrap;
    gap: 0.6rem;
    align-items: center;
    font-size: 0.8rem;
    z-index: 9;
  }
  #overlayPanel label { display: flex; align-items: center; gap: 0.3rem; }
  #overlayPanel input[type=range] { width: 140px; }
  #overlayPanel .val { font-family: monospace; min-width: 3.2rem; display: inline-block; text-align: right; }
  #overlayPanel button {
    background: #2d6cdf;
    color: #fff;
    border: none;
    padding: 0.35rem 0.7rem;
    border-radius: 3px;
    cursor: pointer;
    font-size: 0.8rem;
  }
  #overlayPanel button.warn { background: #b08d2d; }
  #overlayPanel button.warn:hover { background: #cfa83a; }
  .marker {
    position: absolute;
    width: 12px;
    height: 12px;
    margin: -6px 0 0 -6px;
    background: #ff2d2d;
    border: 1px solid #fff;
    border-radius: 50%;
    cursor: grab;
    box-shadow: 0 0 4px rgba(0,0,0,0.7);
    touch-action: none;
  }
  .marker.dragging { cursor: grabbing; background: #ffd400; transform: scale(1.4); z-index: 5; }
  .marker.dirty { background: #ffaa00; }
  .marker:hover { background: #ffd400; transform: scale(1.4); }
  .label {
    position: absolute;
    transform: translate(10px, -50%);
    font-size: 11px;
    line-height: 1;
    padding: 2px 4px;
    background: rgba(0,0,0,0.7);
    color: #fff;
    border-radius: 3px;
    white-space: nowrap;
    pointer-events: none;
  }
  #exportModal {
    position: fixed;
    inset: 0;
    background: rgba(0,0,0,0.8);
    display: none;
    align-items: center;
    justify-content: center;
    z-index: 100;
  }
  #exportModal.show { display: flex; }
  #exportModal .panel {
    background: #1c1c1c;
    padding: 1rem;
    border-radius: 6px;
    width: min(800px, 92vw);
    max-height: 88vh;
    display: flex;
    flex-direction: column;
    gap: 0.6rem;
  }
  #exportModal textarea {
    flex: 1;
    min-height: 50vh;
    background: #0d0d0d;
    color: #eee;
    border: 1px solid #333;
    border-radius: 3px;
    padding: 0.5rem;
    font-family: ui-monospace, monospace;
    font-size: 0.8rem;
    resize: vertical;
  }
  #exportModal .actions { display: flex; gap: 0.5rem; justify-content: flex-end; }
</style>
</head>
<body>
<header>
  <h1>Fire Risk Map — Coordinate Editor</h1>
  <label><input type="checkbox" id="toggleLabels" checked> labels</label>
  <label>size <input type="range" id="sizeRange" min="6" max="24" value="12"></label>
  <button id="exportBtn">Export JSON</button>
  <button id="downloadBtn">Download .json</button>
  <button id="resetBtn" class="danger" title="Reload coords from server, discarding local edits">Reset</button>
  <span id="status">drag any dot to reposition</span>
</header>

<div id="layout">
  <div id="stage">
    <img id="map" src="/daily_map.jpg" alt="Daily fire risk map" draggable="false">
    <svg id="overlay" preserveAspectRatio="none"></svg>
  </div>
  <aside id="sidebar">
    <h2>Regions <span id="countBadge">0</span></h2>
    <form id="addForm" autocomplete="off">
      <input id="addName" type="text" placeholder="auto: next number">
      <button type="submit" title="Adds at image centre — drag it where you want.">+ Add</button>
      <button id="add10Btn" type="button" title="Add 10 numbered points in a small cluster.">+10</button>
    </form>
    <ul id="pointList"></ul>
  </aside>
</div>

<div id="overlayPanel">
  <strong>Overlay (4-corner warp)</strong>
  <label><input type="checkbox" id="ovToggle" checked> show</label>
  <label>opacity <input type="range" id="ovOpacity" min="0" max="100" value="60"><span class="val" id="ovOpacityVal">60%</span></label>
  <label><input type="checkbox" id="ovHandles" checked> handles</label>
  <button id="ovSnap" class="warn" title="Move each region marker to the centroid of its same-named polygon, using the current 4-corner warp.">Snap markers → polygons</button>
  <button id="ovReset" type="button" title="Reset corners to image corners.">Reset overlay</button>
  <span id="ovStatus" style="opacity:0.7;font-family:monospace;font-size:0.75rem;"></span>
</div>

<div id="exportModal">
  <div class="panel">
    <strong>Edited region_coordinates.json</strong>
    <p style="margin:0;font-size:0.8rem;opacity:0.8">
      Copy this into <code>fire_risk_analyzer/region_coordinates.json</code>.
    </p>
    <textarea id="exportText" readonly></textarea>
    <div class="actions">
      <button id="copyBtn">Copy to clipboard</button>
      <button id="closeModalBtn">Close</button>
    </div>
  </div>
</div>

<script>
(async function () {
  const stage    = document.getElementById('stage');
  const img      = document.getElementById('map');
  const status   = document.getElementById('status');
  const toggleLabels = document.getElementById('toggleLabels');
  const sizeRange    = document.getElementById('sizeRange');
  const exportBtn    = document.getElementById('exportBtn');
  const downloadBtn  = document.getElementById('downloadBtn');
  const resetBtn     = document.getElementById('resetBtn');
  const exportModal  = document.getElementById('exportModal');
  const exportText   = document.getElementById('exportText');
  const copyBtn      = document.getElementById('copyBtn');
  const closeModalBtn= document.getElementById('closeModalBtn');
  const pointList    = document.getElementById('pointList');
  const countBadge   = document.getElementById('countBadge');
  const addForm      = document.getElementById('addForm');
  const addName      = document.getElementById('addName');

  let originalDoc = null;
  let coords      = {};
  const dirty     = new Set();
  let activeName  = null;

  async function loadCoords() {
    const resp = await fetch('/region_coordinates.json?_=' + Date.now());
    originalDoc = await resp.json();
    coords = JSON.parse(JSON.stringify(
      originalDoc.REGION_COORDINATES || originalDoc
    ));
    dirty.clear();
  }

  try {
    await loadCoords();
  } catch (e) {
    status.textContent = 'failed to load region_coordinates.json';
    console.error(e);
    return;
  }

  await new Promise((res) => {
    if (img.complete && img.naturalWidth) res();
    else img.addEventListener('load', res, { once: true });
    img.addEventListener('error', () => {
      status.textContent = 'daily_map.jpg not found — run the analyzer first';
    }, { once: true });
  });

  function clientToImage(clientX, clientY, opts) {
    const r = img.getBoundingClientRect();
    const allowOutside = opts && opts.allowOutside;
    let x = (clientX - r.left) * img.naturalWidth  / img.clientWidth;
    let y = (clientY - r.top)  * img.naturalHeight / img.clientHeight;
    if (!allowOutside) {
      x = Math.max(0, Math.min(img.naturalWidth  - 1, x));
      y = Math.max(0, Math.min(img.naturalHeight - 1, y));
    }
    return { x: Math.round(x), y: Math.round(y) };
  }

  function draw() {
    stage.querySelectorAll('.marker, .label').forEach((n) => n.remove());
    const scaleX  = img.clientWidth  / img.naturalWidth;
    const scaleY  = img.clientHeight / img.naturalHeight;
    const size    = parseInt(sizeRange.value, 10);
    const showLbl = toggleLabels.checked;
    // The image sits with padding inside #stage; markers are children of
    // #stage so we offset by the image's position within it.
    const stageRect = stage.getBoundingClientRect();
    const imgRect   = img.getBoundingClientRect();
    const offX = imgRect.left - stageRect.left;
    const offY = imgRect.top  - stageRect.top;

    for (const [name, pt] of Object.entries(coords)) {
      const px = offX + pt.x * scaleX;
      const py = offY + pt.y * scaleY;

      const dot = document.createElement('div');
      let cls = 'marker';
      if (dirty.has(name)) cls += ' dirty';
      if (name === activeName) cls += ' active';
      dot.className = cls;
      dot.dataset.name = name;
      dot.style.left   = px + 'px';
      dot.style.top    = py + 'px';
      dot.style.width  = size + 'px';
      dot.style.height = size + 'px';
      dot.style.margin = `-${size / 2}px 0 0 -${size / 2}px`;
      dot.title = `${name}  (${pt.x}, ${pt.y})  — drag to move`;
      stage.appendChild(dot);

      if (showLbl) {
        const lbl = document.createElement('div');
        lbl.className = 'label';
        lbl.style.left = px + 'px';
        lbl.style.top  = py + 'px';
        lbl.textContent = name;
        stage.appendChild(lbl);
      }
    }
    renderList();
  }

  function renderList() {
    pointList.innerHTML = '';
    const names = Object.keys(coords);
    countBadge.textContent = names.length;
    for (const name of names) {
      const pt = coords[name];
      const li = document.createElement('li');
      li.dataset.name = name;
      let cls = '';
      if (dirty.has(name)) cls += ' dirty';
      if (name === activeName) cls += ' active';
      li.className = cls.trim();

      const nameSpan = document.createElement('span');
      nameSpan.className = 'name';
      nameSpan.textContent = name;
      nameSpan.title = name;

      const xy = document.createElement('span');
      xy.className = 'xy';
      xy.textContent = `${pt.x},${pt.y}`;

      const del = document.createElement('button');
      del.className = 'del';
      del.type = 'button';
      del.textContent = '\u00d7';
      del.title = 'Delete';
      del.addEventListener('click', (ev) => {
        ev.stopPropagation();
        if (!confirm(`Delete "${name}"?`)) return;
        delete coords[name];
        dirty.add(name);  // mark JSON as changed
        if (activeName === name) activeName = null;
        draw();
        status.textContent = `removed ${name}  [${dirty.size} edited]`;
      });

      li.appendChild(nameSpan);
      li.appendChild(xy);
      li.appendChild(del);
      li.addEventListener('click', () => selectRegion(name, true));
      pointList.appendChild(li);
    }
  }

  function selectRegion(name, scrollMap) {
    activeName = name;
    draw();
    if (scrollMap) {
      const dot = stage.querySelector(`.marker[data-name="${CSS.escape(name)}"]`);
      if (dot) dot.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'center' });
    }
    const pt = coords[name];
    if (pt) status.textContent = `${name} → (${pt.x}, ${pt.y})`;
  }

  // ---- Drag handling -----------------------------------------------------
  let dragName = null;
  let dragEl   = null;

  stage.addEventListener('pointerdown', (ev) => {
    const t = ev.target;
    if (!t.classList || !t.classList.contains('marker')) return;
    dragName = t.dataset.name;
    dragEl   = t;
    activeName = dragName;
    dragEl.classList.add('dragging');
    try { dragEl.setPointerCapture(ev.pointerId); } catch {}
    ev.preventDefault();
  });

  stage.addEventListener('pointermove', (ev) => {
    if (!dragName) return;
    const { x, y } = clientToImage(ev.clientX, ev.clientY);
    coords[dragName] = { x, y };
    dirty.add(dragName);
    const scaleX = img.clientWidth  / img.naturalWidth;
    const scaleY = img.clientHeight / img.naturalHeight;
    const stageRect = stage.getBoundingClientRect();
    const imgRect   = img.getBoundingClientRect();
    const offX = imgRect.left - stageRect.left;
    const offY = imgRect.top  - stageRect.top;
    dragEl.style.left = (offX + x * scaleX) + 'px';
    dragEl.style.top  = (offY + y * scaleY) + 'px';
    dragEl.title = `${dragName}  (${x}, ${y})`;
    status.textContent = `${dragName} → (${x}, ${y})  [${dirty.size} edited]`;
  });

  function endDrag(ev) {
    if (!dragName) return;
    dragEl.classList.remove('dragging');
    dragEl.classList.add('dirty');
    try { dragEl.releasePointerCapture(ev.pointerId); } catch {}
    dragName = null;
    dragEl   = null;
    draw();
  }
  stage.addEventListener('pointerup', endDrag);
  stage.addEventListener('pointercancel', endDrag);

  // ---- Buttons -----------------------------------------------------------
  function buildExportJSON() {
    const out = {};
    if (originalDoc && originalDoc._comment) out._comment = originalDoc._comment;
    out.REGION_COORDINATES = {};
    for (const [name, pt] of Object.entries(coords)) {
      out.REGION_COORDINATES[name] = { x: pt.x, y: pt.y };
    }
    return JSON.stringify(out, null, 2);
  }

  exportBtn.addEventListener('click', () => {
    exportText.value = buildExportJSON();
    exportModal.classList.add('show');
  });

  copyBtn.addEventListener('click', async () => {
    exportText.select();
    try {
      await navigator.clipboard.writeText(exportText.value);
      copyBtn.textContent = 'Copied ✓';
      setTimeout(() => { copyBtn.textContent = 'Copy to clipboard'; }, 1500);
    } catch {
      document.execCommand('copy');
    }
  });

  closeModalBtn.addEventListener('click', () => exportModal.classList.remove('show'));
  exportModal.addEventListener('click', (ev) => {
    if (ev.target === exportModal) exportModal.classList.remove('show');
  });

  downloadBtn.addEventListener('click', () => {
    const blob = new Blob([buildExportJSON()], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'region_coordinates.json';
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    status.textContent = 'downloaded region_coordinates.json';
  });

  resetBtn.addEventListener('click', async () => {
    if (dirty.size && !confirm(`Discard ${dirty.size} unsaved change(s)?`)) return;
    activeName = null;
    await loadCoords();
    draw();
    status.textContent = 'reloaded from server';
  });

  addForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    const name = (addName.value.trim() || nextNumberName());
    if (Object.prototype.hasOwnProperty.call(coords, name)) {
      alert(`"${name}" already exists.`);
      return;
    }
    const x = Math.round(img.naturalWidth  / 2);
    const y = Math.round(img.naturalHeight / 2);
    coords[name] = { x, y };
    dirty.add(name);
    activeName = name;
    addName.value = '';
    draw();
    status.textContent = `added ${name} at (${x}, ${y}) — drag it into place  [${dirty.size} edited]`;
    selectRegion(name, true);
  });

  document.getElementById('add10Btn').addEventListener('click', () => {
    const cx = Math.round(img.naturalWidth  / 2);
    const cy = Math.round(img.naturalHeight / 2);
    let added = 0;
    for (let i = 0; i < 10; i++) {
      const name = nextNumberName();
      const dx = (i % 5) * 16 - 32;
      const dy = Math.floor(i / 5) * 16 - 8;
      coords[name] = { x: cx + dx, y: cy + dy };
      dirty.add(name);
      added++;
    }
    draw();
    status.textContent = `added ${added} numbered points  [${dirty.size} edited]`;
  });

  function nextNumberName() {
    let n = 1;
    while (Object.prototype.hasOwnProperty.call(coords, String(n))) n++;
    return String(n);
  }

  toggleLabels.addEventListener('change', draw);
  sizeRange.addEventListener('input', draw);
  window.addEventListener('resize', () => { draw(); drawOverlay(); });
  draw();

  // ---- Overlay (forest-service polygons) ---------------------------------
  // Pipeline:
  //   1. lon/lat → fixed "source" pixel space via PROJ (linear).
  //   2. The four image corners in source space are mapped (via a homography
  //      computed from the user-positioned corner handles) to their on-screen
  //      target positions. Polygons & centroids use this same transform.
  const PROJ = { lonRef: 23.73, latRef: 37.98, sx: 118.7, sy: 170.7, x0: 856, y0: 740 };
  function projectLonLat(lon, lat) {
    return [
      (lon - PROJ.lonRef) * PROJ.sx + PROJ.x0,
      PROJ.y0 - (lat - PROJ.latRef) * PROJ.sy,
    ];
  }

  const overlay      = document.getElementById('overlay');
  const ovToggle     = document.getElementById('ovToggle');
  const ovOpacity    = document.getElementById('ovOpacity');
  const ovOpacityVal = document.getElementById('ovOpacityVal');
  const ovHandles    = document.getElementById('ovHandles');
  const ovSnap       = document.getElementById('ovSnap');
  const ovReset      = document.getElementById('ovReset');
  const ovStatus     = document.getElementById('ovStatus');

  let overlayData = null;
  let overlayPaths = new Map();

  // Corners (image-pixel coords), order TL, TR, BR, BL.
  const CORNERS_KEY = 'fireRiskOverlayCorners_v1';
  function defaultCorners() {
    const W = img.naturalWidth, H = img.naturalHeight;
    return [{x: 0, y: 0}, {x: W, y: 0}, {x: W, y: H}, {x: 0, y: H}];
  }
  function loadCorners() {
    try {
      const raw = localStorage.getItem(CORNERS_KEY);
      if (raw) {
        const a = JSON.parse(raw);
        if (Array.isArray(a) && a.length === 4 &&
            a.every(c => typeof c?.x === 'number' && typeof c?.y === 'number')) return a;
      }
    } catch {}
    return defaultCorners();
  }
  function saveCorners() {
    try { localStorage.setItem(CORNERS_KEY, JSON.stringify(corners)); } catch {}
  }
  let corners = loadCorners();

  // 4-point homography (DLT). H * src = dst.
  let H = null;
  function computeHomography() {
    const W = img.naturalWidth, Hh = img.naturalHeight;
    const src = [[0,0],[W,0],[W,Hh],[0,Hh]];
    const dst = corners.map(c => [c.x, c.y]);
    const M = [];
    for (let i = 0; i < 4; i++) {
      const [x, y] = src[i];
      const [u, v] = dst[i];
      M.push([x, y, 1, 0, 0, 0, -u*x, -u*y, u]);
      M.push([0, 0, 0, x, y, 1, -v*x, -v*y, v]);
    }
    const n = 8;
    for (let i = 0; i < n; i++) {
      let piv = i;
      for (let k = i + 1; k < n; k++) if (Math.abs(M[k][i]) > Math.abs(M[piv][i])) piv = k;
      [M[i], M[piv]] = [M[piv], M[i]];
      if (Math.abs(M[i][i]) < 1e-12) return null;
      for (let k = i + 1; k < n; k++) {
        const f = M[k][i] / M[i][i];
        for (let j = i; j <= n; j++) M[k][j] -= f * M[i][j];
      }
    }
    const h = new Array(n);
    for (let i = n - 1; i >= 0; i--) {
      let s = M[i][n];
      for (let j = i + 1; j < n; j++) s -= M[i][j] * h[j];
      h[i] = s / M[i][i];
    }
    return [
      [h[0], h[1], h[2]],
      [h[3], h[4], h[5]],
      [h[6], h[7], 1   ],
    ];
  }

  function transformPx(x, y) {
    if (!H) return [x, y];
    const w = H[2][0]*x + H[2][1]*y + H[2][2];
    return [
      (H[0][0]*x + H[0][1]*y + H[0][2]) / w,
      (H[1][0]*x + H[1][1]*y + H[1][2]) / w,
    ];
  }

  function buildPaths() {
    overlay.innerHTML = '';
    overlayPaths.clear();
    if (!overlayData) return;
    overlay.setAttribute('viewBox', `0 0 ${img.naturalWidth} ${img.naturalHeight}`);
    for (const f of overlayData.features) {
      const p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      p.dataset.name = f.name;
      const title = document.createElementNS('http://www.w3.org/2000/svg', 'title');
      title.textContent = f.name;
      p.appendChild(title);
      overlay.appendChild(p);
      overlayPaths.set(f.name, p);
    }
    refreshPaths();
  }

  function refreshPaths() {
    if (!overlayData) return;
    for (const f of overlayData.features) {
      let d = '';
      for (const ring of f.rings) {
        for (let i = 0; i < ring.length; i++) {
          const [lon, lat] = ring[i];
          const src = projectLonLat(lon, lat);
          const [px, py] = transformPx(src[0], src[1]);
          d += (i === 0 ? 'M' : 'L') + px.toFixed(1) + ' ' + py.toFixed(1) + ' ';
        }
        d += 'Z ';
      }
      const path = overlayPaths.get(f.name);
      if (path) path.setAttribute('d', d);
    }
  }

  function drawOverlay() {
    overlay.style.display = ovToggle.checked ? 'block' : 'none';
    overlay.style.opacity = (parseInt(ovOpacity.value, 10) / 100).toFixed(2);
    ovOpacityVal.textContent = ovOpacity.value + '%';
    H = computeHomography();
    // Position the SVG to exactly overlap the (padded) image, so its
    // viewBox (in natural image px) maps to the displayed image.
    const stageRect = stage.getBoundingClientRect();
    const imgRect   = img.getBoundingClientRect();
    overlay.style.left   = (imgRect.left - stageRect.left) + 'px';
    overlay.style.top    = (imgRect.top  - stageRect.top)  + 'px';
    overlay.style.width  = img.clientWidth  + 'px';
    overlay.style.height = img.clientHeight + 'px';
    refreshPaths();
    drawCornerHandles();
    const labels = ['TL','TR','BR','BL'];
    ovStatus.textContent = corners.map((c, i) =>
      `${labels[i]}(${Math.round(c.x)},${Math.round(c.y)})`).join(' ');
  }

  // Corner handles ---------------------------------------------------------
  // Corners live in image-pixel coords but the cyan handles are positioned
  // relative to #stage (which has padding around the image), so they can be
  // dragged into the empty margin around the map.
  function drawCornerHandles() {
    stage.querySelectorAll('.corner, .corner-label').forEach((n) => n.remove());
    if (!ovHandles.checked || !ovToggle.checked) return;
    const stageRect = stage.getBoundingClientRect();
    const imgRect   = img.getBoundingClientRect();
    const offX = imgRect.left - stageRect.left;
    const offY = imgRect.top  - stageRect.top;
    const scaleX = img.clientWidth  / img.naturalWidth;
    const scaleY = img.clientHeight / img.naturalHeight;
    const labels = ['TL','TR','BR','BL'];
    corners.forEach((c, i) => {
      const px = offX + c.x * scaleX;
      const py = offY + c.y * scaleY;
      const dot = document.createElement('div');
      dot.className = 'corner';
      dot.dataset.idx = i;
      dot.style.left = px + 'px';
      dot.style.top  = py + 'px';
      dot.title = `${labels[i]} corner — drag to warp overlay (can go outside the map)`;
      stage.appendChild(dot);
      const lbl = document.createElement('div');
      lbl.className = 'corner-label';
      lbl.style.left = px + 'px';
      lbl.style.top  = py + 'px';
      lbl.textContent = labels[i];
      stage.appendChild(lbl);
    });
  }

  let cornerDrag = null;
  // Capture phase so we run before the marker pointerdown handler.
  stage.addEventListener('pointerdown', (ev) => {
    const t = ev.target;
    if (!t.classList || !t.classList.contains('corner')) return;
    cornerDrag = { idx: parseInt(t.dataset.idx, 10), el: t };
    t.classList.add('dragging');
    try { t.setPointerCapture(ev.pointerId); } catch {}
    ev.stopPropagation();
    ev.preventDefault();
  }, true);

  stage.addEventListener('pointermove', (ev) => {
    if (!cornerDrag) return;
    const { x, y } = clientToImage(ev.clientX, ev.clientY, { allowOutside: true });
    corners[cornerDrag.idx] = { x, y };
    drawOverlay();
    saveCorners();
  });

  function endCornerDrag(ev) {
    if (!cornerDrag) return;
    cornerDrag.el.classList.remove('dragging');
    try { cornerDrag.el.releasePointerCapture(ev.pointerId); } catch {}
    cornerDrag = null;
  }
  stage.addEventListener('pointerup', endCornerDrag);
  stage.addEventListener('pointercancel', endCornerDrag);

  // Polygon centroid (area-weighted, largest ring) in transformed pixel space.
  function ringCentroid(ringPx) {
    let a = 0, cx = 0, cy = 0;
    const n = ringPx.length;
    for (let i = 0; i < n; i++) {
      const [x0, y0] = ringPx[i];
      const [x1, y1] = ringPx[(i + 1) % n];
      const cross = x0 * y1 - x1 * y0;
      a  += cross;
      cx += (x0 + x1) * cross;
      cy += (y0 + y1) * cross;
    }
    a *= 0.5;
    if (Math.abs(a) < 1e-6) {
      const xs = ringPx.map(p => p[0]), ys = ringPx.map(p => p[1]);
      return { cx: (Math.min(...xs) + Math.max(...xs)) / 2,
               cy: (Math.min(...ys) + Math.max(...ys)) / 2,
               area: 0 };
    }
    return { cx: cx / (6 * a), cy: cy / (6 * a), area: a };
  }

  function polygonPixelCentroid(name) {
    const f = overlayData?.features.find((x) => x.name === name);
    if (!f) return null;
    let best = null;
    for (const ring of f.rings) {
      const px = ring.map(([lon, lat]) => transformPx(...projectLonLat(lon, lat)));
      const c = ringCentroid(px);
      if (!best || Math.abs(c.area) > Math.abs(best.area)) best = c;
    }
    if (!best) return null;
    return { x: Math.round(best.cx), y: Math.round(best.cy) };
  }

  ovToggle.addEventListener('change', drawOverlay);
  ovOpacity.addEventListener('input', drawOverlay);
  ovHandles.addEventListener('change', drawOverlay);

  ovReset.addEventListener('click', () => {
    if (!confirm('Reset overlay corners to image corners?')) return;
    corners = defaultCorners();
    saveCorners();
    drawOverlay();
  });

  ovSnap.addEventListener('click', () => {
    if (!overlayData) { alert('Overlay polygons not loaded.'); return; }
    let matched = 0, missed = [];
    for (const name of Object.keys(coords)) {
      const c = polygonPixelCentroid(name);
      if (c) {
        coords[name] = c;
        dirty.add(name);
        matched++;
      } else {
        missed.push(name);
      }
    }
    draw();
    status.textContent = `snapped ${matched} markers to polygons` +
      (missed.length ? `  (no polygon for: ${missed.slice(0, 5).join(', ')}${missed.length > 5 ? '…' : ''})` : '');
  });

  // Highlight polygon when clicking a region in the sidebar list.
  pointList.addEventListener('click', (ev) => {
    const li = ev.target.closest('li');
    if (!li) return;
    const name = li.dataset.name;
    overlayPaths.forEach((p) => p.classList.remove('hl'));
    const p = overlayPaths.get(name);
    if (p) p.classList.add('hl');
  });

  // Load overlay polygons (best-effort).
  fetch('/overlay_polygons.json').then(r => r.ok ? r.json() : null).then(data => {
    overlayData = data;
    if (overlayData) {
      buildPaths();
      drawOverlay();
    }
  }).catch(() => {});

  window.addEventListener('beforeunload', (ev) => {
    if (dirty.size) {
      ev.preventDefault();
      ev.returnValue = '';
    }
  });
})();
</script>
</body>
</html>
"""


class _Handler(http.server.BaseHTTPRequestHandler):
    """Routes for the editor + the public risks API."""

    output_dir: Path = Path(OUTPUT_DIR).resolve()
    editor_enabled: bool = True
    _risks_cache: dict | None = None
    _risks_cache_key: tuple | None = None  # (image_mtime_ns, image_path)
    _risks_lock = threading.Lock()

    def log_message(self, fmt: str, *args) -> None:
        print(f"[server] {self.address_string()} - {fmt % args}")

    # -- request routing -----------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        raw_path, _, query = self.path.partition("?")
        params = {k: v for k, v in (kv.split("=", 1) if "=" in kv else (kv, "1")
                                    for kv in query.split("&") if kv)}

        if raw_path == "/api/risks":
            refresh = params.get("refresh", "0") in {"1", "true", "yes"}
            self._handle_risks(refresh=refresh)
            return

        if raw_path == "/api/archive":
            try:
                page = int(params.get("page", "0"))
            except ValueError:
                page = 0
            self._handle_archive_list(page=page)
            return

        if raw_path == "/api/archive/risks":
            iso = params.get("date", "")
            self._handle_archive_risks(iso)
            return

        if raw_path == "/api/archive/image":
            iso = params.get("date", "")
            self._handle_archive_image(iso)
            return

        if raw_path == "/archive":
            self._send_bytes(_ARCHIVE_HTML.encode("utf-8"), "text/html; charset=utf-8")
            return

        if raw_path in ("/api/health", "/healthz"):
            self._send_json({"ok": True, "editor": self.editor_enabled})
            return

        if raw_path in ("/", "/index.html"):
            if self.editor_enabled:
                self._send_bytes(INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
            else:
                self._send_bytes(_STATUS_HTML.encode("utf-8"), "text/html; charset=utf-8")
            return

        # Editor-only assets.
        if self.editor_enabled and raw_path == "/region_coordinates.json":
            self._send_file(COORDS_FILE, "application/json")
            return
        if self.editor_enabled and raw_path == "/overlay_polygons.json":
            self._send_file(OVERLAY_FILE, "application/json")
            return
        if self.editor_enabled and raw_path == "/daily_map.jpg":
            self._send_file(self.output_dir / LOCAL_IMAGE_NAME, "image/jpeg")
            return

        self.send_error(404, "Not found")

    # -- /api/risks ----------------------------------------------------------

    def _handle_risks(self, *, refresh: bool) -> None:
        """
        Compute (or return cached) fire-risk levels for every region in
        REGION_COORDINATES.

        Cache invalidates when the local map image's mtime changes.
        ?refresh=1 forces a fresh download + recompute.
        """
        try:
            payload = self._compute_risks(refresh=refresh)
        except FileNotFoundError as exc:
            self._send_json({"error": str(exc)}, status=503)
            return
        except Exception as exc:  # noqa: BLE001  – top-level guard for the API
            self._send_json({"error": f"{type(exc).__name__}: {exc}"}, status=500)
            return
        self._send_json(payload)

    @classmethod
    def _compute_risks(cls, *, refresh: bool) -> dict:
        from .analyzer import analyze_map  # imported lazily to avoid cv2 cost on startup
        from .scraper import fetch_map_image

        with cls._risks_lock:
            output_dir = cls.output_dir
            output_dir.mkdir(parents=True, exist_ok=True)
            image_path = output_dir / LOCAL_IMAGE_NAME

            if refresh or not image_path.exists():
                ok = fetch_map_image(str(image_path))
                if not ok:
                    raise FileNotFoundError(
                        "Could not download today's map from civilprotection.gov.gr."
                    )
                cls._risks_cache = None  # invalidate

            try:
                mtime = image_path.stat().st_mtime_ns
            except FileNotFoundError:
                raise FileNotFoundError(
                    f"{image_path} is missing. Try GET /api/risks?refresh=1."
                ) from None

            cache_key = (mtime, str(image_path))
            if cls._risks_cache is not None and cls._risks_cache_key == cache_key:
                return cls._risks_cache

            region_levels = analyze_map(str(image_path))

            regions_out = {}
            for name, level in region_levels.items():
                if level is not None:
                    regions_out[name] = {
                        "level": level,
                        "label": RISK_COLORS[level]["name"],
                    }
                else:
                    regions_out[name] = {"level": None, "label": "Unknown"}

            payload = {
                "date": date.today().isoformat(),
                "computed_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
                "image": LOCAL_IMAGE_NAME,
                "image_mtime": datetime.utcfromtimestamp(mtime / 1e9).isoformat(timespec="seconds") + "Z",
                "levels": {
                    str(k): v["name"] for k, v in RISK_COLORS.items()
                },
                "regions": regions_out,
            }

            # Persist alongside other outputs (for debugging / non-API consumers).
            try:
                (output_dir / OUTPUT_JSON_NAME).write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except OSError as exc:
                print(f"[server] WARN: could not write {OUTPUT_JSON_NAME}: {exc}")

            cls._risks_cache = payload
            cls._risks_cache_key = cache_key
            return payload

    # -- /api/archive --------------------------------------------------------

    _archive_lock = threading.Lock()
    # date_iso -> {"date":..., "image_url":...}
    _archive_index: dict[str, dict] | None = None
    _archive_index_pages: int = 0
    # date_iso -> /api/risks-style payload
    _archive_risks_cache: dict[str, dict] = {}

    def _handle_archive_list(self, *, page: int) -> None:
        try:
            from .scraper import list_archive, total_archive_pages
            items = list_archive(page=page)
            with self._archive_lock:
                if self._archive_index is None:
                    self.__class__._archive_index = {}
                for it in items:
                    self.__class__._archive_index.setdefault(it["date"], it)
                if not self.__class__._archive_index_pages:
                    self.__class__._archive_index_pages = total_archive_pages()
            self._send_json({
                "page": page,
                "page_size": len(items),
                "total_pages": self.__class__._archive_index_pages,
                "items": items,
            })
        except Exception as exc:  # noqa: BLE001
            self._send_json({"error": f"{type(exc).__name__}: {exc}"}, status=500)

    def _archive_image_path(self, iso: str) -> Path:
        # date format YYYY-MM-DD already validated upstream
        return self.output_dir / "archive" / f"{iso}.jpg"

    def _resolve_archive_url(self, iso: str) -> str | None:
        """Return the JPG URL for an ISO date, scraping the archive if needed."""
        from .scraper import list_archive
        with self._archive_lock:
            if self.__class__._archive_index is None:
                self.__class__._archive_index = {}
            cached = self.__class__._archive_index.get(iso)
        if cached:
            return cached["image_url"]
        # Construct directly from the date — the site's URL pattern is stable.
        try:
            yyyy, mm, dd = iso.split("-")
            yy = yyyy[-2:]
            return f"{BASE_URL_FOR_ARCHIVE}/sites/default/files/{yyyy}-{mm}/{yy}{mm}{dd}.jpg"
        except Exception:
            return None

    def _handle_archive_image(self, iso: str) -> None:
        if not _is_iso_date(iso):
            self._send_json({"error": "expected ?date=YYYY-MM-DD"}, status=400)
            return
        path = self._archive_image_path(iso)
        if not path.exists():
            url = self._resolve_archive_url(iso)
            if not url:
                self._send_json({"error": f"no archive URL for {iso}"}, status=404)
                return
            from .scraper import download_archived_map
            path.parent.mkdir(parents=True, exist_ok=True)
            if not download_archived_map(url, str(path)):
                self._send_json({"error": f"download failed for {iso}"}, status=502)
                return
        self._send_file(path, "image/jpeg")

    def _handle_archive_risks(self, iso: str) -> None:
        if not _is_iso_date(iso):
            self._send_json({"error": "expected ?date=YYYY-MM-DD"}, status=400)
            return
        try:
            payload = self._compute_archive_risks(iso)
        except FileNotFoundError as exc:
            self._send_json({"error": str(exc)}, status=404)
            return
        except Exception as exc:  # noqa: BLE001
            self._send_json({"error": f"{type(exc).__name__}: {exc}"}, status=500)
            return
        self._send_json(payload)

    def _compute_archive_risks(self, iso: str) -> dict:
        from .analyzer import analyze_map
        from .scraper import download_archived_map

        with self._archive_lock:
            cached = self.__class__._archive_risks_cache.get(iso)
        if cached:
            return cached

        path = self._archive_image_path(iso)
        if not path.exists():
            url = self._resolve_archive_url(iso)
            if not url:
                raise FileNotFoundError(f"No archive URL for {iso}")
            path.parent.mkdir(parents=True, exist_ok=True)
            if not download_archived_map(url, str(path)):
                raise FileNotFoundError(f"Could not download {url}")

        levels = analyze_map(str(path))
        regions_out = {}
        for name, level in levels.items():
            regions_out[name] = (
                {"level": level, "label": RISK_COLORS[level]["name"]}
                if level is not None
                else {"level": None, "label": "Unknown"}
            )
        payload = {
            "date": iso,
            "image": f"/api/archive/image?date={iso}",
            "levels": {str(k): v["name"] for k, v in RISK_COLORS.items()},
            "regions": regions_out,
        }
        with self._archive_lock:
            self.__class__._archive_risks_cache[iso] = payload
        return payload

    # -- low-level helpers ---------------------------------------------------

    def _send_bytes(self, body: bytes, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status)

    def _send_file(self, file_path: Path, content_type: str) -> None:
        try:
            data = file_path.read_bytes()
        except FileNotFoundError:
            self.send_error(
                404,
                f"{file_path.name} not found. Run `python -m fire_risk_analyzer` first.",
            )
            return
        self._send_bytes(data, content_type)


_ARCHIVE_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Fire Risk Map — Archive Browser</title>
<style>
  :root { color-scheme: dark; }
  body { margin: 0; background: #111; color: #eee; font-family: system-ui, sans-serif; }
  header { padding: 0.6rem 1rem; background: #1c1c1c; border-bottom: 1px solid #333;
           display: flex; flex-wrap: wrap; gap: 0.75rem; align-items: center; position: sticky; top: 0; z-index: 5; }
  header h1 { font-size: 1rem; margin: 0; }
  header a { color: #6cc; text-decoration: none; }
  header a:hover { text-decoration: underline; }
  main { display: grid; grid-template-columns: 320px 1fr; gap: 1rem; padding: 1rem; align-items: start; }
  #side { background: #1a1a1a; border: 1px solid #333; border-radius: 4px; padding: 0.6rem;
          max-height: calc(100vh - 6rem); overflow-y: auto; position: sticky; top: 4rem; }
  #side h2 { font-size: 0.9rem; margin: 0 0 0.5rem 0; }
  #pager { display: flex; gap: 0.3rem; align-items: center; margin-bottom: 0.5rem; font-size: 0.8rem; }
  #pager button { background: #2d6cdf; color: #fff; border: none; padding: 0.3rem 0.5rem;
                  border-radius: 3px; cursor: pointer; font-size: 0.8rem; }
  #pager button:disabled { background: #333; cursor: not-allowed; }
  #pageInfo { font-family: monospace; opacity: 0.8; }
  ul.dates { list-style: none; padding: 0; margin: 0; font-size: 0.85rem; }
  ul.dates li { padding: 0.3rem 0.4rem; border-radius: 3px; cursor: pointer; }
  ul.dates li:hover { background: #262626; }
  ul.dates li.active { background: #2d6cdf33; outline: 1px solid #2d6cdf; }
  #content { display: grid; grid-template-columns: 1fr; gap: 0.75rem; }
  #content h2 { margin: 0; font-size: 1rem; }
  #content img { max-width: 100%; height: auto; background: #0d0d0d; border: 1px solid #333; border-radius: 4px; }
  #risks { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 0.4rem;
           font-size: 0.8rem; }
  .chip { display: flex; justify-content: space-between; gap: 0.4rem; padding: 0.3rem 0.5rem;
          border-radius: 4px; background: #1c1c1c; border: 1px solid #2a2a2a; }
  .chip .lvl { font-family: monospace; font-weight: bold; }
  .lvl-1 { color: #8df58d; } .lvl-2 { color: #7eb6ff; } .lvl-3 { color: #ffe14a; }
  .lvl-4 { color: #ff9b3a; } .lvl-5 { color: #ff5252; } .lvl-null { color: #888; }
  #status { font-family: monospace; font-size: 0.8rem; opacity: 0.85; }
  #legend { display: flex; gap: 0.5rem; flex-wrap: wrap; font-size: 0.75rem; opacity: 0.85; }
  #legend span { padding: 1px 6px; border-radius: 3px; background: #222; }
</style>
</head>
<body>
<header>
  <h1>Fire Risk Map — Archive</h1>
  <a href="/">← home</a>
  <input type="date" id="datePick">
  <span id="status"></span>
  <span id="legend">
    <span class="lvl-1">1 Low</span><span class="lvl-2">2 Medium</span>
    <span class="lvl-3">3 High</span><span class="lvl-4">4 Very High</span>
    <span class="lvl-5">5 Alert</span>
  </span>
</header>

<main>
  <aside id="side">
    <div id="pager">
      <button id="prevPage">‹ newer</button>
      <span id="pageInfo">page 0</span>
      <button id="nextPage">older ›</button>
    </div>
    <h2>Archived dates</h2>
    <ul class="dates" id="dateList"></ul>
  </aside>

  <section id="content">
    <h2 id="contentTitle">Pick a date</h2>
    <img id="contentImg" alt="" hidden>
    <div id="risks"></div>
  </section>
</main>

<script>
(async function () {
  const dateList    = document.getElementById('dateList');
  const pageInfo    = document.getElementById('pageInfo');
  const prevPage    = document.getElementById('prevPage');
  const nextPage    = document.getElementById('nextPage');
  const datePick    = document.getElementById('datePick');
  const status      = document.getElementById('status');
  const contentTitle= document.getElementById('contentTitle');
  const contentImg  = document.getElementById('contentImg');
  const risksDiv    = document.getElementById('risks');

  let page = 0, totalPages = 1, activeDate = null;

  async function loadPage(p) {
    page = Math.max(0, p);
    status.textContent = `loading page ${page}…`;
    const resp = await fetch(`/api/archive?page=${page}`);
    const data = await resp.json();
    totalPages = data.total_pages || 1;
    pageInfo.textContent = `page ${page + 1} / ${totalPages}`;
    prevPage.disabled = page <= 0;
    nextPage.disabled = page >= totalPages - 1;
    dateList.innerHTML = '';
    for (const it of data.items) {
      const li = document.createElement('li');
      li.dataset.date = it.date;
      li.textContent  = it.date;
      if (it.date === activeDate) li.classList.add('active');
      li.addEventListener('click', () => selectDate(it.date));
      dateList.appendChild(li);
    }
    status.textContent = `${data.items.length} maps on this page`;
  }

  async function selectDate(iso) {
    activeDate = iso;
    datePick.value = iso;
    contentTitle.textContent = `Map for ${iso}`;
    contentImg.hidden = false;
    contentImg.src = `/api/archive/image?date=${iso}`;
    risksDiv.innerHTML = '<em>analysing…</em>';
    document.querySelectorAll('#dateList li').forEach((li) => {
      li.classList.toggle('active', li.dataset.date === iso);
    });
    try {
      const resp = await fetch(`/api/archive/risks?date=${iso}`);
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({error: resp.statusText}));
        risksDiv.innerHTML = `<span style="color:#f55">error: ${err.error}</span>`;
        return;
      }
      const data = await resp.json();
      renderRisks(data.regions);
    } catch (e) {
      risksDiv.innerHTML = `<span style="color:#f55">error: ${e.message}</span>`;
    }
  }

  function renderRisks(regions) {
    const entries = Object.entries(regions);
    entries.sort((a, b) => {
      const la = a[1].level ?? 0, lb = b[1].level ?? 0;
      if (la !== lb) return lb - la;
      return a[0].localeCompare(b[0]);
    });
    risksDiv.innerHTML = '';
    for (const [name, v] of entries) {
      const cls = v.level == null ? 'lvl-null' : `lvl-${v.level}`;
      const div = document.createElement('div');
      div.className = 'chip';
      div.innerHTML = `<span>${name}</span><span class="lvl ${cls}">${v.level ?? '?'} ${v.label}</span>`;
      risksDiv.appendChild(div);
    }
  }

  prevPage.addEventListener('click', () => loadPage(page - 1));
  nextPage.addEventListener('click', () => loadPage(page + 1));
  datePick.addEventListener('change', () => {
    if (datePick.value) selectDate(datePick.value);
  });

  await loadPage(0);
})();
</script>
</body>
</html>
"""


_STATUS_HTML = """<!doctype html><html><head><meta charset="utf-8">
<title>Fire Risk API</title>
<style>
  body { font-family: system-ui, sans-serif; max-width: 640px; margin: 4rem auto;
         color: #eee; background: #111; padding: 0 1rem; }
  code { background: #222; padding: 0.1rem 0.3rem; border-radius: 3px; }
  a { color: #6cc; }
</style></head><body>
<h1>🔥 Fire Risk Map API</h1>
<p>The interactive editor is disabled (set <code>ENABLE_EDITOR=true</code> to turn it on).</p>
<h2>Endpoints</h2>
<ul>
  <li><a href="/api/risks">GET /api/risks</a> — danger level per region (cached per map image).</li>
  <li><a href="/api/risks?refresh=1">GET /api/risks?refresh=1</a> — re-download today's map and recompute.</li>
  <li><a href="/archive">/archive</a> — browse past daily maps and analyse any historical date.</li>
  <li><a href="/api/archive">GET /api/archive</a> — JSON list of archived dates (paginated, <code>?page=N</code>).</li>
  <li><code>GET /api/archive/risks?date=YYYY-MM-DD</code> — risks for a specific archived day.</li>
  <li><code>GET /api/archive/image?date=YYYY-MM-DD</code> — raw archived map image.</li>
  <li><a href="/healthz">GET /healthz</a> — service status.</li>
</ul>
</body></html>
"""


def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    output_dir = Path(OUTPUT_DIR).resolve()
    os.makedirs(output_dir, exist_ok=True)
    _Handler.output_dir = output_dir
    _Handler.editor_enabled = _editor_enabled()

    image_path = output_dir / LOCAL_IMAGE_NAME
    if not image_path.exists():
        print(
            f"[server] NOTE: '{image_path}' does not exist yet — "
            f"GET /api/risks?refresh=1 (or `python -m fire_risk_analyzer`) to fetch it."
        )

    with socketserver.ThreadingTCPServer((host, port), _Handler) as httpd:
        httpd.daemon_threads = True
        mode = "editor + API" if _Handler.editor_enabled else "API only (editor disabled)"
        print(f"[server] Serving on http://{host}:{port}/  [{mode}]  (Ctrl+C to stop)")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n[server] Stopped.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Serve a debug page that overlays REGION_COORDINATES on the map image."
    )
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="port (default: 8000)")
    args = parser.parse_args()
    serve(args.host, args.port)


if __name__ == "__main__":
    main()
