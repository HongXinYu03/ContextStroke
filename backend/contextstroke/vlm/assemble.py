"""Turn a solved stroke into the images and prompt for one VLM call."""

from __future__ import annotations

import math
import random

from contextstroke.algorithm.graph.export import export_relation_triplets, render_graph_overlay_png
from contextstroke.algorithm.scene import paths as scene_paths
from contextstroke.algorithm.scene.model import Scene
from PIL import Image

from . import config
from .prompts import compose_prompt
from .render import (
    build_contact_sheets,
    color_legend,
    compute_occlusion_summary,
    png_bytes,
    render_candidate,
    render_reference,
    render_segment_annotation,
    track_signature,
)
from .types import PackedImage, SelectConditions, SelectionPackage


def direct_triplet_text(scene: Scene, stroke, scope: str, include_depth: bool) -> str:
    payload = export_relation_triplets(
        scene,
        scope=scope,  # type: ignore[arg-type]
        stroke=stroke,
        include_depth_levels=include_depth,
    )
    kept: list[str] = []
    capture = False
    for line in payload["text"].splitlines():
        if line.startswith("笔触直接涉及"):
            kept.append(line)
            continue
        if line.startswith("【直接遮挡"):
            capture = True
            kept.append(line)
            continue
        if line.startswith("【其余"):
            capture = False
            continue
        if line.startswith("注："):
            kept.append(line)
            continue
        if capture:
            kept.append(line)
    if not any(line.startswith("- ") for line in kept):
        return "（没有直接遮挡或共面重叠关系。）"
    return "\n".join(kept)


def candidate_budget(conditions: SelectConditions, total: int, *, max_candidates: int | None = None) -> tuple[int, int | None]:
    """How many candidates fit in one request after the fixed images."""
    fixed = 1
    if conditions.stroke_order:
        fixed += 1
    if conditions.scene_overlay:
        fixed += 1
    if conditions.segment_annotation:
        fixed += 1
    pages = max(0, config.max_images() - fixed)
    cap = min(max_candidates if max_candidates is not None else config.max_candidates(), pages * 6)
    if total <= cap:
        return total, None
    return cap, total


def image_labels(conditions: SelectConditions, option_count: int) -> list[str]:
    labels = ["图 1：无遮挡完整笔触参考图"]
    if conditions.segment_annotation:
        labels.append(f"图 {len(labels) + 1}：当前选中候选的分段标注（绿实线在前，红虚线在后）")
    if conditions.stroke_order:
        labels.append(f"图 {len(labels) + 1}：笔触顺序图（蓝为起点，红为终点，无遮挡）")
    if conditions.scene_overlay:
        labels.append(f"图 {len(labels) + 1}：场景关系叠图（{conditions.scene_scope}）")
    sheet_start = len(labels)
    pages = math.ceil(option_count / 6) if option_count else 0
    for page_index in range(1, pages + 1):
        first = (page_index - 1) * 6 + 1
        last = min(page_index * 6, option_count)
        labels.append(f"图 {sheet_start + page_index}：候选拼图 第 {page_index} 页（#{first}–#{last}）")
    return labels


