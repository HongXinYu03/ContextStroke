"""Memory renders for VLM selection. Stroke width is measured on the image sent to the model."""

from __future__ import annotations

import io
import math
import threading
from collections import OrderedDict

import numpy as np
from PIL import Image, ImageDraw

from contextstroke.algorithm.graph.export import (
    MASK_BG_RGB,
    STROKE_RGB,
    _assign_mask_colors,
    _load_cjk_font,
)
from contextstroke.algorithm.resample import resample_2d
from contextstroke.algorithm.sampling import sample_point
from contextstroke.algorithm.scene.model import Layer, Scene
from contextstroke.algorithm.scene import paths as scene_paths

from . import config

MASK_COLOR_NAMES = (
    "电光蓝",
    "明黄",
    "青色",
    "翠绿",
    "亮紫",
    "琥珀橙",
    "嫩绿",
    "品红",
    "浅天蓝",
    "青绿",
    "薰衣草紫",
    "柠檬黄",
    "深靛蓝",
    "浅薄荷",
    "紫红",
    "蓝灰",
)

_CACHE: OrderedDict[tuple, dict[int, Image.Image]] = OrderedDict()
_CACHE_LOCK = threading.Lock()
_CACHE_MAX = 3


def track_signature(track: dict) -> str:
    """Match frontend/src/strokeFile.ts trackSignature."""
    parts: list[str] = []
    for segment in track.get("segments") or []:
        ids = segment.get("layer_ids") or segment.get("layerIds") or []
        depth = segment.get("slot_depth", segment.get("slotDepth"))
        depth_text = "" if depth is None else _js_number(float(depth))
        parts.append(f"{segment.get('relation', '')}|{segment.get('label', '')}|{','.join(ids)}|{depth_text}")
    return ";".join(parts)


def _js_number(value: float) -> str:
    scaled = value * 10000
    rounded = math.floor(scaled + 0.5) if scaled >= 0 else math.ceil(scaled - 0.5)
    number = rounded / 10000
    if number == int(number):
        return str(int(number))
    return f"{number:.4f}".rstrip("0")


def flatten_track_points(track: dict) -> list[tuple[float, float, float]]:
    points: list[tuple[float, float, float]] = []
    for segment in track.get("segments") or []:
        for point in segment.get("points") or []:
            item = (float(point["x"]), float(point["y"]), float(point["slot_depth"]))
            if points and abs(points[-1][0] - item[0]) < 1e-6 and abs(points[-1][1] - item[1]) < 1e-6:
                points[-1] = item
                continue
            points.append(item)
    return points


def canonicalize_order(
    points: list[tuple[float, float, float]],
) -> tuple[list[tuple[float, float, float]], str]:
    """Same traversal rule as experiments/pre_stage_a/prepare_cases.py."""
    if len(points) < 2:
        return list(points), "left_to_right"
    first, last = points[0], points[-1]
    dx = last[0] - first[0]
    dy = last[1] - first[1]
    if abs(dy) > 2.0 * abs(dx):
        if first[1] <= last[1]:
            return list(points), "top_to_bottom"
        return list(reversed(points)), "top_to_bottom"
    if first[0] <= last[0]:
        return list(points), "left_to_right"
    return list(reversed(points)), "left_to_right"


def occlusion_runs(scene: Scene, track: dict) -> tuple[str, list[dict]]:
    """Canonical 1px runs. Subject runs carry the front/behind relation of this track."""
    raw = flatten_track_points(track)
    ordered, direction = canonicalize_order(raw)
    dense = _dense_samples(ordered)
    runs: list[dict] = []
    for x, y, z in dense:
        sample = sample_point(scene, x, y)
        if not sample.hits:
            key = ("__bg__", "bg")
            name = None
            relation = "bg"
        else:
            top = sample.hits[0]
            relation = "behind" if top.depth < z else "in_front_of"
            key = (top.id, relation)
            name = top.name
        if runs and runs[-1]["key"] == key:
            runs[-1]["points"].append((x, y, z))
        else:
            runs.append({"key": key, "name": name, "relation": relation, "points": [(x, y, z)]})

    cleaned: list[dict] = []
    for run in runs:
        length = _arc_len(run["points"])
        if run["name"] is None and length < 2.0 and cleaned:
            continue
        if run["name"] is not None and len(run["points"]) < 2 and length < 1.2:
            continue
        if cleaned and cleaned[-1]["key"] == run["key"]:
            cleaned[-1]["points"].extend(run["points"])
        else:
            cleaned.append(run)
    return direction, cleaned


