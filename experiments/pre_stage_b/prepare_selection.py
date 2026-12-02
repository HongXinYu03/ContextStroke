"""Prepare Pre-Stage B (Full-Candidate Selection) dataset from 4 exported stroke JSONs.

For each stroke in C:\\Users\\78324\\Desktop\\experiments\\selection_json\\stroke_XX\\:
1. Run ContextStroke solve() to obtain ALL N depth candidates.
2. Compute exact pixel-level occlusion sequence text for every candidate.
3. Render 6px reference unoccluded stroke_6px.png + all N occlude_6px candidate PNGs.
4. Build 2 deterministic random permutations (perm_1, perm_2) and 2x3 paginated
   contact sheets (6 candidates per page, labeled #1..#N) for S-b / S-c.
5. Generate an offline overview.html so the user can quickly inspect all candidates
   and specify intent_free Gold / intent_guided prompts before running VLM selection.
"""

from __future__ import annotations

import json
import math
import random
import shutil
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))
sys.path.insert(0, str(REPO_ROOT / "experiments" / "pre_stage"))

from contextstroke.algorithm.scene import Scene, apply_depths, load_scene  # noqa: E402
from contextstroke.algorithm.sampling import ALPHA  # noqa: E402
from contextstroke.algorithm.solve import solve  # noqa: E402
from prepare_cases import (  # noqa: E402
    STROKE_RGB,
    compute_ground_truth,
    draw_solid_polyline,
    flatten_candidate_points,
    load_layer_rgba_images,
)

INPUT_DIR = Path(r"C:\Users\78324\Desktop\experiments\selection_json")
OUTPUT_ROOT = Path(r"C:\Users\78324\Desktop\experiments\pre_stage_b")
SCENES_ROOT = REPO_ROOT / "backend" / "scenes"

LINE_WIDTH = 6
GRID_COLS = 3
GRID_ROWS = 2
PER_PAGE = GRID_COLS * GRID_ROWS  # 6 candidates per 2x3 page
CELL_W = 720
CELL_H = 480


def load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/simhei.ttf",
    ):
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
        # High-contrast badge in top-left corner of cell
        bbox = draw.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        bx0, by0 = x0 + 10, y0 + 10
        bx1, by1 = bx0 + tw + 24, by0 + th + 16
        draw.rounded_rectangle((bx0, by0, bx1, by1), radius=8, fill=(20, 20, 24), outline=(240, 162, 2), width=3)
        draw.text((bx0 + 12, by0 + 6), label, fill=(255, 220, 90), font=font)

    sheet.save(out_path, optimize=True)


