"""Tests for Pre-Stage B Enhanced (Solid-Color Mask) rendering and pipeline."""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[2]
ENHANCED_DIR = REPO_ROOT / "experiments" / "pre_stage_b_enhanced"
SCENES_ROOT = REPO_ROOT / "backend" / "scenes"

if str(ENHANCED_DIR) not in sys.path:
    sys.path.insert(0, str(ENHANCED_DIR))

from apply_annotations import apply_annotations  # noqa: E402
from build_web_enhanced import build_web  # noqa: E402
from contextstroke.algorithm.scene import load_scene  # noqa: E402
from evaluate_enhanced import evaluate_all  # noqa: E402
from prepare_enhanced import prepare_dataset  # noqa: E402
from run_enhanced_cdp import plan_grid_task, plan_tournament_chunks  # noqa: E402
from solid_mask import (  # noqa: E402
    MASK_BG_RGB,
    MASK_PALETTE,
    STROKE_RGB,
    assign_layer_mask_colors,
    build_shuffled_color_legend,
    colorize_layer_mask,
)


def _rgb_dist(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def test_colorize_layer_mask_preserves_exact_alpha_mask() -> None:
    arr = np.zeros((16, 16, 4), dtype=np.uint8)
    arr[2:10, 3:12] = [12, 34, 56, 200]  # opaque foreground
    arr[10:14, 4:10] = [99, 88, 77, 127]  # just below threshold -> transparent
    arr[14, 14] = [1, 2, 3, 128]  # exact threshold -> opaque
    src = Image.fromarray(arr)

    rgb = (37, 99, 235)
    out = colorize_layer_mask(src, rgb)
    out_arr = np.asarray(out)

    expected_mask = arr[..., 3] >= 128
    assert np.array_equal(out_arr[..., 3] == 255, expected_mask)
    assert np.array_equal(out_arr[..., 3] == 0, ~expected_mask)
    assert np.all(out_arr[expected_mask, :3] == np.array(rgb, dtype=np.uint8))
    assert np.all(out_arr[~expected_mask] == 0)


def test_palette_distinct_red_free_and_synced_with_frontend() -> None:
    scene = load_scene("living_room", SCENES_ROOT)
    color_map = assign_layer_mask_colors(scene)
    subjects = [layer for layer in scene.layers if not layer.background]

    assert len(color_map) == len(subjects) == 11
    hexes = [swatch.hex for swatch in color_map.values()]
    assert len(set(hexes)) == len(hexes)

    # Every foreground color stays strongly separated from bright red stroke and dark background
    for swatch in color_map.values():
        assert _rgb_dist(swatch.rgb, STROKE_RGB) >= 120.0
        assert _rgb_dist(swatch.rgb, MASK_BG_RGB) >= 100.0

    # Shuffled legend must not be sorted monotonically by depth
    legend = build_shuffled_color_legend(scene, color_map)
    depth_by_id = {layer.id: layer.depth for layer in subjects}
    legend_depths = [depth_by_id[item["layer_id"]] for item in legend]
    assert legend_depths != sorted(legend_depths)
    assert legend_depths != sorted(legend_depths, reverse=True)

    # Exact HEX sync with frontend/src/maskPalette.ts
    ts_text = (REPO_ROOT / "frontend" / "src" / "maskPalette.ts").read_text(encoding="utf-8")
    ts_hexes = re.findall(r"hex:\s*'(#[\da-fA-F]{6})'", ts_text)
    py_hexes = [swatch.hex for swatch in MASK_PALETTE]
    assert ts_hexes == py_hexes


def test_tournament_chunking_respects_ten_image_cap() -> None:
    for n in (6, 7, 16, 24, 32):
        opts = [f"#{i + 1}" for i in range(n)]
        chunks, adv = plan_tournament_chunks(opts, max_per_group=7)
        # 2 reference images (orig + mask) + group size <= 9 <= 10
        assert all(len(chunk) + 2 <= 9 for chunk in chunks)
        if len(chunks) > 1:
            assert len(chunks) * adv + 2 <= 9


def test_enhanced_end_to_end_pipeline_smoke(tmp_path: Path) -> None:
    input_dir = tmp_path / "selection_json"
    output_dir = tmp_path / "pre_stage_b_enhanced"
    input_dir.mkdir(parents=True)

    # Synthetic semantic stroke crossing sofa (layer-8) and brown table (layer-6)
    stroke_payload = {
        "format": "contextstroke-stroke-v1",
        "scene_id": "living_room",
        "stroke": [[920, 960], [1220, 1020], [1560, 1090]],
    }
    (input_dir / "semantic_01.json").write_text(
        json.dumps(stroke_payload, ensure_ascii=False), encoding="utf-8"
    )

    manifest = prepare_dataset(input_dir, output_dir, scene_id="living_room", line_width=6)
    assert len(manifest["strokes"]) == 1
    st = manifest["strokes"][0]
    assert st["stroke_id"] == "stroke_01"
    assert st["num_candidates"] >= 2

    # Verify solid cutout PNGs & palette.json
    solid_dir = output_dir / "solid_layers"
    assert (solid_dir / "palette.json").is_file()
    cutout_pngs = list(solid_dir.glob("*.png"))
    assert len(cutout_pngs) == 11

    # Verify per-stroke dual-view outputs
    sdir = output_dir / "strokes" / "stroke_01"
    for fname in ("clean.png", "stroke_6px.png", "mask_clean.png", "mask_stroke_6px.png"):
        assert (sdir / fname).is_file()
    with Image.open(sdir / "clean.png") as orig_im, Image.open(sdir / "mask_clean.png") as mask_im:
        assert orig_im.size == mask_im.size
    assert (output_dir / "overview.html").is_file()

    # Apply custom semantic annotation
    gold_cid = st["candidates"][0]["cand_id"]
    wrong_cid = st["candidates"][-1]["cand_id"]
    manifest = apply_annotations(
        output_dir,
        {
            "stroke_01": {
                "active": True,
                "intent_guided_prompt": "我想画一条从沙发前绕过并穿过棕色茶几的丝巾",
                "intent_guided_gold": [gold_cid],
                "intent_free_gold": [gold_cid],
            }
        },
    )
    st = manifest["strokes"][0]

    # Validate prompt & image planning across M-b, M-c, S-b-orig, S-c-orig
    for cond in ("M-b", "M-c", "S-b-orig", "S-c-orig"):
        imgs, prompt, opt_to_cand = plan_grid_task(
            output_dir, manifest, st, cond, "intent_guided", "perm_1"
        )
        assert len(imgs) <= 10
        assert all(p.is_file() for p in imgs)
        assert "丝巾" in prompt
        if cond in {"M-b", "M-c"}:
            assert imgs[0].name == "stroke_6px.png"
            assert imgs[1].name == "mask_stroke_6px.png"
            assert "深灰暗底 #1c2029" in prompt
        else:
            assert imgs[0].name == "stroke_6px.png"
            assert "深灰暗底 #1c2029" not in prompt
        if cond in {"M-c", "S-c-orig"}:
            assert "前后交互序列" in prompt
        else:
            assert "前后交互序列" not in prompt
        assert set(opt_to_cand.values()) == {c["cand_id"] for c in st["candidates"]}

    # Inject mock predictions (M-b hits gold, S-b-orig misses) and verify evaluation + delta + web build
    for cond, picked_cid in (("M-b", gold_cid), ("S-b-orig", wrong_cid)):
        for perm in ("perm_1", "perm_2"):
            opt = st["permutations"][perm]["cand_to_option"][picked_cid]
            rdir = output_dir / "runs" / "mock_model" / cond / "intent_guided" / "stroke_01" / perm
            rdir.mkdir(parents=True, exist_ok=True)
            (rdir / "pred.json").write_text(
                json.dumps(
                    {
                        "best_choice": opt,
                        "top3_ranking": [opt],
                        "selection_rationale": "mock",
                        "top3_eval": [],
                        "eliminated_implausible": [],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

    summary = evaluate_all(output_dir)
    assert summary["total_runs"] == 4
    by_cond = {row["condition"]: row for row in summary["summaries"]}
    assert by_cond["M-b"]["top1_accuracy"] == 1.0
    assert by_cond["M-b"]["perm_exact_consistency"] == 1.0
    assert by_cond["S-b-orig"]["top1_accuracy"] == 0.0
    assert len(summary["comparisons"]) == 1
    assert summary["comparisons"][0]["delta_top1"] == 1.0

    index_html = build_web(output_dir)
    assert index_html.is_file()
    assert (output_dir / "web" / "data.js").is_file()


def test_pre_stage_b_sd_se_incremental_pipeline(tmp_path: Path) -> None:
    """Verify prepare_solid_assets + S-d/S-e prompt/eval/web integration without altering existing perms."""
    pre_b_dir = REPO_ROOT / "experiments" / "pre_stage_b"
    if str(pre_b_dir) not in sys.path:
        sys.path.insert(0, str(pre_b_dir))

    from build_web_b import build_web as build_web_b  # noqa: E402
    from evaluate_b import evaluate_all as evaluate_b  # noqa: E402
    from prepare_solid_assets import prepare_solid_assets  # noqa: E402
    from run_selection_cdp import plan_grid_task as plan_pre_b_grid  # noqa: E402

    # Bootstrap a miniature existing pre_stage_b directory using prepare_dataset
    input_dir = tmp_path / "selection_json"
    out_dir = tmp_path / "pre_stage_b"
    input_dir.mkdir(parents=True)
    stroke_payload = {
        "format": "contextstroke-stroke-v1",
        "scene_id": "living_room",
        "stroke": [[920, 960], [1220, 1020], [1560, 1090]],
    }
    (input_dir / "stroke_01.json").write_text(
        json.dumps(stroke_payload, ensure_ascii=False), encoding="utf-8"
    )

    manifest = prepare_dataset(input_dir, out_dir, scene_id="living_room", line_width=6)
    # Remove color_legend_shuffled and mask dirs to mimic legacy pre_stage_b layout
    manifest.pop("color_legend_shuffled", None)
    st = manifest["strokes"][0]
    gold_cid = st["candidates"][0]["cand_id"]
    st["annotations"]["intent_free_gold"] = [gold_cid]
    st["annotations"]["intent_guided_prompt"] = "绕过沙发并穿过茶几的丝巾"
    st["annotations"]["intent_guided_gold"] = [gold_cid]
    orig_perm_1 = list(st["permutations"]["perm_1"]["order"])
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    updated = prepare_solid_assets(out_dir)
    assert len(updated["color_legend_shuffled"]) == 11
    # Existing perm_1 order must remain untouched
    assert updated["strokes"][0]["permutations"]["perm_1"]["order"] == orig_perm_1

    st_u = updated["strokes"][0]
    for cond in ("S-d", "S-e"):
        imgs, prompt, _ = plan_pre_b_grid(out_dir, updated, st_u, cond, "intent_guided", "perm_1")
        assert len(imgs) <= 10
        assert all(p.is_file() for p in imgs)
        assert imgs[0].name == "stroke_6px.png"
        assert imgs[1].name == "mask_stroke_6px.png"
        assert "深灰暗底 #1c2029" in prompt
        if cond == "S-e":
            assert "前后交互序列" in prompt
        else:
            assert "前后交互序列" not in prompt

        for perm in ("perm_1", "perm_2"):
            opt = st_u["permutations"][perm]["cand_to_option"][gold_cid]
            rdir = out_dir / "runs" / "gemini_web_auto" / cond / "intent_guided" / "stroke_01" / perm
            rdir.mkdir(parents=True, exist_ok=True)
            (rdir / "pred.json").write_text(
                json.dumps({"best_choice": opt, "top3_ranking": [opt]}, ensure_ascii=False),
                encoding="utf-8",
            )

    summary = evaluate_b(out_dir)
    assert [row["condition"] for row in summary["summaries"]] == ["S-d", "S-e"]
    build_web_b(out_dir)
    html = (out_dir / "web" / "index.html").read_text(encoding="utf-8")
    assert "S-d 拼图+纯色crop" in html
    assert "S-e 拼图+纯色crop + 结构化文字" in html