def segment_records(runs: list[dict]) -> list[dict]:
    records: list[dict] = []
    step = 0
    for run in runs:
        if run["name"] is None:
            continue
        step += 1
        records.append(
            {
                "step": step,
                "object_name": run["name"],
                "relation": run["relation"],
                "arc_px": round(_arc_len(run["points"]), 1),
            }
        )
    return records


def segment_text(records: list[dict]) -> str:
    lines = []
    for item in records:
        side = "前方" if item["relation"] == "in_front_of" else "后方"
        lines.append(f"{item['step']}. {item['object_name']}，{side}，{item['arc_px']}px")
    return "\n".join(lines)


def compute_occlusion_summary(scene: Scene, track: dict) -> dict:
    """Pixel occlusion sequence. Direction is canonical, not necessarily draw order."""
    direction, cleaned = occlusion_runs(scene, track)
    interactions = [
        {
            "object_name": item["object_name"],
            "relation": item["relation"],
            "arc_px": item["arc_px"],
        }
        for item in segment_records(cleaned)
    ]
    text = " → ".join(
        f"{item['object_name']}({'前' if item['relation'] == 'in_front_of' else '后'})" for item in interactions
    )
    return {
        "direction": direction,
        "text": text,
        "ordered_interactions": interactions,
        "visible_breaks_count": _visible_breaks(interactions),
    }


def render_segment_annotation(scene: Scene, track: dict, *, max_side: int) -> tuple[Image.Image, list[dict], str]:
    """Green solid = in front, red dashed = behind, gray = background. Badge numbers match the text."""
    _direction, cleaned = occlusion_runs(scene, track)
    records = segment_records(cleaned)
    box = crop_box(scene)
    scale, width, height = fit_scale(box, max_side, max_side)
    canvases = depth_canvases(scene, "orig")
    resized = _resized_depths(canvases, box, (width, height), "orig") if canvases else {}
    image = _composite(resized, (width, height), "orig") if resized else Image.new("RGBA", (width, height), (0, 0, 0, 255))
    width_px = config.stroke_px()
    badge_r = max(10, int(round(min(width, height) * 0.018)))
    font = _load_cjk_font(max(12, badge_r))
    draw = ImageDraw.Draw(image)
    step = 0
    for run in cleaned:
        mapped = [((point[0] - box[0]) * scale, (point[1] - box[1]) * scale) for point in run["points"]]
        if run["name"] is None:
            _draw_polyline(image, mapped, (226, 232, 240), max(3, width_px - 2))
            continue
        step += 1
        if run["relation"] == "in_front_of":
            _draw_polyline(image, mapped, (34, 197, 94), width_px)
            badge = (22, 163, 74, 240)
        else:
            _draw_dashed(image, mapped, (244, 63, 94), width_px)
            badge = (225, 29, 72, 240)
        mid = mapped[len(mapped) // 2]
        _draw_badge(draw, mid, str(step), badge_r, badge, font)
    return image.convert("RGB"), records, segment_text(records)


def _visible_breaks(interactions: list[dict]) -> int:
    breaks = 0
    previous_visible = None
    for item in interactions:
        visible = item["relation"] == "in_front_of"
        if previous_visible is True and not visible:
            breaks += 1
        previous_visible = visible
    return breaks


def _dense_samples(points: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    if not points:
        return []
    dense: list[tuple[float, float, float]] = []
    for left, right in zip(points, points[1:]):
        dist = math.hypot(right[0] - left[0], right[1] - left[1])
        steps = max(1, int(math.ceil(dist)))
        for step in range(steps):
            t = step / steps
            dense.append(
                (
                    left[0] + (right[0] - left[0]) * t,
                    left[1] + (right[1] - left[1]) * t,
                    left[2] + (right[2] - left[2]) * t,
                )
            )
    dense.append(points[-1])
    return dense


def _arc_len(points: list[tuple[float, float, float]]) -> float:
    if len(points) < 2:
        return 0.0
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:]))


