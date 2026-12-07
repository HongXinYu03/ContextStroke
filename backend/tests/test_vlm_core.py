import shutil
from pathlib import Path

import numpy as np
from PIL import Image
import io

from contextstroke.algorithm.scene import Layer, Scene, apply_depths, ensure_blocks_scene, load_scene
from contextstroke.algorithm.scene import paths as scene_paths
from contextstroke.algorithm.solve import solve
from contextstroke.vlm.assemble import assemble, candidate_budget
from contextstroke.vlm.debug_store import DebugStore
from contextstroke.vlm.parser import parse_selection
from contextstroke.vlm.render import (
    compute_occlusion_summary,
    png_bytes,
    render_candidate,
    render_segment_annotation,
    track_signature,
)
from contextstroke.vlm.types import SelectConditions


def _layer(layer_id, name, depth, width, height, rect):
    mask = np.zeros((height, width), np.uint8)
    x, y, rect_width, rect_height = rect
    mask[y : y + rect_height, x : x + rect_width] = 255
    return Layer(layer_id, name, depth, 0, 0, f"{layer_id}.png", mask)


def _memory_scene():
    layer = _layer("plant", "前景植物", 1, 400, 200, (20, 20, 200, 80))
    return Scene("memory", "memory", 400, 200, [layer])


def test_track_signature_matches_frontend_formula():
    track = {
        "segments": [
            {"relation": "band", "label": "0-1", "layer_ids": ["a", "b"], "slot_depth": 0.5},
            {"relation": "off", "label": "空白", "layer_ids": [], "slot_depth": None},
        ]
    }
    assert track_signature(track) == "band|0-1|a,b|0.5;off|空白||"


def test_occlusion_summary_is_scene_agnostic():
    scene = _memory_scene()
    result = solve(scene, [(40, 50), (180, 50)])
    front = next(track for track in result["tracks"] if track["summary"] == "0-1")
    behind = next(track for track in result["tracks"] if track["summary"] == "1-2")
    front_summary = compute_occlusion_summary(scene, front)
    behind_summary = compute_occlusion_summary(scene, behind)
    assert "前景植物(前)" in front_summary["text"]
    assert "前景植物(后)" in behind_summary["text"]
    assert front_summary["direction"] in {"left_to_right", "top_to_bottom"}
    assert "living_room" not in front_summary["text"]


def _blocks(monkeypatch) -> Scene:
    root = Path(__file__).resolve().parent / "_workspace_vlm"
    if root.exists():
        shutil.rmtree(root)
    root.mkdir()
    monkeypatch.setattr(scene_paths, "scenes_root", lambda: root)
    ensure_blocks_scene(root)
    return apply_depths(load_scene("blocks"), {"plant": 1, "table": 2, "slippers": 2, "picture": 3})


def test_renders_reference_candidates_and_keeps_stroke_width(monkeypatch):
    scene = _blocks(monkeypatch)
    stroke = [[660, 112], [520, 300], [300, 320]]
    solved = solve(scene, stroke)
    assert len(solved["tracks"]) > 1
    image = render_candidate(scene, solved["tracks"][0], style="orig", max_width=640, max_height=426)
    assert image.width <= 640
    assert image.height <= 426
    pixels = np.asarray(image)
    red = (pixels[:, :, 0] > 200) & (pixels[:, :, 1] < 90) & (pixels[:, :, 2] < 90)
    assert int(red.sum()) > 20
    mask_image = render_candidate(scene, solved["tracks"][0], style="mask", max_width=640, max_height=426)
    assert mask_image.size == image.size
    assert png_bytes(mask_image)


def test_prompt_blocks_follow_flags(monkeypatch):
    scene = _blocks(monkeypatch)
    stroke = [[660, 112], [520, 300], [300, 320]]
    tracks = solve(scene, stroke)["tracks"]
    bare = assemble(scene, stroke, tracks, SelectConditions(), seed=1)
    assert "单物体缠绕" not in bare.prompt
    assert "前后交互序列" not in bare.prompt
    assert "直接遮挡" not in bare.prompt
    assert "纯色色卡" not in bare.prompt
    assert "笔触顺序图" not in bare.prompt
    assert bare.images[0].label.startswith("图 1")
    full = assemble(
        scene,
        stroke,
        tracks,
        SelectConditions(
            user_intent="从桌子后方绕过",
            stroke_order=True,
            occlusion_text=True,
            scene_triplets=True,
            triplet_depth=True,
            scene_scope="local",
            scene_overlay=True,
            solid_mask=True,
            intent_rules=True,
        ),
        seed=3,
    )
    assert "单物体缠绕" in full.prompt
    assert "前后交互序列" in full.prompt
    assert "直接遮挡" in full.prompt
    assert "(d=" in full.prompt
    assert "纯色色卡" in full.prompt
    assert any("笔触顺序图" in image.label for image in full.images)
    assert any("场景关系叠图" in image.label for image in full.images)
    assert "从桌子后方绕过" in full.prompt
    assert {block["condition"] for block in full.prompt_blocks} >= {
        "base",
        "user_intent",
        "stroke_order",
        "occlusion_text",
        "scene_triplets",
        "solid_mask",
        "intent_rules",
    }
    assert full.images[0].condition == "base"
    assert any(image.condition == "stroke_order" for image in full.images)
    assert any(image.condition == "scene_overlay" for image in full.images)
    assert full.images[-1].condition == "solid_mask"
    assert not full.prompt_overridden
    sheet = Image.open(io.BytesIO(full.images[-1].png))
    assert sheet.width > 640
    assert full.option_to_track_id
    assert set(full.option_to_signature) == set(full.option_to_track_id)
    for option, track_id in full.option_to_track_id.items():
        assert full.option_to_signature[option] == full.signatures_by_track_id[track_id]


