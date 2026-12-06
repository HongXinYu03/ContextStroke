"""Export VLM-ready scene graph representations (2D matrix, triplets, overlay PNG).

All exports aggregate multi-instance layers by ``layer.id`` so object names match
layer names, color legends, and candidate occlusion sequences 1-to-1.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ..resample import resample_2d
from ..sampling import ALPHA, sample_point
from ..scene.model import Layer, Scene
from ..scene.paths import scenes_root
from .build import build_scene_graph, reference_frame
from .types import SceneGraph

ExportFormat = Literal["matrix", "triplets", "overlay"]
ExportScope = Literal["global", "local"]
OverlayBaseStyle = Literal["orig", "mask"]

ORIG_BG_RGB = (20, 20, 20)
MASK_BG_RGB = (28, 32, 41)  # #1c2029, synced with frontend/src/maskPalette.ts
STROKE_RGB = (255, 38, 38)  # #ff2626, 6px bright red stroke

# Keep in exact sync with frontend/src/maskPalette.ts
_MASK_PALETTE_HEX: tuple[str, ...] = (
    "#2563eb",
    "#facc15",
    "#06b6d4",
    "#22c55e",
    "#a855f7",
    "#f59e0b",
    "#a3e635",
    "#ec4899",
    "#38bdf8",
    "#14b8a6",
    "#c4b5fd",
    "#fde047",
    "#4f46e5",
    "#86efac",
    "#d946ef",
    "#94a3b8",
)
_GOLDEN_ANGLE = 137.508


@dataclass(frozen=True)
class LayerNodeSummary:
    layer_id: str
    name: str
    depth: int
    center_norm: tuple[float, float]
    bbox_norm: tuple[float, float, float, float]


@dataclass(frozen=True)
class LayerPairRelation:
    row_id: str
    col_id: str
    row_name: str
    col_name: str
    code: str  # "F*", "F", "B*", "B", "=*", "=", "-"
    occluded: bool
    coplanar_overlap: bool
    overlap_ratio: float
    depth_delta: int  # col.depth - row.depth (>0 means row is in front of col)


def _hex_to_rgb(hex_str: str) -> tuple[int, int, int]:
    h = hex_str.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _fallback_mask_rgb(index: int) -> tuple[int, int, int]:
    hue = 35.0 + ((index * _GOLDEN_ANGLE) % 295.0)
    sat = 0.78
    light = 0.58 if index % 2 == 0 else 0.70
    chroma = (1.0 - abs(2.0 * light - 1.0)) * sat
    x = chroma * (1.0 - abs(((hue / 60.0) % 2.0) - 1.0))
    m = light - chroma / 2.0
    if hue < 60:
        r, g, b = chroma, x, 0.0
    elif hue < 120:
        r, g, b = x, chroma, 0.0
    elif hue < 180:
        r, g, b = 0.0, chroma, x
    elif hue < 240:
        r, g, b = 0.0, x, chroma
    elif hue < 300:
        r, g, b = x, 0.0, chroma
    else:
        r, g, b = chroma, 0.0, x
    return (
        int(round((r + m) * 255)),
        int(round((g + m) * 255)),
        int(round((b + m) * 255)),
    )


def _assign_mask_colors(scene: Scene) -> dict[str, tuple[int, int, int]]:
    subject_ids = sorted(layer.id for layer in scene.layers if not layer.background)
    out: dict[str, tuple[int, int, int]] = {}
    for idx, lid in enumerate(subject_ids):
        if idx < len(_MASK_PALETTE_HEX):
            out[lid] = _hex_to_rgb(_MASK_PALETTE_HEX[idx])
        else:
            out[lid] = _fallback_mask_rgb(idx)
    return out


def _load_cjk_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    )
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def aggregate_layer_relations(
    scene: Scene,
    graph: SceneGraph | None = None,
) -> tuple[dict[str, LayerNodeSummary], dict[tuple[str, str], LayerPairRelation], dict]:
    """Merge multi-instance scene graph nodes by non-background ``layer.id``."""
    g = graph if graph is not None else build_scene_graph(scene)
    frame = g.frame
    fx = float(frame["x"])
    fy = float(frame["y"])
    fw = max(float(frame["width"]), 1e-9)
    fh = max(float(frame["height"]), 1e-9)

    grouped_nodes: dict[str, list] = {}
    for node in g.nodes:
        grouped_nodes.setdefault(node.layer_id, []).append(node)

    summaries: dict[str, LayerNodeSummary] = {}
    for layer in scene.layers:
        if layer.background:
            continue
        nodes = grouped_nodes.get(layer.id)
        if nodes:
            total_area = sum(max(n.area_px, 1.0) for n in nodes)
            cx = sum(n.center[0] * max(n.area_px, 1.0) for n in nodes) / total_area
            cy = sum(n.center[1] * max(n.area_px, 1.0) for n in nodes) / total_area
            x0 = min(n.bbox[0] for n in nodes)
            y0 = min(n.bbox[1] for n in nodes)
            x1 = max(n.bbox[2] for n in nodes)
            y1 = max(n.bbox[3] for n in nodes)
            summaries[layer.id] = LayerNodeSummary(
                layer_id=layer.id,
                name=layer.name,
                depth=layer.depth,
                center_norm=(round(cx, 6), round(cy, 6)),
                bbox_norm=(round(x0, 6), round(y0, 6), round(x1, 6), round(y1, 6)),
            )
        elif layer.mask.size and np.any(layer.mask >= ALPHA):
            ys, xs = np.nonzero(layer.mask >= ALPHA)
            scale = layer.scale if layer.scale > 1e-9 else 1.0
            bx0 = layer.x + float(xs.min()) * scale
            by0 = layer.y + float(ys.min()) * scale
            bx1 = layer.x + float(xs.max() + 1) * scale
            by1 = layer.y + float(ys.max() + 1) * scale
            summaries[layer.id] = LayerNodeSummary(
                layer_id=layer.id,
                name=layer.name,
                depth=layer.depth,
                center_norm=(
                    round(((bx0 + bx1) * 0.5 - fx) / fw, 6),
                    round(((by0 + by1) * 0.5 - fy) / fh, 6),
                ),
                bbox_norm=(
                    round((bx0 - fx) / fw, 6),
                    round((by0 - fy) / fh, 6),
                    round((bx1 - fx) / fw, 6),
                    round((by1 - fy) / fh, 6),
                ),
            )

    node_by_id = {n.id: n for n in g.nodes}
    pair_overlap: dict[frozenset[str], tuple[bool, bool, float]] = {}
    for edge in g.edges:
        nu = node_by_id.get(edge.u)
        nv = node_by_id.get(edge.v)
        if nu is None or nv is None or nu.layer_id == nv.layer_id:
            continue
        key = frozenset((nu.layer_id, nv.layer_id))
        prev = pair_overlap.get(key)
        occ = edge.occlusion.occluded or (prev[0] if prev else False)
        cop = edge.occlusion.coplanar_overlap or (prev[1] if prev else False)
        ratio = max(edge.occlusion.overlap_ratio, prev[2] if prev else 0.0)
        pair_overlap[key] = (occ, cop, ratio)

    relations: dict[tuple[str, str], LayerPairRelation] = {}
    layer_ids = list(summaries.keys())
    for a in layer_ids:
        sa = summaries[a]
        for b in layer_ids:
            sb = summaries[b]
            if a == b:
                relations[(a, b)] = LayerPairRelation(
                    row_id=a,
                    col_id=b,
                    row_name=sa.name,
                    col_name=sb.name,
                    code="-",
                    occluded=False,
                    coplanar_overlap=False,
                    overlap_ratio=0.0,
                    depth_delta=0,
                )
                continue

            delta = sb.depth - sa.depth  # >0 => row A is nearer/in front of col B
            occ, cop, ratio = pair_overlap.get(frozenset((a, b)), (False, False, 0.0))
            has_overlap = occ or cop
            if delta > 0:
                code = "F*" if has_overlap else "F"
            elif delta < 0:
                code = "B*" if has_overlap else "B"
            else:
                code = "=*" if has_overlap else "="

            relations[(a, b)] = LayerPairRelation(
                row_id=a,
                col_id=b,
                row_name=sa.name,
                col_name=sb.name,
                code=code,
                occluded=occ,
                coplanar_overlap=cop,
                overlap_ratio=round(ratio, 4),
                depth_delta=delta,
            )

    return summaries, relations, frame


def _stroke_hit_layer_ids(
    scene: Scene,
    stroke: list[list[float]] | list[tuple[float, float]] | None,
) -> set[str]:
    if not stroke or len(stroke) < 2:
        return set()
    pts = resample_2d(stroke, spacing=1.0, maximum=2500)
    if not pts:
        return set()
    hit_ids: set[str] = set()
    for x, y in pts:
        sample = sample_point(scene, x, y)
        for h in sample.hits:
            hit_ids.add(h.id)
    return hit_ids


def select_export_layers(
    scene: Scene,
    summaries: dict[str, LayerNodeSummary],
    relations: dict[tuple[str, str], LayerPairRelation],
    *,
    scope: ExportScope = "global",
    stroke: list[list[float]] | list[tuple[float, float]] | None = None,
    layer_ids: list[str] | None = None,
) -> tuple[list[str], set[str], ExportScope]:
    """Select target layer IDs (sorted deterministically by layer_id) and direct hit set."""
    valid_ids = set(summaries.keys())
    hit_ids: set[str] = set()
    if layer_ids:
        hit_ids.update(lid for lid in layer_ids if lid in valid_ids)
    if stroke:
        hit_ids.update(lid for lid in _stroke_hit_layer_ids(scene, stroke) if lid in valid_ids)

    if scope == "local" and hit_ids:
        selected = set(hit_ids)
        for hid in hit_ids:
            for other in valid_ids:
                if other in selected:
                    continue
                rel = relations.get((hid, other))
                if rel and (rel.occluded or rel.coplanar_overlap):
                    selected.add(other)
        return sorted(selected), hit_ids, "local"

    return sorted(valid_ids), hit_ids, "global"


def _display_names(
    ordered_ids: list[str],
    summaries: dict[str, LayerNodeSummary],
) -> dict[str, str]:
    """Ensure unique display names even if two distinct layers share the same name."""
    counts: dict[str, int] = {}
    for lid in ordered_ids:
        name = summaries[lid].name
        counts[name] = counts.get(name, 0) + 1
    result: dict[str, str] = {}
    for lid in ordered_ids:
        name = summaries[lid].name
        result[lid] = f"{name}({lid})" if counts[name] > 1 else name
    return result


def export_relation_matrix(
    scene: Scene,
    *,
    graph: SceneGraph | None = None,
    scope: ExportScope = "global",
    stroke: list[list[float]] | list[tuple[float, float]] | None = None,
    layer_ids: list[str] | None = None,
    include_depth_levels: bool = False,
) -> dict:
    """Export layer-merged 2D relation matrix as Markdown table + structured payload."""
    summaries, relations, _ = aggregate_layer_relations(scene, graph=graph)
    ordered_ids, hit_ids, effective_scope = select_export_layers(
        scene,
        summaries,
        relations,
        scope=scope,
        stroke=stroke,
        layer_ids=layer_ids,
    )
    disp = _display_names(ordered_ids, summaries)
    mark_hits = effective_scope == "local" and 0 < len(hit_ids) < len(ordered_ids)

    def fmt_label(lid: str) -> str:
        star = "★" if (mark_hits and lid in hit_ids) else ""
        depth_suffix = f"(d={summaries[lid].depth})" if include_depth_levels else ""
        return f"{disp[lid]}{star}{depth_suffix}"

    if not ordered_ids:
        text = "（当前场景没有可导出的前景主体图层。）"
        matrix_rows: list[dict] = []
    else:
        headers = ["行 \\ 列"] + [fmt_label(lid) for lid in ordered_ids]
        lines = [
            "| " + " | ".join(headers) + " |",
            "| " + " | ".join(["---"] * len(headers)) + " |",
        ]
        matrix_rows = []
        for a in ordered_ids:
            row_cells = [relations[(a, b)].code for b in ordered_ids]
            lines.append("| " + " | ".join([fmt_label(a)] + row_cells) + " |")
            matrix_rows.append(
                {
                    "layer_id": a,
                    "name": disp[a],
                    "depth": summaries[a].depth,
                    "is_hit": a in hit_ids,
                    "cells": row_cells,
                }
            )

        legend = (
            "符号说明（行物体相对列物体）："
            "`F*`=在前方且有像素遮挡重叠，`F`=在前方（无重叠），"
            "`B*`=在后方且被列物体遮挡，`B`=在后方（无重叠），"
            "`=*`=同深度共面重叠，`=`=同深度共面，`-`=自身。"
        )
        if mark_hits:
            legend += " 标有 `★` 的为当前笔触直接命中物体，其余为其直接重叠邻近物体。"
        if include_depth_levels:
            legend += " 括号内 `d=` 为离散深度编号（数字越小越靠前，1 最前）。"
        lines.append(legend)
        text = "\n".join(lines)

    return {
        "format": "matrix",
        "scope": effective_scope,
        "include_depth_levels": include_depth_levels,
        "layers": [
            {"id": lid, "name": disp[lid], "depth": summaries[lid].depth} for lid in ordered_ids
        ],
        "hit_layers": [disp[lid] for lid in ordered_ids if lid in hit_ids],
        "matrix": matrix_rows,
        "text": text,
    }


def export_relation_triplets(
    scene: Scene,
    *,
    graph: SceneGraph | None = None,
    scope: ExportScope = "global",
    stroke: list[list[float]] | list[tuple[float, float]] | None = None,
    layer_ids: list[str] | None = None,
    include_depth_levels: bool = False,
) -> dict:
    """Export layer-merged canonical front-to-back relation triplets."""
    summaries, relations, _ = aggregate_layer_relations(scene, graph=graph)
    ordered_ids, hit_ids, effective_scope = select_export_layers(
        scene,
        summaries,
        relations,
        scope=scope,
        stroke=stroke,
        layer_ids=layer_ids,
    )
    disp = _display_names(ordered_ids, summaries)
    mark_hits = effective_scope == "local" and 0 < len(hit_ids) < len(ordered_ids)

    def fmt_name(lid: str) -> str:
        star = "★" if (mark_hits and lid in hit_ids) else ""
        depth_suffix = f"(d={summaries[lid].depth})" if include_depth_levels else ""
        return f"{disp[lid]}{star}{depth_suffix}"

    if not ordered_ids:
        return {
            "format": "triplets",
            "scope": effective_scope,
            "include_depth_levels": include_depth_levels,
            "layers": [],
            "hit_layers": [],
            "triplets": [],
            "text": "（当前场景没有可导出的前景主体图层。）",
        }

    by_depth = sorted(ordered_ids, key=lambda lid: (summaries[lid].depth, lid))
    occ_lines: list[str] = []
    other_lines: list[str] = []
    triplets_data: list[dict] = []

    for idx, a in enumerate(by_depth):
        for b in by_depth[idx + 1 :]:
            rel = relations[(a, b)]
            na, nb = fmt_name(a), fmt_name(b)
            if rel.code == "F*":
                predicate = "在前方遮挡"
                occ_lines.append(f"- ({na}, {predicate}, {nb})")
            elif rel.code == "=*":
                predicate = "同深度共面重叠"
                occ_lines.append(f"- ({na}, {predicate}, {nb})")
            elif rel.code == "F":
                predicate = "在前方无重叠"
                other_lines.append(f"- ({na}, {predicate}, {nb})")
            else:
                predicate = "同深度共面无重叠"
                other_lines.append(f"- ({na}, {predicate}, {nb})")

            triplets_data.append(
                {
                    "subject": disp[a],
                    "predicate": predicate,
                    "object": disp[b],
                    "code": rel.code,
                    "occluded": rel.occluded,
                    "coplanar_overlap": rel.coplanar_overlap,
                    "overlap_ratio": rel.overlap_ratio,
                }
            )

    sections: list[str] = []
    if hit_ids and effective_scope == "local":
        hit_names = [disp[lid] for lid in ordered_ids if lid in hit_ids]
        sections.append(f"笔触直接涉及物体：{'、'.join(hit_names)}")
    if occ_lines:
        sections.append("【直接遮挡 / 共面重叠关系】")
        sections.extend(occ_lines)
    if other_lines:
        sections.append("【其余前后层级关系】")
        sections.extend(other_lines)
    if len(ordered_ids) == 1:
        only = ordered_ids[0]
        sections.append(f"仅单个主体：{fmt_name(only)}（无其它局部物体对比关系）")
    if include_depth_levels:
        sections.append("注：括号内 `d=` 为离散深度编号（数字越小越靠前，1 最前）。")

    return {
        "format": "triplets",
        "scope": effective_scope,
        "include_depth_levels": include_depth_levels,
        "layers": [
            {"id": lid, "name": disp[lid], "depth": summaries[lid].depth} for lid in ordered_ids
        ],
        "hit_layers": [disp[lid] for lid in ordered_ids if lid in hit_ids],
        "triplets": triplets_data,
        "text": "\n".join(sections),
    }


def _render_layer_rgba(
    layer: Layer,
    scene_dir: Path | None,
    base_style: OverlayBaseStyle,
    mask_colors: dict[str, tuple[int, int, int]],
) -> Image.Image | None:
    scale = layer.scale if layer.scale > 1e-9 else 1.0
    if base_style == "orig" and scene_dir is not None and (scene_dir / layer.file).is_file():
        with Image.open(scene_dir / layer.file) as opened:
            rgba = opened.convert("RGBA")
        tw = max(1, int(round(rgba.width * scale)))
        th = max(1, int(round(rgba.height * scale)))
        if (tw, th) != rgba.size:
            rgba = rgba.resize((tw, th), Image.Resampling.LANCZOS)
        return rgba

    if layer.mask.size == 0:
        return None

    h, w = layer.mask.shape
    tw = max(1, int(round(w * scale)))
    th = max(1, int(round(h * scale)))

    if layer.background:
        bg_rgb = MASK_BG_RGB if base_style == "mask" else ORIG_BG_RGB
        return Image.new("RGBA", (tw, th), (*bg_rgb, 255))

    rgb = mask_colors.get(layer.id, (148, 163, 184)) if base_style == "mask" else (110, 118, 132)
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    opaque = layer.mask >= ALPHA
    arr[opaque, 0] = rgb[0]
    arr[opaque, 1] = rgb[1]
    arr[opaque, 2] = rgb[2]
    arr[opaque, 3] = 255
    img = Image.fromarray(arr)
    if (tw, th) != (w, h):
        img = img.resize((tw, th), Image.Resampling.NEAREST)
    return img


def _draw_thick_polyline(
    canvas: Image.Image,
    points: list[tuple[float, float]],
    rgb: tuple[int, int, int],
    width: int = 6,
) -> None:
    if len(points) < 2:
        return
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    xy = [(float(x), float(y)) for x, y in points]
    draw.line(xy, fill=(*rgb, 255), width=width, joint="curve")
    r = width / 2.0
    for x, y in (xy[0], xy[-1]):
        draw.ellipse((x - r, y - r, x + r, y + r), fill=(*rgb, 255))
    canvas.alpha_composite(layer)


def render_graph_overlay_png(
    scene: Scene,
    *,
    graph: SceneGraph | None = None,
    scope: ExportScope = "global",
    stroke: list[list[float]] | list[tuple[float, float]] | None = None,
    layer_ids: list[str] | None = None,
    base_style: OverlayBaseStyle = "orig",
    include_depth_levels: bool = False,
    with_stroke: bool = False,
    root: Path | None = None,
) -> bytes:
    """Render scene graph node capsules and occlusion arrows onto original or solid-mask base PNG."""
    summaries, relations, _ = aggregate_layer_relations(scene, graph=graph)
    ordered_ids, hit_ids, effective_scope = select_export_layers(
        scene,
        summaries,
        relations,
        scope=scope,
        stroke=stroke,
        layer_ids=layer_ids,
    )
    disp = _display_names(ordered_ids, summaries)
    mark_hits = effective_scope == "local" and 0 < len(hit_ids) < len(ordered_ids)

    scene_dir: Path | None = None
    base_root = root if root is not None else scenes_root()
    candidate_dir = base_root / scene.id
    if candidate_dir.is_dir():
        scene_dir = candidate_dir

    bg_rgb = MASK_BG_RGB if base_style == "mask" else ORIG_BG_RGB
    mask_colors = _assign_mask_colors(scene)
    full_canvas = Image.new("RGBA", (max(1, scene.width), max(1, scene.height)), (*bg_rgb, 255))

    # Composite layers back-to-front (largest depth first).
    for layer in sorted(scene.layers, key=lambda item: (-item.depth, item.id)):
        rgba = _render_layer_rgba(layer, scene_dir, base_style, mask_colors)
        if rgba is not None:
            full_canvas.alpha_composite(rgba, (int(round(layer.x)), int(round(layer.y))))

    frame = reference_frame(scene)
    x0 = max(0, int(round(frame["x"])))
    y0 = max(0, int(round(frame["y"])))
    x1 = min(scene.width, max(x0 + 1, int(round(frame["x"] + frame["width"]))))
    y1 = min(scene.height, max(y0 + 1, int(round(frame["y"] + frame["height"]))))
    cropped = full_canvas.crop((x0, y0, x1, y1))
    w, h = cropped.size

    # Optional 6px bright red stroke underneath graph annotations
    if with_stroke and stroke and len(stroke) >= 2:
        dense = resample_2d(stroke, spacing=2.0, maximum=2500)
        pts = dense if dense else [(float(p[0]), float(p[1])) for p in stroke]
        shifted = [(px - x0, py - y0) for px, py in pts]
        stroke_width = max(4, int(round(min(w, h) * 0.0042)))
        _draw_thick_polyline(cropped, shifted, STROKE_RGB, width=stroke_width)

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font_size = max(14, int(round(min(w, h) * 0.021)))
    font = _load_cjk_font(font_size)

    def to_px(norm_pt: tuple[float, float]) -> tuple[int, int]:
        px = int(round(max(0.03, min(0.97, norm_pt[0])) * w))
        py = int(round(max(0.04, min(0.96, norm_pt[1])) * h))
        return px, py

    # 1. Draw occlusion (nearer -> deeper coral arrow) & coplanar edges
    by_depth = sorted(ordered_ids, key=lambda lid: (summaries[lid].depth, lid))
    line_w = max(2, int(round(font_size * 0.17)))
    for idx, a in enumerate(by_depth):
        for b in by_depth[idx + 1 :]:
            rel = relations[(a, b)]
            if not (rel.occluded or rel.coplanar_overlap):
                continue
            p1 = to_px(summaries[a].center_norm)
            p2 = to_px(summaries[b].center_norm)
            if rel.occluded:
                edge_color = (255, 107, 107, 235)
                draw.line([p1, p2], fill=edge_color, width=line_w)
                dx = p2[0] - p1[0]
                dy = p2[1] - p1[1]
                dist = (dx * dx + dy * dy) ** 0.5
                if dist > 8.0:
                    ux, uy = dx / dist, dy / dist
                    nx, ny = -uy, ux
                    mx = p1[0] * 0.42 + p2[0] * 0.58
                    my = p1[1] * 0.42 + p2[1] * 0.58
                    alen = max(10.0, font_size * 0.72)
                    aw = max(6.0, font_size * 0.40)
                    tip = (int(round(mx)), int(round(my)))
                    left = (int(round(mx - ux * alen + nx * aw)), int(round(my - uy * alen + ny * aw)))
                    right = (int(round(mx - ux * alen - nx * aw)), int(round(my - uy * alen - ny * aw)))
                    draw.polygon([tip, left, right], fill=edge_color)
            else:
                draw.line([p1, p2], fill=(244, 162, 97, 225), width=line_w)

    # 2. Draw node capsules
    for lid in by_depth:
        s = summaries[lid]
        cx, cy = to_px(s.center_norm)
        is_hit = lid in hit_ids
        star = "★" if (mark_hits and is_hit) else ""
        label = f"{star}{disp[lid]}"
        if include_depth_levels:
            label = f"{label} [d={s.depth}]"

        bbox = draw.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        pad_x = max(8, font_size // 2)
        pad_y = max(4, font_size // 4)
        bx0 = max(4, min(w - tw - pad_x * 2 - 4, cx - tw // 2 - pad_x))
        by0 = max(4, min(h - th - pad_y * 2 - 4, cy - th // 2 - pad_y))
        bx1 = bx0 + tw + pad_x * 2
        by1 = by0 + th + pad_y * 2

        fill_rgba = (15, 23, 42, 225) if (mark_hits and is_hit) else (20, 24, 33, 212)
        border_rgba = (56, 189, 248, 255) if (mark_hits and is_hit) else (240, 162, 2, 230)
        draw.rounded_rectangle(
            (bx0, by0, bx1, by1),
            radius=max(6, font_size // 3),
            fill=fill_rgba,
            outline=border_rgba,
            width=max(2, line_w - 1),
        )
        draw.text(
            (bx0 + pad_x - bbox[0], by0 + pad_y - bbox[1]),
            label,
            fill=(248, 250, 252, 255),
            font=font,
        )

    # 3. Compact top-left legend pill
    legend_parts = ["红箭头: 前方遮挡后方"]
    if any(relations[(a, b)].coplanar_overlap for i, a in enumerate(by_depth) for b in by_depth[i + 1 :]):
        legend_parts.append("橙线: 共面重叠")
    if mark_hits:
        legend_parts.append("★: 笔触命中")
    if include_depth_levels:
        legend_parts.append("d=深度(1最前)")
    legend_str = "  ·  ".join(legend_parts)
    lbox = draw.textbbox((0, 0), legend_str, font=font)
    ltw, lth = lbox[2] - lbox[0], lbox[3] - lbox[1]
    lx0, ly0 = 10, 10
    draw.rounded_rectangle(
        (lx0, ly0, lx0 + ltw + 20, ly0 + lth + 12),
        radius=max(6, font_size // 3),
        fill=(12, 15, 22, 210),
        outline=(71, 85, 105, 220),
        width=1,
    )
    draw.text((lx0 + 10 - lbox[0], ly0 + 6 - lbox[1]), legend_str, fill=(226, 232, 240, 255), font=font)

    merged = Image.alpha_composite(cropped, overlay).convert("RGB")
    buf = io.BytesIO()
    merged.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