def crop_box(scene: Scene) -> tuple[int, int, int, int]:
    background = next((layer for layer in scene.layers if layer.background), None)
    if background is None or background.mask.size == 0:
        return (0, 0, max(1, scene.width), max(1, scene.height))
    scale = background.scale if background.scale > 1e-9 else 1.0
    x0 = max(0, int(round(background.x)))
    y0 = max(0, int(round(background.y)))
    x1 = min(scene.width, int(round(background.x + background.mask.shape[1] * scale)))
    y1 = min(scene.height, int(round(background.y + background.mask.shape[0] * scale)))
    if x1 <= x0 or y1 <= y0:
        return (0, 0, max(1, scene.width), max(1, scene.height))
    return (x0, y0, x1, y1)


def depth_canvases(scene: Scene, style: str) -> dict[int, Image.Image]:
    key = _cache_key(scene, style)
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached is not None:
            _CACHE.move_to_end(key)
            return cached
    built = _build_depth_canvases(scene, style)
    with _CACHE_LOCK:
        _CACHE[key] = built
        _CACHE.move_to_end(key)
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
    return built


def _cache_key(scene: Scene, style: str) -> tuple:
    layers = tuple(
        (
            layer.id,
            layer.depth,
            layer.x,
            layer.y,
            round(layer.scale, 4),
            layer.background,
            layer.file,
        )
        for layer in scene.layers
    )
    return (scene.id, scene.width, scene.height, style, layers)


def _build_depth_canvases(scene: Scene, style: str) -> dict[int, Image.Image]:
    grouped: dict[int, list[Layer]] = {}
    for layer in scene.layers:
        grouped.setdefault(layer.depth, []).append(layer)
    scene_dir = scene_paths.scenes_root() / scene.id
    mask_colors = _assign_mask_colors(scene)
    canvases: dict[int, Image.Image] = {}
    for depth, group in grouped.items():
        canvas = Image.new("RGBA", (max(1, scene.width), max(1, scene.height)), (0, 0, 0, 0))
        for layer in group:
            rgba = _layer_rgba(layer, scene_dir, style, mask_colors)
            if rgba is not None:
                canvas.alpha_composite(rgba, (int(round(layer.x)), int(round(layer.y))))
        canvases[depth] = canvas
    return canvases


def _layer_rgba(
    layer: Layer,
    scene_dir,
    style: str,
    mask_colors: dict[str, tuple[int, int, int]],
) -> Image.Image | None:
    scale = layer.scale if layer.scale > 1e-9 else 1.0
    if style == "orig":
        path = scene_dir / layer.file
        if path.is_file():
            with Image.open(path) as opened:
                rgba = opened.convert("RGBA")
            tw = max(1, int(round(rgba.width * scale)))
            th = max(1, int(round(rgba.height * scale)))
            if (tw, th) != rgba.size:
                rgba = rgba.resize((tw, th), Image.Resampling.LANCZOS)
            return rgba
    if layer.mask.size == 0:
        return None
    height, width = layer.mask.shape
    tw = max(1, int(round(width * scale)))
    th = max(1, int(round(height * scale)))
    if layer.background:
        rgb = MASK_BG_RGB if style == "mask" else (20, 20, 20)
        return Image.new("RGBA", (tw, th), (*rgb, 255))
    rgb = mask_colors.get(layer.id, (148, 163, 184)) if style == "mask" else (110, 118, 132)
    array = np.zeros((height, width, 4), dtype=np.uint8)
    opaque = layer.mask >= 128
    array[opaque, 0] = rgb[0]
    array[opaque, 1] = rgb[1]
    array[opaque, 2] = rgb[2]
    array[opaque, 3] = 255
    image = Image.fromarray(array, mode="RGBA")
    if (tw, th) != (width, height):
        resample = Image.Resampling.NEAREST if style == "mask" else Image.Resampling.LANCZOS
        image = image.resize((tw, th), resample)
    return image


