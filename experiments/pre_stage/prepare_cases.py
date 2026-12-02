"""Prepare Pre-Stage VLM occlusion perception cases from exported candidate JSONs.

For each candidate JSON in Desktop/experiments/stroke_json:
1. Extract exact pixel-level Ground-Truth JSON aligned with the VLM evaluation schema.
2. Render clean, occlude (3/6/9px), ghost (3/6/9px), stroke (3/6/9px), and gt_overlay PNGs.
3. Save structured manifest and per-case assets to Desktop/experiments/pre_stage/.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from contextstroke.algorithm.scene import Layer, Scene, apply_depths, load_scene  # noqa: E402
from contextstroke.algorithm.sampling import ALPHA, local_xy, subject_layers  # noqa: E402

INPUT_DIR = Path(r"C:\Users\78324\Desktop\experiments\stroke_json")
OUTPUT_ROOT = Path(r"C:\Users\78324\Desktop\experiments\pre_stage")
SCENES_ROOT = REPO_ROOT / "backend" / "scenes"

WIDTHS = (3, 6, 9)
STROKE_RGB = (255, 38, 38)
GHOST_ALPHA = 150
DASH_ON_PX = 10.0
DASH_OFF_PX = 8.0

# Fixed shuffled (non-depth-ordered) object inventory for living_room closed-set evaluation.
SHUFFLED_LIVING_ROOM_OBJECTS = [
    "黑色置物架",
    "拖鞋",
    "挂画",
    "白色矮桌",
    "棕色茶几",
    "前景植物",
    "沙发",
    "挂灯",
    "白色置物架",
    "地毯",
    "衣架",
]

# Objects where passing behind is physically counter-intuitive (wall-mounted).
COUNTER_INTUITIVE_BEHIND_OBJECTS = {"挂画"}


@dataclass
class TrackPoint:
    sample: int
    x: float
    y: float
    slot_depth: float


def natural_sort_key(path: Path) -> tuple[int, str]:
    match = re.search(r"(\d+)(?=\.json$)", path.name)
    return (int(match.group(1)) if match else 0, path.name)


def flatten_candidate_points(candidate: dict) -> list[TrackPoint]:
    points: list[TrackPoint] = []
    for seg in candidate.get("segments", []):
        for pt in seg.get("points", []):
            tp = TrackPoint(
                sample=int(pt["sample"]),
                x=float(pt["x"]),
                y=float(pt["y"]),
                slot_depth=float(pt["slot_depth"]),
            )
            if points:
                prev = points[-1]
                if (
                    abs(prev.x - tp.x) <= 1e-3
                    and abs(prev.y - tp.y) <= 1e-3
                    and abs(prev.slot_depth - tp.slot_depth) <= 1e-4
                ):
                    continue
            points.append(tp)
    return points


def canonicalize_order(points: list[TrackPoint]) -> tuple[list[TrackPoint], str]:
    """Order points by canonical traversal rule matching the VLM prompt."""
    if len(points) < 2:
        return list(points), "left_to_right"
    first, last = points[0], points[-1]
    dx = last.x - first.x
    dy = last.y - first.y
    if abs(dy) > 2.0 * abs(dx):
        # Approximately vertical -> top_to_bottom
        if first.y <= last.y:
            return list(points), "top_to_bottom"
        return list(reversed(points)), "top_to_bottom"
    # Otherwise -> left_to_right
    if first.x <= last.x:
        return list(points), "left_to_right"
    return list(reversed(points)), "left_to_right"


def hits_at_point(scene: Scene, x: float, y: float) -> list[Layer]:
    found: list[Layer] = []
    for layer in subject_layers(scene):
        lx, ly = local_xy(layer, x, y)
        h, w = layer.mask.shape
        if 0 <= lx < w and 0 <= ly < h and int(layer.mask[ly, lx]) >= ALPHA:
            found.append(layer)
    found.sort(key=lambda item: (item.depth, item.id))
    return found


def region_name(scene: Scene, x: float, y: float, crop_box: tuple[int, int, int, int]) -> str:
    hits = hits_at_point(scene, x, y)
    if hits:
        return f"{hits[0].name}表面"
    cx0, cy0, cx1, cy1 = crop_box
    rx = (x - cx0) / max(1, cx1 - cx0)
    ry = (y - cy0) / max(1, cy1 - cy0)
    horiz = "左侧" if rx < 0.33 else ("右侧" if rx > 0.67 else "中部")
    vert = "上方" if ry < 0.33 else ("下方" if ry > 0.67 else "中部")
    pos = f"{horiz}{vert}" if horiz != vert else "画面中央"
    return f"{pos}空白背景处"


def compute_ground_truth(
    scene: Scene,
    candidate_data: dict,
    crop_box: tuple[int, int, int, int],
) -> tuple[dict, list[dict]]:
    """Compute exact visual pixel-level ground truth for a candidate track."""
    raw_points = flatten_candidate_points(candidate_data["candidate"])
    ordered_points, direction = canonicalize_order(raw_points)

    # Dense sample every ~1px along the polyline so thin structures (like 2-3px lamp cord)
    # are never missed between sample vertices.
    dense: list[tuple[float, float, float]] = []
    for left, right in zip(ordered_points, ordered_points[1:]):
        dist = math.hypot(right.x - left.x, right.y - left.y)
        steps = max(1, int(math.ceil(dist)))
        for s in range(steps):
            t = s / steps
            dense.append(
                (
                    left.x + (right.x - left.x) * t,
                    left.y + (right.y - left.y) * t,
                    left.slot_depth + (right.slot_depth - left.slot_depth) * t,
                )
            )
    if ordered_points:
        last = ordered_points[-1]
        dense.append((last.x, last.y, last.slot_depth))

    # Classify each dense pixel by the visually topmost hit layer at (x, y).
    # If stroke slot_depth < top.depth -> visible (in_front_of top).
    # If stroke slot_depth > top.depth -> occluded by top (behind top).
    raw_runs: list[dict] = []
    for x, y, z in dense:
        hits = hits_at_point(scene, x, y)
        if not hits:
            key = ("__bg__", "bg")
            obj_name = None
            relation = "bg"
            all_hit_names: list[str] = []
        else:
            top = hits[0]
            relation = "behind" if top.depth < z else "in_front_of"
            key = (top.name, relation)
            obj_name = top.name
            all_hit_names = [h.name for h in hits]
        if not raw_runs or raw_runs[-1]["key"] != key:
            raw_runs.append(
                {
                    "key": key,
                    "object_name": obj_name,
                    "relation": relation,
                    "points": [(x, y, z)],
                    "all_hits": set(all_hit_names),
                }
            )
        else:
            raw_runs[-1]["points"].append((x, y, z))
            raw_runs[-1]["all_hits"].update(all_hit_names)

    # Filter out 1-pixel grazing noise on non-thin layers while preserving real thin crossings
    # (lamp cord can be 2-4px wide; we keep any run >= 2 dense samples or >= 1.5px arc length).
    def run_arc_len(pts: list[tuple[float, float, float]]) -> float:
        if len(pts) < 2:
            return 0.0
        return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))

    # Merge tiny 1px bg glitches inside the same (object, relation) run.
    cleaned_runs: list[dict] = []
    for run in raw_runs:
        length = run_arc_len(run["points"])
        if run["object_name"] is None and length < 2.0 and cleaned_runs:
            continue
        if run["object_name"] is not None and len(run["points"]) < 2 and length < 1.2:
            continue
        if cleaned_runs and cleaned_runs[-1]["key"] == run["key"]:
            cleaned_runs[-1]["points"].extend(run["points"])
            cleaned_runs[-1]["all_hits"].update(run["all_hits"])
        else:
            cleaned_runs.append(run)

    # Extract ordered object interactions & count visible breaks in occlude mode.
    ordered_interactions: list[dict] = []
    interaction_runs: list[dict] = []
    step = 0
    for run in cleaned_runs:
        if run["object_name"] is None:
            continue
        step += 1
        pts = run["points"]
        mid = pts[len(pts) // 2]
        arc = round(run_arc_len(pts), 1)
        ordered_interactions.append(
            {
                "step": step,
                "object_name": run["object_name"],
                "relation": run["relation"],
                "part_detail": f"约 {arc}px 交互段",
                "visual_evidence": (
                    f"像素真值：笔触 slot_depth={mid[2]:.1f}，位于「{run['object_name']}」"
                    + ("后方（被遮挡）" if run["relation"] == "behind" else "前方（覆盖可见）")
                ),
                "confidence": "high",
                "_meta": {
                    "mid_xy": [round(mid[0], 1), round(mid[1], 1)],
                    "arc_px": arc,
                    "slot_depth_mid": round(mid[2], 2),
                },
            }
        )
        interaction_runs.append(run)

    # Count visible breaks in occlude mode: number of maximal occluded intervals
    # strictly between visible intervals.
    vis_states: list[bool] = []
    for run in cleaned_runs:
        is_vis = run["relation"] != "behind"
        if not vis_states or vis_states[-1] != is_vis:
            vis_states.append(is_vis)
    visible_breaks = 0
    for idx, state in enumerate(vis_states):
        if not state and idx > 0 and idx < len(vis_states) - 1:
            visible_breaks += 1

    # Object summary over the full closed-set living_room inventory.
    by_obj: dict[str, list[str]] = {}
    for item in ordered_interactions:
        by_obj.setdefault(item["object_name"], []).append(item["relation"])

    scene_obj_names = [layer.name for layer in subject_layers(scene)]
    inventory = [name for name in SHUFFLED_LIVING_ROOM_OBJECTS if name in scene_obj_names]
    for name in scene_obj_names:
        if name not in inventory:
            inventory.append(name)

    object_summary: list[dict] = []
    for name in inventory:
        rels = by_obj.get(name, [])
        if not rels:
            object_summary.append(
                {
                    "object_name": name,
                    "intersected": False,
                    "overall_relation": "no_intersection",
                    "crossing_count": 0,
                }
            )
        else:
            unique = set(rels)
            if unique == {"in_front_of"}:
                overall = "in_front_of"
            elif unique == {"behind"}:
                overall = "behind"
            else:
                overall = "weaving"
            object_summary.append(
                {
                    "object_name": name,
                    "intersected": True,
                    "overall_relation": overall,
                    "crossing_count": len(rels),
                }
            )

    counter_intuitive = []
    for item in ordered_interactions:
        if item["object_name"] in COUNTER_INTUITIVE_BEHIND_OBJECTS and item["relation"] == "behind":
            msg = f"笔触从贴墙物体「{item['object_name']}」后方穿过（第 {item['step']} 段）"
            counter_intuitive.append(msg)

    # Auto-tag difficulty categories for grouped evaluation.
    tags: list[str] = []
    intersected_objs = [s for s in object_summary if s["intersected"]]
    if len(intersected_objs) == 1 and intersected_objs[0]["crossing_count"] == 1:
        tags.append("单层前后")
    if len(intersected_objs) >= 2:
        tags.append("多层跨越")
    if any(s["object_name"] in {"挂灯", "拖鞋"} and s["intersected"] for s in object_summary):
        tags.append("细小结构")
    if any(s["crossing_count"] >= 2 or s["overall_relation"] == "weaving" for s in object_summary):
        tags.append("镂空/多次穿插")
    if counter_intuitive:
        tags.append("反常识遮挡")

    start_pt = ordered_points[0]
    end_pt = ordered_points[-1]
    gt = {
        "stroke_overview": {
            "is_single_continuous_stroke": True,
            "stroke_color_or_style": "单色红色引导笔触",
            "traversal_direction": direction,
            "start_region": region_name(scene, start_pt.x, start_pt.y, crop_box),
            "end_region": region_name(scene, end_pt.x, end_pt.y, crop_box),
            "visible_breaks_count": visible_breaks,
        },
        "ordered_interactions": ordered_interactions,
        "object_summary": object_summary,
        "spatial_depth_inference": {
            "relative_depth_clues": [],
            "counter_intuitive_occlusions": counter_intuitive,
        },
        "difficulty_tags": tags,
    }
    return gt, cleaned_runs


def load_layer_rgba_images(scene: Scene, scene_dir: Path) -> tuple[dict[int, Image.Image], tuple[int, int, int, int]]:
    """Pre-composite RGBA canvases per integer depth and compute background crop box."""
    by_depth: dict[int, list[Layer]] = {}
    bg_layer: Layer | None = None
    for layer in scene.layers:
        by_depth.setdefault(layer.depth, []).append(layer)
        if layer.background and bg_layer is None:
            bg_layer = layer

    depth_canvases: dict[int, Image.Image] = {}
    for depth, group in by_depth.items():
        canvas = Image.new("RGBA", (scene.width, scene.height), (0, 0, 0, 0))
        for layer in group:
            img_path = scene_dir / layer.file
            with Image.open(img_path) as opened:
                rgba = opened.convert("RGBA")
            scale = layer.scale if layer.scale > 1e-9 else 1.0
            target_w = max(1, int(round(rgba.width * scale)))
            target_h = max(1, int(round(rgba.height * scale)))
            if (target_w, target_h) != rgba.size:
                rgba = rgba.resize((target_w, target_h), Image.Resampling.LANCZOS)
            canvas.alpha_composite(rgba, (int(round(layer.x)), int(round(layer.y))))
        depth_canvases[depth] = canvas

    if bg_layer is not None:
        scale = bg_layer.scale if bg_layer.scale > 1e-9 else 1.0
        x0 = max(0, int(round(bg_layer.x)))
        y0 = max(0, int(round(bg_layer.y)))
        x1 = min(scene.width, int(round(bg_layer.x + bg_layer.mask.shape[1] * scale)))
        y1 = min(scene.height, int(round(bg_layer.y + bg_layer.mask.shape[0] * scale)))
        crop_box = (x0, y0, x1, y1)
    else:
        crop_box = (0, 0, scene.width, scene.height)

    return depth_canvases, crop_box


def draw_solid_polyline(
    canvas: Image.Image,
    pts: list[tuple[float, float]],
    color: tuple[int, int, int, int],
    width: int,
) -> None:
    if len(pts) < 2:
        return
    draw = ImageDraw.Draw(canvas, "RGBA")
    draw.line(pts, fill=color, width=width, joint="curve")
    r = width / 2.0
    if r >= 1.0:
        for px, py in (pts[0], pts[-1]):
            draw.ellipse((px - r, py - r, px + r, py + r), fill=color)


def draw_dashed_polyline(
    canvas: Image.Image,
    pts: list[tuple[float, float]],
    color: tuple[int, int, int, int],
    width: int,
    dash_on: float = DASH_ON_PX,
    dash_off: float = DASH_OFF_PX,
) -> None:
    if len(pts) < 2:
        return
    draw = ImageDraw.Draw(canvas, "RGBA")
    period = dash_on + dash_off
    acc = 0.0
    cur_dash: list[tuple[float, float]] = []

    def flush() -> None:
        if len(cur_dash) >= 2:
            draw.line(cur_dash, fill=color, width=width, joint="curve")
        cur_dash.clear()

    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        seg_len = math.hypot(x1 - x0, y1 - y0)
        if seg_len <= 1e-6:
            continue
        pos = 0.0
        while pos < seg_len:
            phase = acc % period
            in_dash = phase < dash_on
            rem = (dash_on - phase) if in_dash else (period - phase)
            step = min(rem, seg_len - pos)
            t0 = pos / seg_len
            t1 = (pos + step) / seg_len
            p0 = (x0 + (x1 - x0) * t0, y0 + (y1 - y0) * t0)
            p1 = (x0 + (x1 - x0) * t1, y0 + (y1 - y0) * t1)
            if in_dash:
                if not cur_dash:
                    cur_dash.append(p0)
                cur_dash.append(p1)
                if step >= rem - 1e-6:
                    flush()
            else:
                flush()
            pos += step
            acc += step
    flush()


def render_case_images(
    scene: Scene,
    depth_canvases: dict[int, Image.Image],
    crop_box: tuple[int, int, int, int],
    candidate_data: dict,
    cleaned_runs: list[dict],
    gt: dict,
    case_dir: Path,
) -> None:
    """Render clean, occlude (3/6/9px), ghost (3/6/9px), stroke (3/6/9px), and gt_overlay."""
    w, h = scene.width, scene.height
    ordered_depths = sorted(depth_canvases.keys(), reverse=True)
    max_depth = ordered_depths[0]
    min_depth = ordered_depths[-1]

    # 1. Clean composite
    clean_full = Image.new("RGBA", (w, h), (0, 0, 0, 255))
    for d in ordered_depths:
        clean_full.alpha_composite(depth_canvases[d])
    clean_crop = clean_full.crop(crop_box).convert("RGB")
    clean_crop.save(case_dir / "clean.png")

    raw_points = flatten_candidate_points(candidate_data["candidate"])
    xy_points = [(p.x, p.y) for p in raw_points]

    # Bucket consecutive point pairs by floor(mid_z) for exact 2.5D depth interleaving.
    # Bucket k is drawn AFTER depth k+1 and BEFORE depth k.
    # Bucket 0 is in front of depth 1 (frontmost).
    buckets: dict[int, list[list[tuple[float, float]]]] = {}
    for left, right in zip(raw_points, raw_points[1:]):
        mid_z = 0.5 * (left.slot_depth + right.slot_depth)
        bucket = max(0, min(max_depth, int(math.floor(mid_z))))
        bucket_runs = buckets.setdefault(bucket, [])
        if bucket_runs and bucket_runs[-1][-1] == (left.x, left.y):
            bucket_runs[-1].append((right.x, right.y))
        else:
            bucket_runs.append([(left.x, left.y), (right.x, right.y)])

    for lw in WIDTHS:
        # 2. Stroke (no occlusion)
        stroke_img = clean_full.copy()
        draw_solid_polyline(stroke_img, xy_points, (*STROKE_RGB, 255), lw)
        stroke_img.crop(crop_box).convert("RGB").save(case_dir / f"stroke_{lw}px.png")

        # 3. Occlude (true 2.5D occlusion) + track visible stroke alpha for ghost
        occ_img = Image.new("RGBA", (w, h), (0, 0, 0, 255))
        # Also track which stroke pixels remain visible after foreground layers occlude them
        vis_mask = Image.new("L", (w, h), 0)
        for d in range(max_depth, min_depth - 1, -1):
            if d in depth_canvases:
                layer_img = depth_canvases[d]
                occ_img.alpha_composite(layer_img)
                # Foreground opaque pixels erase previously drawn deeper stroke pixels from vis_mask
                layer_alpha = np.array(layer_img.getchannel("A"))
                vm_arr = np.array(vis_mask)
                vm_arr[layer_alpha >= ALPHA] = 0
                vis_mask = Image.fromarray(vm_arr, mode="L")
            bucket_idx = d - 1
            if bucket_idx in buckets:
                stroke_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                for poly in buckets[bucket_idx]:
                    draw_solid_polyline(stroke_layer, poly, (*STROKE_RGB, 255), lw)
                occ_img.alpha_composite(stroke_layer)
                sa = np.array(stroke_layer.getchannel("A"))
                vm_arr = np.array(vis_mask)
                vm_arr[sa > 0] = 255
                vis_mask = Image.fromarray(vm_arr, mode="L")

        occ_crop = occ_img.crop(crop_box).convert("RGB")
        occ_crop.save(case_dir / f"occlude_{lw}px.png")

        # 4. Ghost (occlude + semi-transparent dashed line strictly where occluded)
        dashed_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw_dashed_polyline(dashed_layer, xy_points, (*STROKE_RGB, GHOST_ALPHA), lw)
        # Mask out visible stroke pixels so solid visible line stays crisp and only occluded parts are dashed
        da = np.array(dashed_layer)
        vm_arr = np.array(vis_mask)
        da[vm_arr > 0, 3] = 0
        ghost_img = occ_img.copy()
        ghost_img.alpha_composite(Image.fromarray(da, mode="RGBA"))
        ghost_img.crop(crop_box).convert("RGB").save(case_dir / f"ghost_{lw}px.png")

    # 5. Ground-truth visual overlay (for web viewer only, never sent to VLM)
    overlay = clean_full.copy()
    for run in cleaned_runs:
        pts = [(p[0], p[1]) for p in run["points"]]
        if len(pts) < 2:
            continue
        if run["object_name"] is None:
            draw_solid_polyline(overlay, pts, (226, 232, 240, 210), 4)
        elif run["relation"] == "in_front_of":
            draw_solid_polyline(overlay, pts, (34, 197, 94, 255), 6)
        else:
            draw_dashed_polyline(overlay, pts, (244, 63, 94, 255), 6, dash_on=12.0, dash_off=6.0)

    draw = ImageDraw.Draw(overlay, "RGBA")
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc", 22)
    except OSError:
        font = ImageFont.load_default()
    for item in gt["ordered_interactions"]:
        mx, my = item["_meta"]["mid_xy"]
        badge_r = 16
        fill = (22, 163, 74, 240) if item["relation"] == "in_front_of" else (225, 29, 72, 240)
        draw.ellipse((mx - badge_r, my - badge_r, mx + badge_r, my + badge_r), fill=fill, outline=(255, 255, 255, 255), width=2)
        label = str(item["step"])
        bbox = draw.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text((mx - tw / 2, my - th / 2 - 2), label, fill=(255, 255, 255, 255), font=font)

    overlay.crop(crop_box).convert("RGB").save(case_dir / "gt_overlay.png")


def stroke_fingerprint(stroke: list[list[float]]) -> str:
    if not stroke:
        return "empty"
    p0 = stroke[0]
    pm = stroke[len(stroke) // 2]
    p1 = stroke[-1]
    return f"{len(stroke)}:{p0[0]:.1f},{p0[1]:.1f}|{pm[0]:.1f},{pm[1]:.1f}|{p1[0]:.1f},{p1[1]:.1f}"


def main() -> None:
    files = sorted(INPUT_DIR.glob("*.json"), key=natural_sort_key)
    if not files:
        raise SystemExit(f"No JSON files found in {INPUT_DIR}")

    cases_root = OUTPUT_ROOT / "cases"
    cases_root.mkdir(parents=True, exist_ok=True)

    base_scene = load_scene("living_room", SCENES_ROOT)
    scene_dir = SCENES_ROOT / "living_room"
    # Cache composited RGBA canvases by depth signature so we don't recompute 12 times.
    canvas_cache: dict[tuple[tuple[str, int], ...], tuple[Scene, dict[int, Image.Image], tuple[int, int, int, int]]] = {}

    stroke_groups: dict[str, str] = {}
    manifest_cases: list[dict] = []

    for idx, path in enumerate(files, start=1):
        data = json.loads(path.read_text(encoding="utf-8"))
        depths = data.get("depths") or {}
        depth_sig = tuple(sorted((k, int(v)) for k, v in depths.items()))
        if depth_sig not in canvas_cache:
            scene = apply_depths(base_scene, depths)
            canvases, crop_box = load_layer_rgba_images(scene, scene_dir)
            canvas_cache[depth_sig] = (scene, canvases, crop_box)
        scene, canvases, crop_box = canvas_cache[depth_sig]

        fp = stroke_fingerprint(data["stroke"])
        if fp not in stroke_groups:
            group_letter = chr(ord("A") + len(stroke_groups))
            stroke_groups[fp] = f"group_{group_letter}"
        group_id = stroke_groups[fp]

        case_id = f"case_{idx:02d}"
        case_dir = cases_root / case_id
        case_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, case_dir / "candidate.json")

        gt, cleaned_runs = compute_ground_truth(scene, data, crop_box)
        (case_dir / "gt.json").write_text(json.dumps(gt, ensure_ascii=False, indent=2), encoding="utf-8")

        render_case_images(scene, canvases, crop_box, data, cleaned_runs, gt, case_dir)

        seq_summary = " → ".join(
            f"{it['object_name']}({'前' if it['relation'] == 'in_front_of' else '后'})"
            for it in gt["ordered_interactions"]
        )
        manifest_cases.append(
            {
                "case_id": case_id,
                "source_file": path.name,
                "stroke_group": group_id,
                "candidate_id": data["candidate"]["id"],
                "candidate_summary": data["candidate"]["summary"],
                "traversal_direction": gt["stroke_overview"]["traversal_direction"],
                "visible_breaks_count": gt["stroke_overview"]["visible_breaks_count"],
                "difficulty_tags": gt["difficulty_tags"],
                "interaction_count": len(gt["ordered_interactions"]),
                "gt_sequence_text": seq_summary,
                "counter_intuitive_count": len(gt["spatial_depth_inference"]["counter_intuitive_occlusions"]),
            }
        )
        print(
            f"{case_id} [{group_id}] ({path.name}) | dir={gt['stroke_overview']['traversal_direction']} "
            f"| breaks={gt['stroke_overview']['visible_breaks_count']} | tags={gt['difficulty_tags']}\n"
            f"    GT: {seq_summary}"
        )

    manifest = {
        "experiment": "Pre-Stage VLM Occlusion Perception",
        "scene_id": "living_room",
        "object_inventory_shuffled": SHUFFLED_LIVING_ROOM_OBJECTS,
        "widths": list(WIDTHS),
        "stroke_groups": {
            gid: [c["case_id"] for c in manifest_cases if c["stroke_group"] == gid]
            for gid in dict.fromkeys(c["stroke_group"] for c in manifest_cases)
        },
        "cases": manifest_cases,
    }
    (OUTPUT_ROOT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nPrepared {len(manifest_cases)} cases across {len(stroke_groups)} unique strokes in {OUTPUT_ROOT}")


if __name__ == "__main__":
    main()