def test_segment_annotation_marks_front_or_behind(monkeypatch):
    scene = _blocks(monkeypatch)
    stroke = [[660, 112], [520, 300], [300, 320]]
    tracks = solve(scene, stroke)["tracks"]
    image, segments, text = render_segment_annotation(scene, tracks[0], max_side=640)
    assert image.width <= 640 and image.height <= 640
    pixels = np.asarray(image)
    green = (pixels[:, :, 1] > 140) & (pixels[:, :, 0] < 140)
    red = (pixels[:, :, 0] > 180) & (pixels[:, :, 1] < 120)
    assert int(green.sum() + red.sum()) > 10
    assert segments
    assert segments[0]["step"] == 1
    assert text.startswith("1. ")
    assert segments[0]["object_name"] in text
    bare = assemble(scene, stroke, tracks, SelectConditions(), seed=1, render_images=False)
    assert "分段标注" not in bare.prompt
    marked = assemble(
        scene,
        stroke,
        tracks,
        SelectConditions(segment_annotation=True),
        seed=1,
        render_images=False,
        annotation_signature=track_signature(tracks[0]),
    )
    assert "当前选中读法的分段标注" in marked.prompt
    assert "1. " in marked.prompt
    assert any(block["condition"] == "segment_annotation" for block in marked.prompt_blocks)


def test_prompt_override_replaces_composed_text(monkeypatch):
    scene = _blocks(monkeypatch)
    tracks = solve(scene, [[660, 112], [520, 300], [300, 320]])["tracks"]
    package = assemble(
        scene,
        [[660, 112], [520, 300], [300, 320]],
        tracks,
        SelectConditions(prompt_override="只使用这一段自定义提示词。"),
        seed=1,
        render_images=False,
    )
    assert package.prompt == "只使用这一段自定义提示词。"
    assert package.prompt_overridden
    assert package.prompt_blocks
    assert package.option_to_track_id


def test_candidate_budget_truncates_without_rendering():
    kept, truncated = candidate_budget(SelectConditions(stroke_order=True, scene_overlay=True), 40)
    assert kept == 36
    assert truncated == 40
    kept_small, truncated_small = candidate_budget(SelectConditions(), 4)
    assert kept_small == 4
    assert truncated_small is None


def test_parser_covers_common_model_replies():
    mapping = {"#1": "7", "#2": "1", "#3": "4"}
    signatures = {"#1": "sig-7", "#2": "sig-1", "#3": "sig-4"}
    standard = parse_selection(
        '{"best_choice": "#2", "top3_ranking": ["#2", "#1", "#3"], "inferred_intent": "缠绕", "selection_rationale": "因为", "eliminated_implausible": [{"option": "#3", "reason": "穿帮"}]}',
        reasoning=None,
        option_to_track_id=mapping,
        option_to_signature=signatures,
    )
    assert standard["status"] == "ok"
    assert standard["best_track_id"] == "1"
    assert standard["best_signature"] == "sig-1"
    fenced = parse_selection(
        '```json\n{"best_choice": "方案3", "top3_ranking": ["#03", "1"]}\n```',
        reasoning=None,
        option_to_track_id=mapping,
        option_to_signature=signatures,
    )
    assert fenced["best_option"] == "#3"
    assert fenced["top3"][0]["option"] == "#3"
    thought = parse_selection(
        '<think>先看吊灯</think>{"best_choice": "#1", "top3_ranking": ["#2"]}',
        reasoning="reasoning_content",
        option_to_track_id=mapping,
        option_to_signature=signatures,
    )
    assert thought["best_option"] == "#1"
    assert thought["top3"][0]["option"] == "#1"
    assert "先看吊灯" in (thought["thinking"] or "")
    trailing = parse_selection(
        '{"best_choice": "#1", "top3_ranking": ["#1",],}',
        reasoning=None,
        option_to_track_id=mapping,
        option_to_signature=signatures,
    )
    assert trailing["status"] == "ok"
    missing = parse_selection(
        '{"top3_ranking": ["#2", "#1"]}',
        reasoning=None,
        option_to_track_id=mapping,
        option_to_signature=signatures,
    )
    assert missing["best_option"] == "#2"
    assert any("best_choice" in warning for warning in missing["parse_warnings"])
    illegal = parse_selection(
        '{"best_choice": "#9", "top3_ranking": ["#9", "#2"]}',
        reasoning=None,
        option_to_track_id=mapping,
        option_to_signature=signatures,
    )
    assert illegal["best_option"] == "#2"
    broken = parse_selection("这不是 JSON", reasoning=None, option_to_track_id=mapping, option_to_signature=signatures)
    assert broken["status"] == "parse_error"
    assert broken["raw_response"] == "这不是 JSON"


def test_debug_store_evicts_old_runs():
    store = DebugStore(max_runs=2, max_bytes=10_000)
    store.put("a", [b"one"])
    store.put("b", [b"two"])
    store.put("c", [b"three"])
    assert store.get("a", 0) is None
    assert store.get("c", 0) == b"three"
    assert store.get("c", 1) is None