def fit_scale(box: tuple[int, int, int, int], max_width: int, max_height: int) -> tuple[float, int, int]:
    crop_w = max(1, box[2] - box[0])
    crop_h = max(1, box[3] - box[1])
    scale = min(max_width / crop_w, max_height / crop_h, 1.0)
    return scale, max(1, int(round(crop_w * scale))), max(1, int(round(crop_h * scale)))


def _resized_depths(
    canvases: dict[int, Image.Image],
    box: tuple[int, int, int, int],
    size: tuple[int, int],
    style: str,
) -> dict[int, Image.Image]:
    resample = Image.Resampling.NEAREST if style == "mask" else Image.Resampling.LANCZOS
    resized: dict[int, Image.Image] = {}
    for depth, canvas in canvases.items():
        cropped = canvas.crop(box)
        if cropped.size != size:
            cropped = cropped.resize(size, resample)
        resized[depth] = cropped
    return resized


def _map_points(
    points: list[tuple[float, float]],
    box: tuple[int, int, int, int],
    scale: float,
) -> list[tuple[float, float]]:
    return [((x - box[0]) * scale, (y - box[1]) * scale) for x, y in points]


def _draw_dashed(
    canvas: Image.Image,
    points: list[tuple[float, float]],
    rgb: tuple[int, int, int],
    width: int,
    dash_on: float = 12.0,
    dash_off: float = 6.0,
) -> None:
    if len(points) < 2:
        return
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    period = dash_on + dash_off
    traveled = 0.0
    current: list[tuple[float, float]] = []

    def flush() -> None:
        if len(current) >= 2:
            draw.line(current, fill=(*rgb, 255), width=width, joint="curve")
        current.clear()

    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        length = math.hypot(x1 - x0, y1 - y0)
        if length <= 1e-6:
            continue
        pos = 0.0
        while pos < length:
            phase = traveled % period
            drawing = phase < dash_on
            remain = (dash_on - phase) if drawing else (period - phase)
            step = min(remain, length - pos)
            t0 = pos / length
            t1 = (pos + step) / length
            start = (x0 + (x1 - x0) * t0, y0 + (y1 - y0) * t0)
            end = (x0 + (x1 - x0) * t1, y0 + (y1 - y0) * t1)
            if drawing:
                if not current:
                    current.append(start)
                current.append(end)
                if step >= remain - 1e-6:
                    flush()
            else:
                flush()
            pos += step
            traveled += step
    flush()
    canvas.alpha_composite(layer)


def _draw_badge(
    draw: ImageDraw.ImageDraw,
    center: tuple[float, float],
    label: str,
    radius: int,
    fill: tuple[int, int, int, int],
    font: ImageFont.ImageFont,
) -> None:
    x, y = center
    draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=fill, outline=(255, 255, 255, 255), width=2)
    bbox = draw.textbbox((0, 0), label, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text((x - tw / 2 - bbox[0], y - th / 2 - bbox[1] - 1), label, fill=(255, 255, 255, 255), font=font)


def _draw_polyline(canvas: Image.Image, points: list[tuple[float, float]], rgb: tuple[int, int, int], width: int) -> None:
    if len(points) < 2:
        return
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    draw.line(points, fill=(*rgb, 255), width=width, joint="curve")
    radius = width / 2.0
    for x, y in (points[0], points[-1]):
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=(*rgb, 255))
    canvas.alpha_composite(layer)