def assemble(
    scene: Scene,
    stroke: list,
    tracks: list[dict],
    conditions: SelectConditions,
    *,
    seed: int,
    max_candidates: int | None = None,
    render_images: bool = True,
    annotation_signature: str | None = None,
) -> SelectionPackage:
    rng = random.Random(seed)
    evaluated, truncated_from = candidate_budget(conditions, len(tracks), max_candidates=max_candidates)
    chosen = list(tracks[:evaluated])
    rng.shuffle(chosen)
    option_to_track = {f"#{index + 1}": track["id"] for index, track in enumerate(chosen)}
    option_to_signature = {f"#{index + 1}": track_signature(track) for index, track in enumerate(chosen)}
    signatures = {track["id"]: track_signature(track) for track in tracks}

    cell_w = config.grid_cell_width()
    cell_h = config.grid_cell_height()
    style = "mask" if conditions.solid_mask else "orig"
    occlusion: dict[str, str] = {}
    direction: str | None = None
    rendered: list[Image.Image] = []
    for option, track in zip(option_to_track, chosen):
        if conditions.occlusion_text:
            summary = compute_occlusion_summary(scene, track)
            occlusion[option] = summary["text"]
            direction = direction or summary["direction"]
        if render_images:
            rendered.append(render_candidate(scene, track, style=style, max_width=cell_w, max_height=cell_h))

    segment_caption = ""
    annotation_image: Image.Image | None = None
    if conditions.segment_annotation:
        if not annotation_signature:
            raise ValueError("请先选中一条深度候选，再使用分段标注。")
        annotated = next((track for track in tracks if track_signature(track) == annotation_signature), None)
        if annotated is None:
            raise ValueError("没有匹配的深度候选，请重新选择后再选优。")
        annotation_image, _segments, segment_caption = render_segment_annotation(
            scene, annotated, max_side=config.ref_max_side()
        )

    labels = image_labels(conditions, len(chosen))
    sheet_condition = "solid_mask" if conditions.solid_mask else "base"
    images: list[PackedImage] = []
    if render_images:
        cursor = 0
        reference = render_reference(scene, stroke, max_side=config.ref_max_side(), order=False)
        images.append(_pack(labels[cursor], reference, "base"))
        cursor += 1
        if annotation_image is not None:
            images.append(_pack(labels[cursor], annotation_image, "segment_annotation"))
            cursor += 1
        if conditions.stroke_order:
            order_image = render_reference(scene, stroke, max_side=config.ref_max_side(), order=True)
            images.append(_pack(labels[cursor], order_image, "stroke_order"))
            cursor += 1
        if conditions.scene_overlay:
            overlay_bytes = render_graph_overlay_png(
                scene,
                scope=conditions.scene_scope,
                stroke=stroke,
                include_depth_levels=conditions.triplet_depth,
                with_stroke=False,
                root=scene_paths.scenes_root(),
            )
            overlay = _limit_side(Image.open(io_bytes(overlay_bytes)).convert("RGB"), config.ref_max_side())
            images.append(_pack(labels[cursor], overlay, "scene_overlay"))
            cursor += 1
        sheets = build_contact_sheets(list(zip(option_to_track, rendered)))
        for sheet in sheets:
            images.append(_pack(labels[cursor], sheet, sheet_condition))
            cursor += 1

    triplet_text = ""
    if conditions.scene_triplets:
        triplet_text = direct_triplet_text(scene, stroke, conditions.scene_scope, conditions.triplet_depth)
    legend = color_legend(scene, rng) if conditions.solid_mask else ""
    composed, blocks = compose_prompt(
        conditions,
        image_labels=labels,
        options=list(option_to_track),
        occlusion_by_option=occlusion,
        occlusion_direction=direction,
        triplet_text=triplet_text,
        legend_text=legend,
        segment_text=segment_caption,
    )
    override = conditions.prompt_override.strip()
    prompt = override or composed
    return SelectionPackage(
        images=images,
        prompt=prompt,
        option_to_track_id=option_to_track,
        option_to_signature=option_to_signature,
        signatures_by_track_id=signatures,
        occlusion_direction=direction,
        total_candidates=len(tracks),
        evaluated_candidates=len(chosen),
        truncated_from=truncated_from,
        seed=seed,
        conditions=conditions,
        prompt_blocks=blocks,
        prompt_overridden=bool(override),
    )


def _pack(label: str, image: Image.Image, condition: str) -> PackedImage:
    rgb = image.convert("RGB")
    return PackedImage(label=label, png=png_bytes(rgb), width=rgb.width, height=rgb.height, condition=condition)


def io_bytes(payload: bytes):
    import io

    return io.BytesIO(payload)


def _limit_side(image: Image.Image, max_side: int) -> Image.Image:
    longest = max(image.width, image.height)
    if longest <= max_side:
        return image
    scale = max_side / longest
    size = (max(1, int(round(image.width * scale))), max(1, int(round(image.height * scale))))
    return image.resize(size, Image.Resampling.LANCZOS)
