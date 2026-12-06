"""Prepare Pre-Stage B (Full-Candidate Selection) dataset incrementally.

For each stroke folder in <input_dir>/stroke_XX/ (skipping _archived*):
1. Preserve existing strokes (candidates, perm_1/perm_2, Gold annotations, active)
   when source_file is unchanged (unless --force is passed).
2. For new or updated strokes:
   - Run ContextStroke solve() to obtain ALL N depth candidates.
   - Compute exact pixel-level occlusion sequence text for every candidate.
   - Render 6px reference unoccluded stroke_6px.png + all N occlude_6px candidate PNGs.
   - Build 2 deterministic random permutations (perm_1, perm_2) and 2x3 paginated
     contact sheets (6 candidates per page, labeled #1..#N) for S-b / S-c.
3. Generate an interactive overview.html supporting live Gold editing & sync to
   the Pre-Stage B dashboard when served via serve_overview.py (with offline fallback).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (
    str(REPO_ROOT / "backend"),
    str(REPO_ROOT / "experiments" / "pre_stage_a"),
    str(REPO_ROOT / "experiments" / "pre_stage"),
    str(REPO_ROOT / "experiments" / "pre_stage_b_enhanced"),
):
    if Path(_p).is_dir() and _p not in sys.path:
        sys.path.insert(0, _p)

from contextstroke.algorithm.scene import Scene, apply_depths, load_scene  # noqa: E402
from contextstroke.algorithm.solve import solve  # noqa: E402
from prepare_cases import (  # noqa: E402
    STROKE_RGB,
    compute_ground_truth,
    draw_solid_polyline,
    flatten_candidate_points,
    load_layer_rgba_images,
)

DEFAULT_EXP_ROOT = Path(os.environ.get("CONTEXTSTROKE_EXP_DIR", "/Users/heric/workspace/experiments"))
INPUT_DIR = Path(os.environ.get("CONTEXTSTROKE_SELECTION_JSON_DIR", str(DEFAULT_EXP_ROOT / "selection_json")))
OUTPUT_ROOT = Path(os.environ.get("CONTEXTSTROKE_PRE_B_DIR", str(DEFAULT_EXP_ROOT / "pre_stage_b")))
SCENES_ROOT = REPO_ROOT / "backend" / "scenes"

LINE_WIDTH = 6
GRID_COLS = 3
GRID_ROWS = 2
PER_PAGE = GRID_COLS * GRID_ROWS  # 6 candidates per 2x3 page
CELL_W = 720
CELL_H = 480


def load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/Library/Fonts/Arial Bold.ttf",
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/simhei.ttf",
    ):
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def render_occlude_6px(
    scene: Scene,
    depth_canvases: dict[int, Image.Image],
    crop_box: tuple[int, int, int, int],
    track: dict,
    lw: int = LINE_WIDTH,
) -> Image.Image:
    w, h = scene.width, scene.height
    ordered_depths = sorted(depth_canvases.keys(), reverse=True)
    max_depth = ordered_depths[0]
    min_depth = ordered_depths[-1]

    raw_points = flatten_candidate_points(track)
    buckets: dict[int, list[list[tuple[float, float]]]] = {}
    for left, right in zip(raw_points, raw_points[1:]):
        mid_z = 0.5 * (left.slot_depth + right.slot_depth)
        bucket = max(0, min(max_depth, int(math.floor(mid_z))))
        bucket_runs = buckets.setdefault(bucket, [])
        if bucket_runs and bucket_runs[-1][-1] == (left.x, left.y):
            bucket_runs[-1].append((right.x, right.y))
        else:
            bucket_runs.append([(left.x, left.y), (right.x, right.y)])

    occ_img = Image.new("RGBA", (w, h), (0, 0, 0, 255))
    for d in range(max_depth, min_depth - 1, -1):
        if d in depth_canvases:
            occ_img.alpha_composite(depth_canvases[d])
        bucket_idx = d - 1
        if bucket_idx in buckets:
            stroke_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            for poly in buckets[bucket_idx]:
                draw_solid_polyline(stroke_layer, poly, (*STROKE_RGB, 255), lw)
            occ_img.alpha_composite(stroke_layer)

    return occ_img.crop(crop_box).convert("RGB")


def build_contact_sheet(
    items: list[tuple[str, Path]],
    out_path: Path,
    cols: int = GRID_COLS,
    rows: int = GRID_ROWS,
) -> None:
    """Build a crisp 2x3 contact sheet with large high-contrast option badges (#1..#N)."""
    pad = 12
    actual_rows = min(rows, max(1, math.ceil(len(items) / cols)))
    sheet_w = cols * CELL_W + (cols + 1) * pad
    sheet_h = actual_rows * CELL_H + (actual_rows + 1) * pad
    sheet = Image.new("RGB", (sheet_w, sheet_h), (18, 20, 26))
    draw = ImageDraw.Draw(sheet)
    font = load_font(34)

    for idx, (label, img_path) in enumerate(items):
        r = idx // cols
        c = idx % cols
        x0 = pad + c * (CELL_W + pad)
        y0 = pad + r * (CELL_H + pad)
        with Image.open(img_path) as opened:
            cell = opened.convert("RGB").resize((CELL_W, CELL_H), Image.Resampling.LANCZOS)
        sheet.paste(cell, (x0, y0))
        bbox = draw.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        bx0, by0 = x0 + 10, y0 + 10
        bx1, by1 = bx0 + tw + 24, by0 + th + 16
        draw.rounded_rectangle((bx0, by0, bx1, by1), radius=8, fill=(20, 20, 24), outline=(240, 162, 2), width=3)
        draw.text((bx0 + 12, by0 + 6), label, fill=(255, 220, 90), font=font)

    sheet.save(out_path, optimize=True)


def extract_stroke_num(stroke_id: str) -> int:
    m = re.search(r"(\d+)", stroke_id)
    return int(m.group(1)) if m else 9999


def infer_default_prompt_from_filename(filename: str) -> str:
    stem = Path(filename).stem
    cleaned = re.sub(r"^stroke[-_\s]*\d+\s*", "", stem, flags=re.IGNORECASE).strip()
    return cleaned


def parse_stroke_json(data: dict | list) -> tuple[list[list[float]], dict[str, int]]:
    if isinstance(data, list):
        return data, {}
    stroke = data.get("stroke")
    if not stroke and isinstance(data.get("candidate"), dict):
        # Fallback if stroke points live inside candidate segments
        pts: list[list[float]] = []
        for seg in data["candidate"].get("segments") or []:
            for pt in seg.get("points") or []:
                pts.append([float(pt[0]), float(pt[1])])
        stroke = pts
    depths = {str(k): int(v) for k, v in (data.get("depths") or {}).items()}
    return stroke or [], depths


def discover_stroke_inputs(input_dir: Path) -> list[tuple[str, Path]]:
    """Discover stroke JSONs preserving folder-based stroke_XX IDs, sorted numerically."""
    items: list[tuple[str, Path]] = []
    if not input_dir.exists():
        return items

    for entry in sorted(input_dir.iterdir()):
        if entry.name.startswith(".") or entry.name.startswith("_"):
            continue
        if entry.is_dir():
            jsons = sorted(p for p in entry.glob("*.json") if not p.name.startswith("."))
            if not jsons:
                continue
            sid = entry.name
            items.append((sid, jsons[0]))
        elif entry.is_file() and entry.suffix.lower() == ".json":
            m = re.match(r"^stroke[-_\s]*(\d+)", entry.stem, flags=re.IGNORECASE)
            sid = f"stroke_{int(m.group(1)):02d}" if m else entry.stem
            items.append((sid, entry))

    items.sort(key=lambda pair: (extract_stroke_num(pair[0]), pair[0]))
    return items


OVERVIEW_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Pre-Stage B 全量深度候选图库与 Gold 标注工具</title>
<style>
  :root {
    --bg: #0f1115; --panel: #171a21; --panel-2: #1f242e; --border: #2c3342;
    --text: #eceff4; --muted: #9aa4b2; --accent: #f0a202;
    --green: #22c55e; --red: #f43f5e; --amber: #f59e0b; --blue: #38bdf8;
  }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--text); font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif; line-height:1.5; }
  header { position:sticky; top:0; z-index:40; display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; padding:11px 22px; background:rgba(15,17,21,.96); border-bottom:1px solid var(--border); backdrop-filter:blur(8px); }
  .brand { font-weight:700; font-size:15.5px; display:flex; align-items:center; gap:9px; }
  .dot { width:10px; height:10px; border-radius:50%; background:var(--accent); }
  .mode-badge { font-size:11px; padding:2px 8px; border-radius:999px; font-weight:650; border:1px solid #364156; background:#1f242e; color:#94a3b8; }
  .mode-badge.live { background:rgba(34,197,94,.16); color:#86efac; border-color:rgba(34,197,94,.45); }
  .mode-badge.offline { background:rgba(245,158,11,.15); color:#fcd34d; border-color:rgba(245,158,11,.45); }
  .tabs { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
  .tab, .btn { padding:6px 12px; border-radius:8px; border:1px solid var(--border); background:var(--panel); color:#cbd5e1; font-size:12.5px; text-decoration:none; cursor:pointer; font-family:inherit; display:inline-flex; align-items:center; gap:6px; transition:border-color .15s, background .15s; }
  .tab:hover, .btn:hover { border-color:#4b5563; color:#fff; }
  .btn.active { background:rgba(240,162,2,.18); border-color:var(--accent); color:#fde68a; font-weight:650; }
  .btn.green { background:rgba(34,197,94,.18); border-color:var(--green); color:#86efac; font-weight:650; }
  .btn.save-main { background:var(--accent); border-color:var(--accent); color:#141414; font-weight:700; }
  .btn.save-main:disabled { opacity:.55; cursor:not-allowed; }
  .btn.dirty { box-shadow:0 0 0 2px rgba(240,162,2,.38); animation:pulse 1.8s infinite; }
  @keyframes pulse { 0%,100% { filter:brightness(1); } 50% { filter:brightness(1.12); } }
  main { width:100%; max-width:min(96vw,2200px); margin:0 auto; padding:18px 22px 72px; }
  .notice { padding:10px 14px; border-radius:10px; margin-bottom:14px; font-size:12.5px; display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; }
  .notice.offline { background:rgba(245,158,11,.11); border:1px solid rgba(245,158,11,.35); color:#fde68a; }
  .notice.live { background:rgba(56,189,248,.09); border:1px solid rgba(56,189,248,.3); color:#bae6fd; }
  .notice code { background:rgba(0,0,0,.35); padding:2px 6px; border-radius:5px; font-family:Consolas,Menlo,monospace; font-size:12px; }
  .toolbar { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:10px; margin-bottom:14px; background:var(--panel); border:1px solid var(--border); border-radius:10px; padding:10px 14px; }
  .jumps { display:flex; gap:6px; flex-wrap:wrap; align-items:center; }
  .jump { padding:4px 9px; border-radius:7px; background:var(--panel-2); border:1px solid #303848; color:#7dd3fc; font-size:12px; text-decoration:none; }
  .jump:hover { border-color:var(--blue); }
  .jump.inactive { color:#94a3b8; opacity:.7; }
  .jump.has-gold { border-color:rgba(34,197,94,.45); }
  .legend-bar { display:flex; gap:8px; flex-wrap:wrap; align-items:center; padding:8px 12px; margin-bottom:16px; background:var(--panel); border:1px solid var(--border); border-radius:10px; font-size:12px; }
  .swatch-chip { display:inline-flex; align-items:center; gap:5px; padding:2px 8px; border-radius:999px; background:var(--panel-2); border:1px solid #303848; }
  .swatch-chip i { width:11px; height:11px; border-radius:3px; display:inline-block; }
  section { margin-bottom:38px; border-top:1px solid var(--border); padding-top:18px; scroll-margin-top:76px; }
  section.inactive { opacity:.7; }
  .sec-head { display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; margin-bottom:12px; }
  h2 { font-size:17px; color:var(--accent); margin:0; display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
  .sec-actions { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
  .ref-row { display:flex; gap:16px; align-items:flex-start; flex-wrap:wrap; margin-bottom:14px; background:var(--panel); padding:12px 14px; border-radius:10px; border:1px solid var(--border); }
  .ref-img-wrap { display:flex; flex-direction:column; gap:6px; }
  .ref-img { width:280px; border-radius:6px; cursor:zoom-in; border:1px solid #2c3342; display:block; }
  .ref-info { font-size:13px; line-height:1.8; color:#cbd5e1; flex:1; min-width:290px; }
  .prompt-row { display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin:6px 0; }
  .prompt-input { flex:1; min-width:260px; padding:6px 10px; border-radius:7px; border:1px solid #364156; background:#0f1115; color:#eceff4; font-size:13px; font-family:inherit; }
  .prompt-input:focus { outline:none; border-color:var(--accent); }
  .gold-summary { display:flex; gap:14px; flex-wrap:wrap; align-items:center; margin-top:4px; font-size:12.5px; }
  .gold-summary code { background:var(--panel-2); padding:2px 7px; border-radius:5px; color:#e2e8f0; }
  .grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(305px, 1fr)); gap:12px; }
  .card { background:var(--panel); border:1px solid var(--border); border-radius:10px; padding:10px; display:flex; flex-direction:column; transition:border-color .12s, background .12s; }
  .card.is-free { border-color:rgba(34,197,94,.75); background:rgba(34,197,94,.06); }
  .card.is-guided { border-color:rgba(245,158,11,.8); background:rgba(245,158,11,.06); }
  .card.is-both { border:2px solid #22c55e; background:rgba(34,197,94,.09); box-shadow:0 0 0 1px rgba(245,158,11,.35) inset; }
  .card-head { font-size:12.5px; margin-bottom:6px; display:flex; align-items:center; justify-content:space-between; gap:6px; flex-wrap:wrap; }
  .card img { width:100%; border-radius:6px; cursor:zoom-in; display:block; margin-bottom:7px; background:#0b0d12; }
  .seq { font-size:11.8px; color:#e2e8f0; font-family:Consolas,Menlo,monospace; margin-bottom:4px; word-break:break-word; }
  .meta { font-size:11px; color:#94a3b8; margin-bottom:8px; }
  .card-controls { margin-top:auto; display:flex; gap:6px; flex-wrap:wrap; padding-top:6px; border-top:1px solid rgba(44,51,66,.75); }
  .gbtn { flex:1; min-width:110px; padding:5px 8px; border-radius:7px; border:1px solid #364156; background:var(--panel-2); color:#9aa4b2; font-size:11.5px; font-weight:600; cursor:pointer; font-family:inherit; text-align:center; }
  .gbtn:hover { border-color:#64748b; color:#eceff4; }
  .gbtn.on-free { background:rgba(34,197,94,.22); border-color:#22c55e; color:#86efac; }
  .gbtn.on-guided { background:rgba(245,158,11,.22); border-color:#f59e0b; color:#fde68a; }
  .bad { background:rgba(244,63,94,.2); color:#fda4af; border:1px solid rgba(244,63,94,.4); border-radius:999px; padding:1px 7px; font-size:10.5px; }
  .pill-active { background:rgba(34,197,94,.16); color:#86efac; border:1px solid rgba(34,197,94,.4); border-radius:999px; padding:2px 8px; font-size:11px; font-weight:600; }
  .pill-inactive { background:#232938; color:#94a3b8; border:1px solid #364156; border-radius:999px; padding:2px 8px; font-size:11px; }
  .pill-cat-open { background:rgba(56,189,248,.16); color:#7dd3fc; border:1px solid rgba(56,189,248,.45); border-radius:999px; padding:2px 8px; font-size:11px; font-weight:600; }
  .pill-cat-non_open { background:rgba(168,85,247,.18); color:#d8b4fe; border:1px solid rgba(168,85,247,.45); border-radius:999px; padding:2px 8px; font-size:11px; font-weight:600; }
  .pill-cat-unclassified { background:#232938; color:#9aa4b2; border:1px solid #364156; border-radius:999px; padding:2px 8px; font-size:11px; }
  .toolbar-col { display:flex; flex-direction:column; gap:10px; width:100%; }
  .cat-filter-row { display:flex; align-items:center; gap:8px; flex-wrap:wrap; padding-bottom:8px; border-bottom:1px solid rgba(44,51,66,.8); font-size:12.5px; color:#9aa4b2; }
  .cat-fbtn { padding:4px 11px; border-radius:999px; border:1px solid #364156; background:var(--panel-2); color:#cbd5e1; font-size:12px; cursor:pointer; font-family:inherit; display:inline-flex; align-items:center; gap:5px; }
  .cat-fbtn:hover { border-color:#64748b; color:#fff; }
  .cat-fbtn.active-all { background:rgba(240,162,2,.18); border-color:var(--accent); color:#fde68a; font-weight:650; }
  .cat-fbtn.active-open { background:rgba(56,189,248,.2); border-color:#38bdf8; color:#bae6fd; font-weight:650; }
  .cat-fbtn.active-non_open { background:rgba(168,85,247,.22); border-color:#a855f7; color:#e9d5ff; font-weight:650; }
  .cat-fbtn.active-unclassified { background:rgba(148,163,184,.2); border-color:#94a3b8; color:#f1f5f9; font-weight:650; }
  .cat-dot { width:7px; height:7px; border-radius:50%; display:inline-block; flex-shrink:0; }
  .cat-dot.open { background:#38bdf8; }
  .cat-dot.non_open { background:#a855f7; }
  .cat-dot.unclassified { background:#64748b; }
  .cat-seg { display:inline-flex; border:1px solid #364156; border-radius:8px; overflow:hidden; background:var(--panel-2); }
  .cat-seg button { border:0; border-right:1px solid #303848; background:transparent; color:#9aa4b2; padding:5px 9px; font-size:11.5px; cursor:pointer; font-family:inherit; font-weight:500; }
  .cat-seg button:last-child { border-right:0; }
  .cat-seg button:hover { color:#fff; background:rgba(255,255,255,.04); }
  .cat-seg button.sel-open { background:rgba(56,189,248,.24); color:#bae6fd; font-weight:700; }
  .cat-seg button.sel-non_open { background:rgba(168,85,247,.26); color:#e9d5ff; font-weight:700; }
  .cat-seg button.sel-unclassified { background:rgba(148,163,184,.22); color:#e2e8f0; font-weight:700; }
  .toast { position:fixed; right:22px; bottom:22px; z-index:90; padding:11px 16px; border-radius:10px; font-size:13px; font-weight:600; background:#1f242e; border:1px solid #364156; color:#eceff4; box-shadow:0 10px 30px rgba(0,0,0,.45); display:none; max-width:440px; }
  .toast.ok { border-color:#22c55e; color:#86efac; background:#13261b; }
  .toast.err { border-color:#f43f5e; color:#fda4af; background:#2b141a; }
  #lb { position:fixed; inset:0; background:rgba(0,0,0,.92); display:none; align-items:center; justify-content:center; z-index:99; cursor:zoom-out; }
  #lb.open { display:flex; }
  #lb img { max-width:96vw; max-height:94vh; border-radius:8px; }
</style>
</head>
<body>
<header>
  <div class="brand">
    <span class="dot"></span>
    <span>Pre-Stage B 全量深度候选图库 & Gold 标注</span>
    <span id="modeBadge" class="mode-badge">检测模式...</span>
  </div>
  <div class="tabs">
    <button id="btnViewOrig" class="btn active" type="button" onclick="setVisualMode('orig')">原图视图</button>
    <button id="btnViewMask" class="btn" type="button" onclick="setVisualMode('mask')">纯色 Mask (crop)</button>
    <button id="btnOnlyGold" class="btn" type="button" onclick="toggleOnlyGold()">仅看已标 Gold</button>
    <button id="btnSaveAll" class="btn save-main" type="button" onclick="saveAndSyncAll()">保存并同步到看板</button>
    <a id="dashboardLink" class="tab" href="./web/index.html">打开 Pre-Stage B 看板 →</a>
  </div>
</header>
<main id="app"></main>
<div id="toast" class="toast"></div>
<div id="lb" onclick="closeLb()"><img id="lb-img" src="" /></div>
<script>
const EMBEDDED_MANIFEST = __MANIFEST_JSON__;
let manifest = JSON.parse(JSON.stringify(EMBEDDED_MANIFEST));
let isLiveServer = false;
let visualMode = 'orig';
let onlyGold = false;
let categoryFilter = 'all';
let dirtyStrokes = new Set();

const CAT_LABELS = {
  open: '开放性笔触',
  non_open: '非开放性笔触',
  unclassified: '未分类',
};

function getStrokeCategory(st) {
  const c = st && st.stroke_category;
  return (c === 'open' || c === 'non_open') ? c : 'unclassified';
}

function setCategoryFilter(cat) {
  categoryFilter = cat;
  render();
}

function setStrokeCategory(sid, cat) {
  const st = getStroke(sid);
  if (!st) return;
  const next = (cat === 'open' || cat === 'non_open') ? cat : 'unclassified';
  if (getStrokeCategory(st) === next) return;
  st.stroke_category = next;
  markDirty(sid);
  render();
}

function esc(s) {
  return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

function showToast(msg, kind = 'ok') {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.className = 'toast ' + kind;
  el.style.display = 'block';
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => { el.style.display = 'none'; }, 3600);
}

function sortCands(arr) {
  return [...arr].sort((a, b) => {
    const na = parseInt(String(a).replace(/\D+/g, ''), 10) || 0;
    const nb = parseInt(String(b).replace(/\D+/g, ''), 10) || 0;
    return na - nb;
  });
}

function getStroke(sid) {
  return (manifest.strokes || []).find(s => s.stroke_id === sid);
}

function markDirty(sid) {
  dirtyStrokes.add(sid);
  updateSaveBtn();
}

function updateSaveBtn() {
  const btn = document.getElementById('btnSaveAll');
  const count = dirtyStrokes.size;
  if (!isLiveServer) {
    btn.textContent = '导出标注 JSON (离线)';
    btn.classList.remove('dirty');
    return;
  }
  btn.textContent = count > 0 ? `保存并同步到看板 (${count} 项待保存)` : '保存并同步到看板';
  btn.classList.toggle('dirty', count > 0);
}

function setVisualMode(mode) {
  visualMode = mode;
  document.getElementById('btnViewOrig').classList.toggle('active', mode === 'orig');
  document.getElementById('btnViewMask').classList.toggle('active', mode === 'mask');
  render();
}

function toggleOnlyGold() {
  onlyGold = !onlyGold;
  const btn = document.getElementById('btnOnlyGold');
  btn.classList.toggle('green', onlyGold);
  btn.textContent = onlyGold ? '显示全部候选' : '仅看已标 Gold';
  render();
}

function toggleGold(sid, cid, field) {
  const st = getStroke(sid);
  if (!st) return;
  st.annotations = st.annotations || { intent_free_gold: [], intent_guided_gold: [], intent_guided_prompt: '', intent_free_implausible: [] };
  const list = new Set(st.annotations[field] || []);
  if (list.has(cid)) list.delete(cid); else list.add(cid);
  st.annotations[field] = sortCands(list);
  markDirty(sid);
  render();
}

function toggleBothGold(sid, cid) {
  const st = getStroke(sid);
  if (!st) return;
  st.annotations = st.annotations || { intent_free_gold: [], intent_guided_gold: [], intent_guided_prompt: '', intent_free_implausible: [] };
  const f = new Set(st.annotations.intent_free_gold || []);
  const g = new Set(st.annotations.intent_guided_gold || []);
  const turnOn = !(f.has(cid) && g.has(cid));
  if (turnOn) { f.add(cid); g.add(cid); } else { f.delete(cid); g.delete(cid); }
  st.annotations.intent_free_gold = sortCands(f);
  st.annotations.intent_guided_gold = sortCands(g);
  markDirty(sid);
  render();
}

function copyFreeToGuided(sid) {
  const st = getStroke(sid);
  if (!st) return;
  st.annotations = st.annotations || {};
  st.annotations.intent_guided_gold = [...(st.annotations.intent_free_gold || [])];
  markDirty(sid);
  render();
}

function copyGuidedToFree(sid) {
  const st = getStroke(sid);
  if (!st) return;
  st.annotations = st.annotations || {};
  st.annotations.intent_free_gold = [...(st.annotations.intent_guided_gold || [])];
  markDirty(sid);
  render();
}

function clearStrokeGold(sid) {
  const st = getStroke(sid);
  if (!st) return;
  st.annotations = st.annotations || {};
  st.annotations.intent_free_gold = [];
  st.annotations.intent_guided_gold = [];
  markDirty(sid);
  render();
}

function toggleActive(sid) {
  const st = getStroke(sid);
  if (!st) return;
  st.active = !(st.active !== false);
  markDirty(sid);
  render();
}

function updatePrompt(sid, val) {
  const st = getStroke(sid);
  if (!st) return;
  st.annotations = st.annotations || {};
  st.annotations.intent_guided_prompt = val;
  markDirty(sid);
}

function buildPayload(sids) {
  const updates = {};
  for (const st of (manifest.strokes || [])) {
    if (sids && !sids.includes(st.stroke_id)) continue;
    const ann = st.annotations || {};
    updates[st.stroke_id] = {
      active: st.active !== false,
      stroke_category: getStrokeCategory(st),
      intent_free_gold: sortCands(ann.intent_free_gold || []),
      intent_guided_gold: sortCands(ann.intent_guided_gold || []),
      intent_guided_prompt: ann.intent_guided_prompt || '',
    };
  }
  return { strokes: updates };
}

async function saveAndSync(sids = null) {
  const payload = buildPayload(sids);
  if (!isLiveServer) {
    const blob = new Blob([JSON.stringify(payload.strokes, null, 2)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'pre_stage_b_annotations.json';
    a.click();
    showToast('当前为 file:// 离线模式，已下载标注 JSON。启动 serve_overview.py 可一键直存同步。', 'ok');
    return;
  }
  const btn = document.getElementById('btnSaveAll');
  btn.disabled = true;
  btn.textContent = '保存并重建看板中...';
  try {
    const resp = await fetch('/api/annotations', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const res = await resp.json();
    if (!resp.ok || !res.ok) throw new Error(res.error || '保存失败');
    if (res.manifest) manifest = res.manifest;
    if (sids) sids.forEach(id => dirtyStrokes.delete(id));
    else dirtyStrokes.clear();
    const totalRuns = res.summary ? res.summary.total_runs : 0;
    showToast(`✓ 已写入 manifest.json 并同步刷新 Pre-Stage B 看板（已重评 ${totalRuns} 条运行记录）`, 'ok');
    render();
  } catch (err) {
    showToast('保存同步失败：' + err.message, 'err');
  } finally {
    btn.disabled = false;
    updateSaveBtn();
  }
}

function saveAndSyncAll() {
  saveAndSync(null);
}

function openLb(src) {
  document.getElementById('lb-img').src = src;
  document.getElementById('lb').classList.add('open');
}
function closeLb() {
  document.getElementById('lb').classList.remove('open');
}
window.addEventListener('keydown', e => { if (e.key === 'Escape') closeLb(); });

function render() {
  const strokes = manifest.strokes || [];
  const legend = manifest.color_legend_shuffled || [];

  const catCounts = { all: strokes.length, open: 0, non_open: 0, unclassified: 0 };
  strokes.forEach(st => { catCounts[getStrokeCategory(st)] += 1; });

  const visibleStrokes = categoryFilter === 'all'
    ? strokes
    : strokes.filter(st => getStrokeCategory(st) === categoryFilter);

  const catFilterHtml = `
    <div class="cat-filter-row">
      <strong>笔触分类筛选：</strong>
      <button type="button" class="cat-fbtn ${categoryFilter === 'all' ? 'active-all' : ''}" onclick="setCategoryFilter('all')">全部 (${catCounts.all})</button>
      <button type="button" class="cat-fbtn ${categoryFilter === 'open' ? 'active-open' : ''}" onclick="setCategoryFilter('open')"><i class="cat-dot open"></i>开放性笔触 (${catCounts.open})</button>
      <button type="button" class="cat-fbtn ${categoryFilter === 'non_open' ? 'active-non_open' : ''}" onclick="setCategoryFilter('non_open')"><i class="cat-dot non_open"></i>非开放性笔触 (${catCounts.non_open})</button>
      <button type="button" class="cat-fbtn ${categoryFilter === 'unclassified' ? 'active-unclassified' : ''}" onclick="setCategoryFilter('unclassified')"><i class="cat-dot unclassified"></i>未分类 (${catCounts.unclassified})</button>
    </div>`;

  const jumps = visibleStrokes.map(st => {
    const sid = st.stroke_id;
    const active = st.active !== false;
    const cat = getStrokeCategory(st);
    const ann = st.annotations || {};
    const fCnt = (ann.intent_free_gold || []).length;
    const gCnt = (ann.intent_guided_gold || []).length;
    const cls = ['jump', active ? '' : 'inactive', (fCnt || gCnt) ? 'has-gold' : ''].filter(Boolean).join(' ');
    const dirtyMark = dirtyStrokes.has(sid) ? ' ●' : '';
    return `<a class="${cls}" href="#${esc(sid)}" title="分类：${esc(CAT_LABELS[cat])}" style="display:inline-flex;align-items:center;gap:5px;"><i class="cat-dot ${esc(cat)}"></i><span>${esc(sid)} (${st.num_candidates}) · F:${fCnt}/G:${gCnt}${active ? '' : ' [停用]'}${dirtyMark}</span></a>`;
  }).join('');

  const legendHtml = legend.length ? `
    <div class="legend-bar">
      <strong style="color:#9aa4b2;">纯色 Mask 色卡：</strong>
      ${legend.map(it => `<span class="swatch-chip"><i style="background:${esc(it.hex)};"></i>${esc(it.object_name)}</span>`).join('')}
    </div>` : '';

  const bannerHtml = isLiveServer
    ? `<div class="notice live"><span>● <strong>动态标注服务已连接</strong>：可随时修改每条笔触的 <strong>开放性 / 非开放性 / 未分类</strong> 属性、<strong>无意图 / 有意图 Gold</strong>、意图描述与参评开关，点击「保存并同步到看板」即自动写入 <code>manifest.json</code> 并实时重算刷新 Pre-Stage B 看板。</span><a class="btn" href="./web/index.html" target="_blank">新标签打开看板 ↗</a></div>`
    : `<div class="notice offline"><span>⚠ 当前以静态 <code>file://</code> 打开（浏览模式）。要启用实时修改 Gold 与笔触分类并一键同步看板，请运行：<code>backend/.venv/bin/python experiments/pre_stage_b/serve_overview.py</code> 后访问 <code>http://127.0.0.1:8765</code></span></div>`;

  const sections = visibleStrokes.map(st => {
    const sid = st.stroke_id;
    const active = st.active !== false;
    const cat = getStrokeCategory(st);
    const ann = st.annotations || {};
    const freeSet = new Set(ann.intent_free_gold || []);
    const guidedSet = new Set(ann.intent_guided_gold || []);
    const prompt = ann.intent_guided_prompt || '';
    const refSrc = visualMode === 'mask'
      ? `./strokes/${sid}/mask_stroke_6px.png`
      : `./strokes/${sid}/stroke_6px.png`;
    const refFallback = `./strokes/${sid}/stroke_6px.png`;

    const cards = (st.candidates || []).map(cand => {
      const cid = cand.cand_id;
      const isF = freeSet.has(cid);
      const isG = guidedSet.has(cid);
      if (onlyGold && !isF && !isG) return '';
      const cardCls = isF && isG ? 'card is-both' : (isF ? 'card is-free' : (isG ? 'card is-guided' : 'card'));
      const imgSrc = visualMode === 'mask'
        ? `./strokes/${sid}/candidates_mask/${cid}.png`
        : `./strokes/${sid}/candidates/${cid}.png`;
      const imgFallback = `./strokes/${sid}/candidates/${cid}.png`;
      const ciBadge = cand.has_counter_intuitive ? '<span class="bad">反常识后穿</span>' : '';
      return `
        <div class="${cardCls}">
          <div class="card-head">
            <span><strong>${esc(cid)}</strong> <span style="color:#94a3b8;">(track ${esc(cand.track_id)}, cost=${esc(cand.cost)})</span></span>
            <span>${ciBadge}</span>
          </div>
          <img src="${esc(imgSrc)}" onerror="if(this.src!==this.dataset.fb)this.src=this.dataset.fb" data-fb="${esc(imgFallback)}" onclick="openLb(this.src)" loading="lazy" />
          <div class="seq">${esc(cand.occlusion_text || '（无前景主体相交）')}</div>
          <div class="meta">深度带：${esc(cand.summary)}</div>
          <div class="card-controls">
            <button type="button" class="gbtn ${isF ? 'on-free' : ''}" onclick="toggleGold('${esc(sid)}','${esc(cid)}','intent_free_gold')">${isF ? '✓ ' : ''}无意图 Gold</button>
            <button type="button" class="gbtn ${isG ? 'on-guided' : ''}" onclick="toggleGold('${esc(sid)}','${esc(cid)}','intent_guided_gold')">${isG ? '✓ ' : ''}有意图 Gold</button>
            <button type="button" class="gbtn" style="flex:0 0 auto;min-width:56px;" title="同时勾选/取消无意图与有意图" onclick="toggleBothGold('${esc(sid)}','${esc(cid)}')">双选</button>
          </div>
        </div>`;
    }).join('');

    const freeStr = (ann.intent_free_gold || []).join(', ') || '未标注';
    const guidedStr = (ann.intent_guided_gold || []).join(', ') || '未标注';
    const isDirty = dirtyStrokes.has(sid);

    return `
      <section id="${esc(sid)}" class="${active ? '' : 'inactive'}">
        <div class="sec-head">
          <h2>
            <span>${esc(sid)}</span>
            <span style="font-size:13px;color:#cbd5e1;font-weight:500;">共 ${st.num_candidates} 候选 · 来源：${esc(st.source_file)}</span>
            <span class="${active ? 'pill-active' : 'pill-inactive'}">${active ? '已启用评测' : '未参评'}</span>
            <span class="pill-cat-${esc(cat)}">${esc(CAT_LABELS[cat])}</span>
            ${isDirty ? '<span style="font-size:11.5px;color:#fcd34d;">● 未保存</span>' : ''}
          </h2>
          <div class="sec-actions">
            <div class="cat-seg" title="设置该笔触的开放性分类">
              <button type="button" class="${cat === 'open' ? 'sel-open' : ''}" onclick="setStrokeCategory('${esc(sid)}','open')">开放性</button>
              <button type="button" class="${cat === 'non_open' ? 'sel-non_open' : ''}" onclick="setStrokeCategory('${esc(sid)}','non_open')">非开放性</button>
              <button type="button" class="${cat === 'unclassified' ? 'sel-unclassified' : ''}" onclick="setStrokeCategory('${esc(sid)}','unclassified')">未分类</button>
            </div>
            <button type="button" class="btn" onclick="toggleActive('${esc(sid)}')">${active ? '设为停用' : '启用参评'}</button>
            <button type="button" class="btn" onclick="copyFreeToGuided('${esc(sid)}')">无意图 → 有意图</button>
            <button type="button" class="btn" onclick="copyGuidedToFree('${esc(sid)}')">有意图 → 无意图</button>
            <button type="button" class="btn" onclick="clearStrokeGold('${esc(sid)}')">清空本条 Gold</button>
            <button type="button" class="btn save-main ${isDirty ? 'dirty' : ''}" onclick="saveAndSync(['${esc(sid)}'])">保存本条并同步</button>
          </div>
        </div>
        <div class="ref-row">
          <div class="ref-img-wrap">
            <img class="ref-img" src="${esc(refSrc)}" onerror="if(this.src!==this.dataset.fb)this.src=this.dataset.fb" data-fb="${esc(refFallback)}" onclick="openLb(this.src)" />
          </div>
          <div class="ref-info">
            <div><strong>完整参考笔触（6px）</strong> · 遍历方向：<code>${esc(st.traversal_direction)}</code> · 涉及前景物体：${esc((st.intersected_objects || []).join('、') || '无（仅背景）')}</div>
            <div class="prompt-row">
              <strong style="color:#fcd34d;">有意图描述：</strong>
              <input class="prompt-input" type="text" value="${esc(prompt)}" placeholder="输入该笔触的绘画意图描述..." oninput="updatePrompt('${esc(sid)}', this.value)" />
            </div>
            <div class="gold-summary">
              <span><strong style="color:#86efac;">无意图 Gold (${freeSet.size})：</strong><code>${esc(freeStr)}</code></span>
              <span><strong style="color:#fcd34d;">有意图 Gold (${guidedSet.size})：</strong><code>${esc(guidedStr)}</code></span>
            </div>
          </div>
        </div>
        <div class="grid">${cards || '<div style="color:#94a3b8;padding:12px;">当前过滤条件下无匹配候选</div>'}</div>
      </section>`;
  }).join('');

  document.getElementById('app').innerHTML = `
    ${bannerHtml}
    <div class="toolbar">
      <div class="toolbar-col">
        ${catFilterHtml}
        <div class="jumps">${jumps || '<span style="color:#94a3b8;font-size:12.5px;">该分类下暂无笔触</span>'}</div>
      </div>
    </div>
    ${legendHtml}
    ${sections || '<div style="color:#94a3b8;padding:24px;text-align:center;background:var(--panel);border:1px solid var(--border);border-radius:10px;">当前笔触分类下暂无笔触，可切换上方筛选或修改任一条笔触的分类属性。</div>'}
  `;
  updateSaveBtn();
}

async function init() {
  if (window.location.protocol.startsWith('http')) {
    try {
      const resp = await fetch('/api/manifest', { cache: 'no-store' });
      if (resp.ok) {
        const data = await resp.json();
        if (data && data.manifest) {
          manifest = data.manifest;
          isLiveServer = true;
        }
      }
    } catch (_) {
      isLiveServer = false;
    }
  }
  const badge = document.getElementById('modeBadge');
  badge.textContent = isLiveServer ? '动态标注模式 (已连接)' : '静态离线预览';
  badge.className = 'mode-badge ' + (isLiveServer ? 'live' : 'offline');
  render();
}

init();
</script>
</body>
</html>"""


def write_overview_html(manifest: dict, output_root: Path = OUTPUT_ROOT) -> Path:
    """Generate overview.html with embedded manifest snapshot + live API support."""
    manifest_json = json.dumps(manifest, ensure_ascii=False)
    html = OVERVIEW_HTML_TEMPLATE.replace("__MANIFEST_JSON__", manifest_json)
    out_path = output_root / "overview.html"
    out_path.write_text(html, encoding="utf-8")
    return out_path


def prepare_selection(
    input_dir: Path = INPUT_DIR,
    output_root: Path = OUTPUT_ROOT,
    *,
    force: bool = False,
    render_solid: bool = True,
) -> dict:
    discovered = discover_stroke_inputs(input_dir)
    if not discovered:
        raise SystemExit(f"No JSON files found in {input_dir}")

    output_root.mkdir(parents=True, exist_ok=True)
    manifest_path = output_root / "manifest.json"
    existing_manifest: dict = {}
    existing_by_id: dict[str, dict] = {}
    if manifest_path.is_file():
        existing_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for st in existing_manifest.get("strokes", []):
            existing_by_id[st["stroke_id"]] = st

    base_scene = load_scene("living_room", SCENES_ROOT)
    scene_dir = SCENES_ROOT / "living_room"
    canvas_cache: dict[tuple[tuple[str, int], ...], tuple[Scene, dict[int, Image.Image], tuple[int, int, int, int]]] = {}

    manifest_strokes: list[dict] = []
    updated_ids: list[str] = []

    for stroke_id, path in discovered:
        s_num = extract_stroke_num(stroke_id)
        prev = existing_by_id.get(stroke_id)
        sdir = output_root / "strokes" / stroke_id
        cand_dir = sdir / "candidates"

        # Preserve existing stroke byte-for-byte if same source_file and assets exist
        if (
            not force
            and prev is not None
            and prev.get("source_file") == path.name
            and (sdir / "stroke_6px.png").is_file()
            and cand_dir.is_dir()
            and len(list(cand_dir.glob("C*.png"))) == prev.get("num_candidates")
        ):
            prev.setdefault("stroke_category", "unclassified")
            manifest_strokes.append(prev)
            print(f"{stroke_id} ({path.name}) | preserved existing ({prev['num_candidates']} candidates)")
            continue

        raw_data = json.loads(path.read_text(encoding="utf-8"))
        stroke_pts, depths = parse_stroke_json(raw_data)
        depth_sig = tuple(sorted((k, int(v)) for k, v in depths.items()))
        if depth_sig not in canvas_cache:
            scene = apply_depths(base_scene, depths)
            canvases, crop_box = load_layer_rgba_images(scene, scene_dir)
            canvas_cache[depth_sig] = (scene, canvases, crop_box)
        scene, canvases, crop_box = canvas_cache[depth_sig]

        solved = solve(scene, stroke_pts)
        tracks = solved["tracks"]

        for stale in (cand_dir, sdir / "candidates_mask", sdir / "grids_mask"):
            if stale.exists():
                shutil.rmtree(stale)
        cand_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, sdir / "source_stroke.json")

        ordered_depths = sorted(canvases.keys(), reverse=True)
        clean_full = Image.new("RGBA", (scene.width, scene.height), (0, 0, 0, 255))
        for d in ordered_depths:
            clean_full.alpha_composite(canvases[d])
        clean_full.crop(crop_box).convert("RGB").save(sdir / "clean.png")

        ref_pts = [(p.x, p.y) for p in flatten_candidate_points(tracks[0])]
        stroke_full = clean_full.copy()
        draw_solid_polyline(stroke_full, ref_pts, (*STROKE_RGB, 255), LINE_WIDTH)
        stroke_full.crop(crop_box).convert("RGB").save(sdir / "stroke_6px.png")

        candidates_meta: list[dict] = []
        intersected_union: set[str] = set()
        direction = "left_to_right"

        for c_idx, track in enumerate(tracks, start=1):
            cand_id = f"C{c_idx:02d}"
            gt, _ = compute_ground_truth(scene, {"candidate": track}, crop_box)
            direction = gt["stroke_overview"]["traversal_direction"]
            seq_text = " → ".join(
                f"{it['object_name']}({'前' if it['relation'] == 'in_front_of' else '后'})"
                for it in gt["ordered_interactions"]
            )
            for s in gt["object_summary"]:
                if s["intersected"]:
                    intersected_union.add(s["object_name"])

            occ_img = render_occlude_6px(scene, canvases, crop_box, track, lw=LINE_WIDTH)
            occ_img.save(cand_dir / f"{cand_id}.png")

            candidates_meta.append(
                {
                    "cand_id": cand_id,
                    "track_id": track["id"],
                    "cost": track["cost"],
                    "summary": track["summary"],
                    "occlusion_text": seq_text,
                    "visible_breaks_count": gt["stroke_overview"]["visible_breaks_count"],
                    "has_counter_intuitive": bool(gt["spatial_depth_inference"]["counter_intuitive_occlusions"]),
                    "counter_intuitive": gt["spatial_depth_inference"]["counter_intuitive_occlusions"],
                    "ordered_interactions": [
                        {"step": it["step"], "object_name": it["object_name"], "relation": it["relation"]}
                        for it in gt["ordered_interactions"]
                    ],
                }
            )

        permutations: dict[str, dict] = {}
        cand_ids = [c["cand_id"] for c in candidates_meta]
        grids_root = sdir / "grids"
        if grids_root.exists():
            shutil.rmtree(grids_root)
        for p_idx in (1, 2):
            perm_name = f"perm_{p_idx}"
            rng = random.Random(20261201 + s_num * 100 + p_idx)
            shuffled = list(cand_ids)
            rng.shuffle(shuffled)
            if p_idx == 2 and shuffled == permutations["perm_1"]["order"] and len(shuffled) > 1:
                shuffled = shuffled[1:] + shuffled[:1]

            option_to_cand = {f"#{i + 1}": cid for i, cid in enumerate(shuffled)}
            cand_to_option = {cid: f"#{i + 1}" for i, cid in enumerate(shuffled)}

            pdir = grids_root / perm_name
            pdir.mkdir(parents=True, exist_ok=True)
            grid_files: list[str] = []
            for page_idx in range(0, len(shuffled), PER_PAGE):
                chunk = shuffled[page_idx : page_idx + PER_PAGE]
                items = [(f"#{page_idx + j + 1}", cand_dir / f"{cid}.png") for j, cid in enumerate(chunk)]
                page_no = page_idx // PER_PAGE + 1
                grid_name = f"grid_page_{page_no}.png"
                build_contact_sheet(items, pdir / grid_name)
                grid_files.append(grid_name)

            permutations[perm_name] = {
                "order": shuffled,
                "option_to_cand": option_to_cand,
                "cand_to_option": cand_to_option,
                "grid_pages": grid_files,
            }

        default_prompt = infer_default_prompt_from_filename(path.name)
        manifest_strokes.append(
            {
                "stroke_id": stroke_id,
                "source_file": path.name,
                "num_candidates": len(candidates_meta),
                "traversal_direction": direction,
                "intersected_objects": sorted(intersected_union),
                "candidates": candidates_meta,
                "permutations": permutations,
                "annotations": {
                    "intent_free_gold": [],
                    "intent_free_implausible": [
                        c["cand_id"] for c in candidates_meta if c["has_counter_intuitive"]
                    ],
                    "intent_guided_prompt": default_prompt,
                    "intent_guided_gold": [],
                },
                "active": True,
                "stroke_category": "unclassified",
            }
        )
        updated_ids.append(stroke_id)
        print(
            f"{stroke_id} ({path.name}) | NEW/UPDATED | N={len(candidates_meta)} candidates | "
            f"objects={sorted(intersected_union)} | prompt={default_prompt!r}"
        )

    manifest = {
        "experiment": existing_manifest.get("experiment", "Pre-Stage B Full-Candidate Depth Selection"),
        "scene_id": existing_manifest.get("scene_id", "living_room"),
        "line_width": int(existing_manifest.get("line_width", LINE_WIDTH)),
        "strokes": manifest_strokes,
    }
    if "color_legend_shuffled" in existing_manifest:
        manifest["color_legend_shuffled"] = existing_manifest["color_legend_shuffled"]

    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    if render_solid:
        from prepare_solid_assets import prepare_solid_assets  # noqa: E402

        manifest = prepare_solid_assets(output_root, include_inactive=False)

    write_overview_html(manifest, output_root)
    print(f"\nPrepared {len(manifest_strokes)} strokes ({len(updated_ids)} new/updated) -> {output_root}")
    print(f"Overview page -> {output_root / 'overview.html'}")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Incrementally prepare Pre-Stage B strokes and overview.")
    parser.add_argument("--input-dir", type=Path, default=INPUT_DIR)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_ROOT)
    parser.add_argument("--force", action="store_true", help="Re-solve and re-render all strokes.")
    parser.add_argument("--no-solid", action="store_true", help="Skip solid-color mask asset generation.")
    args = parser.parse_args()
    prepare_selection(
        args.input_dir,
        args.output_dir,
        force=args.force,
        render_solid=not args.no_solid,
    )


if __name__ == "__main__":
    main()