def _composite(
    depths: dict[int, Image.Image],
    size: tuple[int, int],
    style: str,
) -> Image.Image:
    background = (*MASK_BG_RGB, 255) if style == "mask" else (0, 0, 0, 255)
    image = Image.new("RGBA", size, background)
    for depth in sorted(depths, reverse=True):
        image.alpha_composite(depths[depth])
    return image


def _stroke_buckets(
    track: dict,
    box: tuple[int, int, int, int],
    scale: float,
    max_depth: int,
) -> dict[int, list[list[tuple[float, float]]]]:
    raw = flatten_track_points(track)
    buckets: dict[int, list[list[tuple[float, float]]]] = {}
    for left, right in zip(raw, raw[1:]):
        mid_z = 0.5 * (left[2] + right[2])
        bucket = max(0, min(max_depth, int(math.floor(mid_z))))
        mapped_left = ((left[0] - box[0]) * scale, (left[1] - box[1]) * scale)
        mapped_right = ((right[0] - box[0]) * scale, (right[1] - box[1]) * scale)
        runs = buckets.setdefault(bucket, [])
        if runs and runs[-1][-1] == mapped_left:
            runs[-1].append(mapped_right)
        else:
            runs.append([mapped_left, mapped_right])
    return buckets


def render_candidate(
    scene: Scene,
    track: dict,
    *,
    style: str,
    max_width: int,
    max_height: int,
) -> Image.Image:
    canvases = depth_canvases(scene, style)
    if not canvases:
        return Image.new("RGB", (max(1, max_width), max(1, max_height)), (0, 0, 0))
    box = crop_box(scene)
    scale, width, height = fit_scale(box, max_width, max_height)
    resized = _resized_depths(canvases, box, (width, height), style)
    max_depth = max(resized)
    min_depth = min(resized)
    background = (*MASK_BG_RGB, 255) if style == "mask" else (0, 0, 0, 255)
    image = Image.new("RGBA", (width, height), background)
    buckets = _stroke_buckets(track, box, scale, max_depth)
    for depth in range(max_depth, min_depth - 1, -1):
        plate = resized.get(depth)
        if plate is not None:
            image.alpha_composite(plate)
        for poly in buckets.get(depth - 1, []):
            _draw_polyline(image, poly, STROKE_RGB, config.stroke_px())
    return image.convert("RGB")


def render_reference(
    scene: Scene,
    stroke: list[list[float]] | list[tuple[float, float]],
    *,
    max_side: int,
    order: bool = False,
) -> Image.Image:
    canvases = depth_canvases(scene, "orig")
    box = crop_box(scene)
    scale, width, height = fit_scale(box, max_side, max_side)
    resized = _resized_depths(canvases, box, (width, height), "orig") if canvases else {}
    image = _composite(resized, (width, height), "orig") if resized else Image.new("RGBA", (width, height), (0, 0, 0, 255))
    resampled = resample_2d(stroke, spacing=2.0, maximum=4000) or [(float(p[0]), float(p[1])) for p in stroke]
    mapped = _map_points(resampled, box, scale)
    if order:
        _draw_order(image, mapped, config.stroke_px())
    else:
        _draw_polyline(image, mapped, STROKE_RGB, config.stroke_px())
    return image.convert("RGB")


def order_rgb(t: float) -> tuple[int, int, int]:
    """sRGB of the same hue ramp as frontend/src/strokeOrder.ts (blue at the start, red at the end)."""
    hue = (220.0 / 360.0) * (1.0 - min(1.0, max(0.0, t)))
    lightness = 0.5
    saturation = 1.0
    q = lightness * (1.0 + saturation)
    p = 2.0 * lightness - q

    def channel(offset: float) -> int:
        value = hue + offset
        if value < 0:
            value += 1
        if value > 1:
            value -= 1
        if value < 1 / 6:
            rgb = p + (q - p) * 6 * value
        elif value < 0.5:
            rgb = q
        elif value < 2 / 3:
            rgb = p + (q - p) * (2 / 3 - value) * 6
        else:
            rgb = p
        return int(round(min(1.0, max(0.0, rgb)) * 255))

    return channel(1 / 3), channel(0), channel(-1 / 3)