def write_overview_html(manifest: dict) -> None:
    """Generate an offline HTML gallery showing all N candidates per stroke with Gold annotations."""
    blocks: list[str] = []
    nav_anchors: list[str] = []
    for st in manifest["strokes"]:
        sid = st["stroke_id"]
        is_active = st.get("active", True)
        ann = st.get("annotations") or {}
        free_gold = set(ann.get("intent_free_gold") or [])
        guided_gold = set(ann.get("intent_guided_gold") or [])
        guided_prompt = ann.get("intent_guided_prompt") or ""
        nav_anchors.append(
            f'<a class="jump" href="#{sid}">{sid} ({st["num_candidates"]}){"" if is_active else " [未参评]"}</a>'
        )

        cards = []
        for cand in st["candidates"]:
            cid = cand["cand_id"]
            in_free = cid in free_gold
            in_guided = cid in guided_gold
            gold_badges = ""
            if in_free and in_guided:
                gold_badges = '<span class="gold-pill">✓ 正确候选 (无意图 + 有意图 Gold)</span>'
            elif in_free:
                gold_badges = '<span class="gold-pill">✓ 正确候选 (无意图 Gold)</span>'
            elif in_guided:
                gold_badges = '<span class="gold-pill">✓ 正确候选 (有意图 Gold)</span>'
            ci_badge = '<span class="bad">含反常识后穿</span>' if cand["has_counter_intuitive"] else ""
            card_cls = "card is-gold" if (in_free or in_guided) else "card"
            cards.append(
                f"""<div class="{card_cls}" data-gold="{'1' if (in_free or in_guided) else '0'}">
                  <div class="card-head"><strong>{cid}</strong> (track {cand['track_id']}, cost={cand['cost']}) {gold_badges} {ci_badge}</div>
                  <img src="./strokes/{sid}/candidates/{cid}.png" onclick="openLb(this.src)" />
                  <div class="seq">{cand['occlusion_text']}</div>
                  <div class="meta">深度带：{cand['summary']}</div>
                </div>"""
            )

        gold_info_html = ""
        if is_active:
            free_str = ", ".join(ann.get("intent_free_gold") or []) or "—"
            guided_str = ", ".join(ann.get("intent_guided_gold") or []) or "—"
            gold_info_html = (
                f'<div><strong style="color:#86efac;">无意图正确集合（Gold）：</strong><code>{free_str}</code>（共 {len(free_gold)} 个）</div>'
                f'<div><strong style="color:#fcd34d;">有意图设定：</strong>「{guided_prompt}」 → <code>{guided_str}</code>（共 {len(guided_gold)} 个）</div>'
            )
        else:
            gold_info_html = '<div><span class="muted-pill">本条笔触暂未纳入 Pre-Stage B 正式评测</span></div>'

        blocks.append(
            f"""<section id="{sid}" class="{'inactive' if not is_active else ''}">
              <h2>{sid} — 共 {st['num_candidates']} 个候选（来源：{st['source_file']}）{'' if is_active else ' · [未参评]'}</h2>
              <div class="ref-row">
                <img class="ref-img" src="./strokes/{sid}/stroke_6px.png" onclick="openLb(this.src)" />
                <div class="ref-info">
                  <div><strong>无遮挡完整笔触参考图（6px）</strong> · 遍历方向：<code>{st['traversal_direction']}</code> · 涉及主体：{', '.join(st['intersected_objects'])}</div>
                  {gold_info_html}
                </div>
              </div>
              <div class="grid">{''.join(cards)}</div>
            </section>"""
        )

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Pre-Stage B 全量深度候选总览（含正确 Gold 标注）</title>
<style>
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:#0f1115; color:#eceff4; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif; }}
  header {{ position:sticky; top:0; z-index:30; display:flex; align-items:center; justify-content:space-between; gap:14px; flex-wrap:wrap; padding:12px 24px; background:rgba(15,17,21,.95); border-bottom:1px solid #2c3342; }}
  .brand {{ font-weight:700; font-size:16px; display:flex; align-items:center; gap:10px; }}
  .dot {{ width:10px; height:10px; border-radius:50%; background:#f0a202; }}
  .tabs {{ display:flex; gap:8px; flex-wrap:wrap; align-items:center; }}
  .tab {{ padding:6px 12px; border-radius:8px; border:1px solid #2c3342; background:#171a21; color:#cbd5e1; font-size:13px; text-decoration:none; }}
  .tab.primary {{ background:#f0a202; color:#141414; border-color:#f0a202; font-weight:650; }}
  main {{ width:100%; max-width:min(96vw,2200px); margin:0 auto; padding:20px 24px 60px; }}
  .toolbar {{ display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:12px; margin-bottom:18px; }}
  .jumps {{ display:flex; gap:8px; flex-wrap:wrap; }}
  .jump {{ padding:5px 10px; border-radius:8px; background:#171a21; border:1px solid #2c3342; color:#7dd3fc; font-size:12.5px; text-decoration:none; }}
  .filter-btn {{ padding:6px 12px; border-radius:8px; background:#1f242e; border:1px solid #364156; color:#eceff4; font-size:12.5px; cursor:pointer; }}
  .filter-btn.active {{ background:rgba(34,197,94,.22); border-color:#22c55e; color:#86efac; font-weight:650; }}
  section {{ margin-bottom:40px; border-top:1px solid #2c3342; padding-top:20px; scroll-margin-top:70px; }}
  section.inactive {{ opacity:.65; }}
  h2 {{ font-size:17px; color:#f0a202; margin:0 0 12px; }}
  .ref-row {{ display:flex; gap:16px; align-items:center; flex-wrap:wrap; margin-bottom:16px; background:#171a21; padding:12px 14px; border-radius:10px; border:1px solid #2c3342; }}
  .ref-img {{ width:260px; border-radius:6px; cursor:zoom-in; }}
  .ref-info {{ font-size:13px; line-height:1.85; color:#cbd5e1; flex:1; min-width:260px; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(300px, 1fr)); gap:12px; }}
  .card {{ background:#171a21; border:1px solid #2c3342; border-radius:10px; padding:10px; }}
  .card.is-gold {{ border:2px solid #22c55e; background:rgba(34,197,94,.07); box-shadow:0 0 0 1px rgba(34,197,94,.2) inset; }}
  .card-head {{ font-size:13px; margin-bottom:6px; display:flex; align-items:center; gap:6px; flex-wrap:wrap; }}
  .card img {{ width:100%; border-radius:6px; cursor:zoom-in; display:block; margin-bottom:6px; }}
  .seq {{ font-size:12px; color:#e2e8f0; font-family:Consolas,monospace; margin-bottom:4px; }}
  .meta {{ font-size:11px; color:#94a3b8; }}
  .gold-pill {{ background:rgba(34,197,94,.2); color:#86efac; border:1px solid rgba(34,197,94,.45); border-radius:999px; padding:1px 8px; font-size:11px; font-weight:650; }}
  .bad {{ background:rgba(244,63,94,.2); color:#fda4af; border:1px solid rgba(244,63,94,.4); border-radius:999px; padding:1px 7px; font-size:11px; }}
  .muted-pill {{ background:#232938; color:#94a3b8; border:1px solid #364156; border-radius:999px; padding:2px 8px; font-size:11.5px; }}
  #lb {{ position:fixed; inset:0; background:rgba(0,0,0,.92); display:none; align-items:center; justify-content:center; z-index:99; cursor:zoom-out; }}
  #lb.open {{ display:flex; }}
  #lb img {{ max-width:96vw; max-height:94vh; border-radius:8px; }}
</style>
</head>
<body>
<header>
  <div class="brand"><span class="dot"></span>Pre-Stage B 全量深度候选图库（含正确 Gold 标注）</div>
  <div class="tabs">
    <a class="tab" href="../pre_stage/web/index.html">Pre-Stage A：VLM 遮挡感知</a>
    <a class="tab primary" href="./web/index.html">← 返回 Pre-Stage B 实验看板</a>
  </div>
</header>
<main>
  <div class="toolbar">
    <div class="jumps">{''.join(nav_anchors)}</div>
    <button id="toggleGold" class="filter-btn" type="button" onclick="toggleOnlyGold()">仅看正确候选（Gold）</button>
  </div>
  {''.join(blocks)}
</main>
<div id="lb" onclick="this.classList.remove('open')"><img id="lb-img" src="" /></div>
<script>
let onlyGold = false;
function toggleOnlyGold() {{
  onlyGold = !onlyGold;
  const btn = document.getElementById('toggleGold');
  btn.classList.toggle('active', onlyGold);
  btn.textContent = onlyGold ? '显示全部候选' : '仅看正确候选（Gold）';
  document.querySelectorAll('.card').forEach(el => {{
    el.style.display = (onlyGold && el.dataset.gold !== '1') ? 'none' : '';
  }});
}}
function openLb(src) {{ document.getElementById('lb-img').src = src; document.getElementById('lb').classList.add('open'); }}
window.addEventListener('keydown', e => {{ if (e.key === 'Escape') document.getElementById('lb').classList.remove('open'); }});
</script>
</body>
</html>"""
    (OUTPUT_ROOT / "overview.html").write_text(html, encoding="utf-8")


def main() -> None:
    files = sorted(INPUT_DIR.rglob("*.json"))
    if not files:
        raise SystemExit(f"No JSON files found in {INPUT_DIR}")

    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    base_scene = load_scene("living_room", SCENES_ROOT)
    scene_dir = SCENES_ROOT / "living_room"
    canvas_cache: dict[tuple[tuple[str, int], ...], tuple[Scene, dict[int, Image.Image], tuple[int, int, int, int]]] = {}

    manifest_strokes: list[dict] = []

    for s_idx, path in enumerate(files, start=1):
        stroke_id = f"stroke_{s_idx:02d}"
        data = json.loads(path.read_text(encoding="utf-8"))
        depths = data.get("depths") or {}
        depth_sig = tuple(sorted((k, int(v)) for k, v in depths.items()))
        if depth_sig not in canvas_cache:
            scene = apply_depths(base_scene, depths)
            canvases, crop_box = load_layer_rgba_images(scene, scene_dir)
            canvas_cache[depth_sig] = (scene, canvases, crop_box)
        scene, canvases, crop_box = canvas_cache[depth_sig]

        solved = solve(scene, data["stroke"])
        tracks = solved["tracks"]

        sdir = OUTPUT_ROOT / "strokes" / stroke_id
        cand_dir = sdir / "candidates"
        cand_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, sdir / "source_stroke.json")

        # Clean & 6px unoccluded reference stroke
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

        # Build 2 deterministic random permutations (perm_1, perm_2) and 2x3 paginated contact sheets.
        permutations: dict[str, dict] = {}
        cand_ids = [c["cand_id"] for c in candidates_meta]
        for p_idx in (1, 2):
            perm_name = f"perm_{p_idx}"
            rng = random.Random(20261201 + s_idx * 100 + p_idx)
            shuffled = list(cand_ids)
            rng.shuffle(shuffled)
            # Ensure perm_2 is genuinely different from perm_1
            if p_idx == 2 and shuffled == permutations["perm_1"]["order"] and len(shuffled) > 1:
                shuffled = shuffled[1:] + shuffled[:1]

            option_to_cand = {f"#{i + 1}": cid for i, cid in enumerate(shuffled)}
            cand_to_option = {cid: f"#{i + 1}" for i, cid in enumerate(shuffled)}

            pdir = sdir / "grids" / perm_name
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
                    "intent_guided_prompt": "",
                    "intent_guided_gold": [],
                },
            }
        )
        print(
            f"{stroke_id} ({path.name}) | N={len(candidates_meta)} candidates | "
            f"objects={sorted(intersected_union)} | 2x3 pages={len(permutations['perm_1']['grid_pages'])}"
        )

    manifest = {
        "experiment": "Pre-Stage B Full-Candidate Depth Selection",
        "scene_id": "living_room",
        "line_width": LINE_WIDTH,
        "strokes": manifest_strokes,
    }
    (OUTPUT_ROOT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    write_overview_html(manifest)
    print(f"\nPrepared {len(manifest_strokes)} strokes -> {OUTPUT_ROOT}")
    print(f"Open candidate overview: {OUTPUT_ROOT / 'overview.html'}")


if __name__ == "__main__":
    main()
