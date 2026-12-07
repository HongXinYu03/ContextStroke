"""Selection flow: solve, pack optional conditions, call the model, map the reply back."""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from dataclasses import replace

from contextstroke.algorithm.scene import apply_depths, load_scene
from contextstroke.algorithm.solve import solve

from .assemble import assemble
from .client import VlmUpstreamError, chat_completion
from .debug_store import debug_store
from .parser import parse_selection
from .render import png_bytes, render_segment_annotation, track_signature
from . import config as vlm_config
from .types import SelectConditions


async def select_best(
    scene_id: str,
    depths: dict[str, int] | None,
    stroke: list,
    conditions: SelectConditions,
    *,
    seed: int | None = None,
    max_candidates: int | None = None,
    annotation_signature: str | None = None,
    chat=None,
) -> dict:
    started = time.perf_counter()
    try:
        scene = apply_depths(load_scene(scene_id), depths)
    except FileNotFoundError as error:
        raise FileNotFoundError("找不到场景") from error
    solve_started = time.perf_counter()
    solved = await asyncio.to_thread(solve, scene, stroke)
    solve_ms = int((time.perf_counter() - solve_started) * 1000)
    tracks = solved.get("tracks") or []
    if not tracks:
        return _short(
            "no_candidates",
            scene_id,
            conditions,
            solved.get("message") or "笔触没有可用的深度候选。",
            solve_ms,
            started,
        )
    signatures = {track["id"]: track_signature(track) for track in tracks}
    if len(tracks) == 1:
        only = tracks[0]
        payload = _short("single_candidate", scene_id, conditions, "", solve_ms, started)
        payload.update(
            {
                "total_candidates": 1,
                "evaluated_candidates": 1,
                "best_track_id": only["id"],
                "best_signature": signatures[only["id"]],
                "best_option": None,
                "signatures_by_track_id": signatures,
            }
        )
        return payload

    chosen_seed = seed if seed is not None else random.SystemRandom().randrange(1, 2**31)
    render_started = time.perf_counter()
    package = await asyncio.to_thread(
        assemble,
        scene,
        stroke,
        tracks,
        conditions,
        seed=chosen_seed,
        max_candidates=max_candidates,
        annotation_signature=annotation_signature,
    )
    render_ms = int((time.perf_counter() - render_started) * 1000)
    if package.evaluated_candidates < 1:
        raise VlmUpstreamError("打开的图像条件太多，已经没有空位放候选拼图。请关闭一张条件图。", 400)

    run_id = uuid.uuid4().hex[:12]
    debug_store.put(run_id, [image.png for image in package.images])
    caller = chat or chat_completion
    vlm_started = time.perf_counter()
    completion = await caller([image.png for image in package.images], package.prompt)
    vlm_ms = int((time.perf_counter() - vlm_started) * 1000)
    parsed = parse_selection(
        completion.get("text") or "",
        reasoning=completion.get("reasoning"),
        option_to_track_id=package.option_to_track_id,
        option_to_signature=package.option_to_signature,
    )
    return {
        "status": parsed["status"],
        "run_id": run_id,
        "intent_mode": conditions.intent_mode(),
        "model": completion.get("model"),
        "total_candidates": package.total_candidates,
        "evaluated_candidates": package.evaluated_candidates,
        "truncated_from": package.truncated_from,
        "best_track_id": parsed["best_track_id"],
        "best_signature": parsed["best_signature"],
        "best_option": parsed["best_option"],
        "top3": parsed["top3"],
        "inferred_intent": parsed["inferred_intent"],
        "selection_rationale": parsed["selection_rationale"],
        "eliminated": parsed["eliminated"],
        "parse_warnings": parsed["parse_warnings"],
        "occlusion_direction": package.occlusion_direction,
        "signatures_by_track_id": package.signatures_by_track_id,
        "usage": completion.get("usage"),
        "timing_ms": {
            "solve": solve_ms,
            "render": render_ms,
            "vlm": vlm_ms,
            "total": int((time.perf_counter() - started) * 1000),
        },
        "debug": {
            "seed": package.seed,
            "option_to_track_id": package.option_to_track_id,
            "option_to_signature": package.option_to_signature,
            "images": [
                {
                    "index": index,
                    "label": image.label,
                    "url": f"/api/vlm/runs/{run_id}/images/{index}",
                    "width": image.width,
                    "height": image.height,
                    "condition": image.condition,
                }
                for index, image in enumerate(package.images)
            ],
            "prompt": package.prompt,
            "blocks": package.prompt_blocks,
            "prompt_overridden": package.prompt_overridden,
            "thinking": parsed["thinking"],
            "raw_response": parsed["raw_response"],
            "parsed_json": parsed["parsed_json"],
        },
        "conditions": _condition_payload(conditions),
    }