def _draw_order(canvas: Image.Image, points: list[tuple[float, float]], width: int) -> None:
    if len(points) < 2:
        return
    lengths = [0.0]
    for left, right in zip(points, points[1:]):
        lengths.append(lengths[-1] + math.hypot(right[0] - left[0], right[1] - left[1]))
    total = lengths[-1] or 1.0
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    radius = width / 2.0
    for index, (left, right) in enumerate(zip(points, points[1:])):
        t = ((lengths[index] + lengths[index + 1]) * 0.5) / total
        color = (*order_rgb(t), 255)
        draw.line([left, right], fill=color, width=width)
    start = (*order_rgb(0.0), 255)
    end = (*order_rgb(1.0), 255)
    x0, y0 = points[0]
    x1, y1 = points[-1]
    draw.ellipse((x0 - radius, y0 - radius, x0 + radius, y0 + radius), fill=start)
    draw.ellipse((x1 - radius, y1 - radius, x1 + radius, y1 + radius), fill=end)
    canvas.alpha_composite(layer)


def build_contact_sheets(cells: list[tuple[str, Image.Image]]) -> list[Image.Image]:
    if not cells:
        return []
    cols, rows = 3, 2
    per_page = cols * rows
    pad = 12
    cell_w = max(image.width for _label, image in cells)
    cell_h = max(image.height for _label, image in cells)
    font = _load_cjk_font(max(22, int(round(min(cell_w, cell_h) * 0.07))))
    sheets: list[Image.Image] = []
    for start in range(0, len(cells), per_page):
        page = cells[start : start + per_page]
        page_rows = max(1, math.ceil(len(page) / cols))
        sheet_w = cols * cell_w + (cols + 1) * pad
        sheet_h = page_rows * cell_h + (page_rows + 1) * pad
        sheet = Image.new("RGB", (sheet_w, sheet_h), (18, 20, 26))
        draw = ImageDraw.Draw(sheet)
        for index, (label, image) in enumerate(page):
            row, col = divmod(index, cols)
            x0 = pad + col * (cell_w + pad)
            y0 = pad + row * (cell_h + pad)
            plate = Image.new("RGB", (cell_w, cell_h), (18, 20, 26))
            plate.paste(image, ((cell_w - image.width) // 2, (cell_h - image.height) // 2))
            sheet.paste(plate, (x0, y0))
            bbox = draw.textbbox((0, 0), label, font=font)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            bx0, by0 = x0 + 10, y0 + 10
            draw.rounded_rectangle(
                (bx0, by0, bx0 + tw + 24, by0 + th + 16),
                radius=8,
                fill=(20, 20, 24),
                outline=(240, 162, 2),
                width=3,
            )
            draw.text((bx0 + 12 - bbox[0], by0 + 6 - bbox[1]), label, fill=(255, 220, 90), font=font)
        sheets.append(sheet)
    return sheets


def png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def color_legend(scene: Scene, rng) -> str:
    colors = _assign_mask_colors(scene)
    subjects = [layer for layer in scene.layers if not layer.background]
    ranked_ids = sorted(layer.id for layer in subjects)
    rows = []
    for layer in subjects:
        rgb = colors.get(layer.id, (148, 163, 184))
        index = ranked_ids.index(layer.id)
        name = MASK_COLOR_NAMES[index] if index < len(MASK_COLOR_NAMES) else f"扩展色{index - len(MASK_COLOR_NAMES) + 1}"
        rows.append((name, f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}", layer.name))
    rng.shuffle(rows)
    lines = [f"- {name} {hex_color}：{object_name}" for name, hex_color, object_name in rows]
    return "【前景物体纯色色卡（随机顺序，不代表深度）】\n" + "\n".join(lines)
