"""High-distinction solid-color mask rendering for layered 2.5D scenes.

Every foreground layer cutout PNG preserves its exact alpha mask (alpha >= ALPHA)
and is filled with a distinct, red-free solid color so bright red strokes (#ff2626)
have maximum contrast and zero texture distraction.

Keep MASK_BG_HEX and MASK_PALETTE in exact sync with frontend/src/maskPalette.ts.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from config import ensure_import_paths

ensure_import_paths()

from contextstroke.algorithm.sampling import ALPHA  # noqa: E402
from contextstroke.algorithm.scene import Layer, Scene  # noqa: E402
from prepare_cases import SHUFFLED_LIVING_ROOM_OBJECTS  # noqa: E402

MASK_BG_HEX = "#1c2029"
MASK_BG_RGB = (28, 32, 41)
STROKE_RGB = (255, 38, 38)


@dataclass(frozen=True)
class MaskSwatch:
    hex: str
    name: str
    rgb: tuple[int, int, int]


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _hsl_to_hex(h: float, s: float, l: float) -> str:
    sat = s / 100.0
    light = l / 100.0
    chroma = (1.0 - abs(2.0 * light - 1.0)) * sat
    x = chroma * (1.0 - abs(((h / 60.0) % 2.0) - 1.0))
    m = light - chroma / 2.0
    if h < 60:
        r, g, b = chroma, x, 0.0
    elif h < 120:
        r, g, b = x, chroma, 0.0
    elif h < 180:
        r, g, b = 0.0, chroma, x
    elif h < 240:
        r, g, b = 0.0, x, chroma
    elif h < 300:
        r, g, b = x, 0.0, chroma
    else:
        r, g, b = chroma, 0.0, x
    return "#{:02x}{:02x}{:02x}".format(
        int(round((r + m) * 255)),
        int(round((g + m) * 255)),
        int(round((b + m) * 255)),
    )


_RAW_PALETTE: tuple[tuple[str, str], ...] = (
    ("#2563eb", "电光蓝"),
    ("#facc15", "明黄"),
    ("#06b6d4", "青色"),
    ("#22c55e", "翠绿"),
    ("#a855f7", "亮紫"),
    ("#f59e0b", "琥珀橙"),
    ("#a3e635", "嫩绿"),
    ("#ec4899", "品红"),
    ("#38bdf8", "浅天蓝"),
    ("#14b8a6", "青绿"),
    ("#c4b5fd", "薰衣草紫"),
    ("#fde047", "柠檬黄"),
    ("#4f46e5", "深靛蓝"),
    ("#86efac", "浅薄荷"),
    ("#d946ef", "紫红"),
    ("#94a3b8", "蓝灰"),
)

MASK_PALETTE: tuple[MaskSwatch, ...] = tuple(
    MaskSwatch(hex=h, name=n, rgb=hex_to_rgb(h)) for h, n in _RAW_PALETTE
)

_GOLDEN_ANGLE = 137.508


def _fallback_swatch(index: int) -> MaskSwatch:
    raw = (index * _GOLDEN_ANGLE) % 295.0
    hue = 35.0 + raw
    light = 58.0 if index % 2 == 0 else 70.0
    h = _hsl_to_hex(hue, 78.0, light)
    return MaskSwatch(hex=h, name=f"扩展色{index - len(MASK_PALETTE) + 1}", rgb=hex_to_rgb(h))


def assign_layer_mask_colors(scene: Scene) -> dict[str, MaskSwatch]:
    """Assign deterministic, non-depth-ordered high-contrast colors by sorted layer.id."""
    subject_ids = sorted(layer.id for layer in scene.layers if not layer.background)
    mapping: dict[str, MaskSwatch] = {}
    for idx, layer_id in enumerate(subject_ids):
        mapping[layer_id] = MASK_PALETTE[idx] if idx < len(MASK_PALETTE) else _fallback_swatch(idx)
    return mapping


def colorize_layer_mask(
    rgba: Image.Image,
    rgb: tuple[int, int, int],
    alpha_threshold: int = ALPHA,
) -> Image.Image:
    """Replace opaque mask pixels (alpha >= alpha_threshold) with a flat solid color, keeping exact mask."""
    arr = np.asarray(rgba.convert("RGBA"), dtype=np.uint8)
    mask = arr[..., 3] >= alpha_threshold
    out = np.zeros_like(arr)
    out[mask, 0] = rgb[0]
    out[mask, 1] = rgb[1]
    out[mask, 2] = rgb[2]
    out[mask, 3] = 255
    return Image.fromarray(out)


def build_shuffled_color_legend(
    scene: Scene,
    color_map: dict[str, MaskSwatch],
) -> list[dict]:
    """Return a non-depth-ordered list of {layer_id, object_name, color_name, hex, rgb} entries."""
    subjects = [layer for layer in scene.layers if not layer.background]
    by_name: dict[str, list[Layer]] = {}
    for layer in subjects:
        by_name.setdefault(layer.name, []).append(layer)

    ordered_layers: list[Layer] = []
    seen: set[str] = set()
    for name in SHUFFLED_LIVING_ROOM_OBJECTS:
        for layer in by_name.get(name, []):
            if layer.id not in seen:
                ordered_layers.append(layer)
                seen.add(layer.id)

    for layer in sorted(subjects, key=lambda item: item.id):
        if layer.id not in seen:
            ordered_layers.append(layer)
            seen.add(layer.id)

    legend: list[dict] = []
    for layer in ordered_layers:
        swatch = color_map[layer.id]
        legend.append(
            {
                "layer_id": layer.id,
                "object_name": layer.name,
                "color_name": swatch.name,
                "hex": swatch.hex,
                "rgb": list(swatch.rgb),
            }
        )
    return legend


def load_solid_mask_canvases(
    scene: Scene,
    scene_dir: Path,
    *,
    save_cutouts_dir: Path | None = None,
) -> tuple[dict[int, Image.Image], tuple[int, int, int, int], list[dict]]:
    """Build per-depth solid-color mask RGBA canvases and optionally export each solid cutout PNG."""
    color_map = assign_layer_mask_colors(scene)
    legend = build_shuffled_color_legend(scene, color_map)

    if save_cutouts_dir is not None:
        save_cutouts_dir.mkdir(parents=True, exist_ok=True)
        palette_payload = {
            "scene_id": scene.id,
            "background": {"hex": MASK_BG_HEX, "rgb": list(MASK_BG_RGB)},
            "stroke": {"hex": "#ff2626", "rgb": list(STROKE_RGB)},
            "layers": legend,
        }
        (save_cutouts_dir / "palette.json").write_text(
            json.dumps(palette_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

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

            if layer.background:
                scale = layer.scale if layer.scale > 1e-9 else 1.0
                target_w = max(1, int(round(rgba.width * scale)))
                target_h = max(1, int(round(rgba.height * scale)))
                solid_bg = Image.new("RGBA", (target_w, target_h), (*MASK_BG_RGB, 255))
                canvas.alpha_composite(solid_bg, (int(round(layer.x)), int(round(layer.y))))
                continue

            swatch = color_map[layer.id]
            if save_cutouts_dir is not None:
                cutout_solid = colorize_layer_mask(rgba, swatch.rgb)
                cutout_solid.save(save_cutouts_dir / f"{layer.id}.png")

            scale = layer.scale if layer.scale > 1e-9 else 1.0
            target_w = max(1, int(round(rgba.width * scale)))
            target_h = max(1, int(round(rgba.height * scale)))
            if (target_w, target_h) != rgba.size:
                rgba = rgba.resize((target_w, target_h), Image.Resampling.LANCZOS)
            solid_scaled = colorize_layer_mask(rgba, swatch.rgb)
            canvas.alpha_composite(solid_scaled, (int(round(layer.x)), int(round(layer.y))))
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

    return depth_canvases, crop_box, legend