async def preview_prompt(
    scene_id: str,
    depths: dict[str, int] | None,
    stroke: list,
    conditions: SelectConditions,
    *,
    seed: int | None = None,
    max_candidates: int | None = None,
    annotation_signature: str | None = None,
) -> dict:
    """Compose the prompt for the current stroke without loading the model."""
    try:
        scene = apply_depths(load_scene(scene_id), depths)
    except FileNotFoundError as error:
        raise FileNotFoundError("找不到场景") from error
    solved = await asyncio.to_thread(solve, scene, stroke)
    tracks = solved.get("tracks") or []
    if len(tracks) < 2:
        return {"prompt": "", "seed": None, "option_to_track_id": {}, "message": solved.get("message") or "至少需要两条候选才能生成提示词。"}
    chosen_seed = seed if seed is not None else random.SystemRandom().randrange(1, 2**31)
    package = await asyncio.to_thread(
        assemble,
        scene,
        stroke,
        tracks,
        replace(conditions, prompt_override=""),
        seed=chosen_seed,
        max_candidates=max_candidates,
        render_images=False,
        annotation_signature=annotation_signature,
    )
    return {
        "prompt": package.prompt,
        "blocks": package.prompt_blocks,
        "seed": package.seed,
        "option_to_track_id": package.option_to_track_id,
        "message": "",
    }


def build_segment_annotation(scene_id: str, depths: dict[str, int] | None, stroke: list, signature: str) -> dict:
    if not signature:
        raise ValueError("请先选中一条深度候选，再导出分段标注。")
    try:
        scene = apply_depths(load_scene(scene_id), depths)
    except FileNotFoundError as error:
        raise FileNotFoundError("找不到场景") from error
    tracks = solve(scene, stroke).get("tracks") or []
    track = next((item for item in tracks if track_signature(item) == signature), None)
    if track is None:
        raise ValueError("没有匹配的深度候选，请重新选择后再导出。")
    image, segments, text = render_segment_annotation(scene, track, max_side=vlm_config.ref_max_side())
    payload = png_bytes(image)
    return {"png": payload, "segments": segments, "text": text, "width": image.width, "height": image.height}


def _short(status: str, scene_id: str, conditions: SelectConditions, message: str, solve_ms: int, started: float) -> dict:
    return {
        "status": status,
        "message": message,
        "scene": scene_id,
        "run_id": None,
        "intent_mode": conditions.intent_mode(),
        "model": None,
        "total_candidates": 0,
        "evaluated_candidates": 0,
        "truncated_from": None,
        "best_track_id": None,
        "best_signature": None,
        "best_option": None,
        "top3": [],
        "inferred_intent": "",
        "selection_rationale": "",
        "eliminated": [],
        "parse_warnings": [],
        "occlusion_direction": None,
        "signatures_by_track_id": {},
        "usage": None,
        "timing_ms": {"solve": solve_ms, "render": 0, "vlm": 0, "total": int((time.perf_counter() - started) * 1000)},
        "debug": None,
        "conditions": _condition_payload(conditions),
    }


def _condition_payload(conditions: SelectConditions) -> dict:
    return {
        "user_intent": conditions.user_intent,
        "stroke_order": conditions.stroke_order,
        "occlusion_text": conditions.occlusion_text,
        "scene_triplets": conditions.scene_triplets,
        "triplet_depth": conditions.triplet_depth,
        "scene_scope": conditions.scene_scope,
        "scene_overlay": conditions.scene_overlay,
        "solid_mask": conditions.solid_mask,
        "intent_rules": conditions.intent_rules,
        "segment_annotation": conditions.segment_annotation,
        "prompt_override": bool(conditions.prompt_override.strip()),
    }
