"""HTTP API. The algorithm stays independent of FastAPI."""

from __future__ import annotations

import asyncio
import base64
import math
import shutil
from typing import Literal
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator
from starlette.background import BackgroundTask

from contextstroke.algorithm.graph import (
    build_scene_graph,
    export_relation_matrix,
    export_relation_triplets,
    render_graph_overlay_png,
)
from contextstroke.algorithm.scene import (
    add_layer,
    annotate_instance,
    apply_depths,
    delete_layer,
    delete_scene,
    export_scene_zip,
    import_scene_zip,
    layer_file,
    list_scenes,
    load_scene,
    merge_layers,
    scene_manifest,
    sync_depths,
    update_layer,
    update_scene_meta,
)
from contextstroke.algorithm.solve import solve
from contextstroke.vlm import config as vlm_config
from contextstroke.vlm.client import VlmUpstreamError, list_models, model_is_loaded
from contextstroke.vlm.prompts import CONDITION_FIELDS, PRESETS
from contextstroke.vlm.service import build_segment_annotation, preview_prompt, select_best
from contextstroke.vlm.debug_store import debug_store
from contextstroke.vlm.types import SelectConditions

app = FastAPI(title="ContextStroke")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5174", "http://localhost:5174"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class AddLayerRequest(BaseModel):
    name: str = "图层"
    image_base64: str
    depth: int | None = None


class MergeRequest(BaseModel):
    ids: list[str] = Field(min_length=2, max_length=2)
    depth: int | None = None

    @field_validator("depth")
    @classmethod
    def depth_is_positive(cls, value: int | None) -> int | None:
        if value is not None and value < 1:
            raise ValueError("深度必须是正整数")
        return value


class UpdateLayerRequest(BaseModel):
    x: int | None = None
    y: int | None = None
    scale: float | None = None
    background: bool | None = None


class DepthsRequest(BaseModel):
    depths: dict[str, int] = Field(default_factory=dict)

    @field_validator("depths")
    @classmethod
    def depths_are_positive(cls, value: dict[str, int]) -> dict[str, int]:
        for name, depth in value.items():
            if depth < 1:
                raise ValueError(f"{name} 的深度必须是正整数")
        return value


class SolveRequest(BaseModel):
    scene: str
    depths: dict[str, int] | None = None
    stroke: list[list[float]] = Field(min_length=0)

    @field_validator("depths")
    @classmethod
    def depths_are_positive(cls, value: dict[str, int] | None) -> dict[str, int] | None:
        if value is None:
            return None
        for name, depth in value.items():
            if depth < 1:
                raise ValueError(f"{name} 的深度必须是正整数")
        return value

    @field_validator("stroke")
    @classmethod
    def stroke_points(cls, value: list[list[float]]) -> list[list[float]]:
        for point in value:
            if len(point) != 2 or not all(math.isfinite(item) for item in point):
                raise ValueError("笔触点必须是有限的二维坐标")
        return value


def _check_depths(value: dict[str, int] | None) -> dict[str, int] | None:
    if value is None:
        return None
    for name, depth in value.items():
        if depth < 1:
            raise ValueError(f"{name} 的深度必须是正整数")
    return value


class GraphRequest(BaseModel):
    depths: dict[str, int] | None = None

    @field_validator("depths")
    @classmethod
    def depths_are_positive(cls, value: dict[str, int] | None) -> dict[str, int] | None:
        return _check_depths(value)


class GraphExportRequest(GraphRequest):
    format: Literal["matrix", "triplets", "overlay"]
    scope: Literal["global", "local"] = "global"
    stroke: list[list[float]] | None = None
    layer_ids: list[str] | None = None
    base_style: Literal["orig", "mask"] = "orig"
    include_depth_levels: bool = False
    with_stroke: bool = False

    @field_validator("stroke")
    @classmethod
    def check_stroke(cls, value: list[list[float]] | None) -> list[list[float]] | None:
        if value is None:
            return None
        for point in value:
            if len(point) != 2 or not all(math.isfinite(item) for item in point):
                raise ValueError("笔触点必须是有限的二维坐标")
        return value


class InstanceRequest(GraphRequest):
    category: str | None = None
    metric_width: float | None = None
    metric_height: float | None = None


class SceneMetaRequest(BaseModel):
    name: str | None = None
    meters_per_pixel: float | None = None


@app.get("/api/health")
def health() -> dict[str, bool]:
    return {"ok": True}


@app.get("/api/scenes")
def get_scenes() -> list[dict[str, str]]:
    return list_scenes()


@app.post("/api/scenes/import")
async def post_import(
    file: UploadFile = File(...),
    name: str | None = Form(default=None),
) -> dict:
    payload = await file.read()
    try:
        return import_scene_zip(payload, name=name)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/api/scenes/{scene_id}")
def get_scene(scene_id: str) -> dict:
    try:
        return scene_manifest(scene_id)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到场景") from error
    except (KeyError, TypeError, ValueError) as error:
        raise HTTPException(status_code=400, detail="场景清单无法读取") from error


@app.put("/api/scenes/{scene_id}/depths")
def put_depths(scene_id: str, body: DepthsRequest) -> dict:
    try:
        return sync_depths(scene_id, body.depths)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到场景") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.post("/api/scenes/{scene_id}/export")
def post_export(scene_id: str, body: DepthsRequest | None = None) -> FileResponse:
    try:
        zip_path, download_name = export_scene_zip(
            scene_id,
            depths=body.depths if body and body.depths else None,
        )
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到场景") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    def cleanup() -> None:
        shutil.rmtree(zip_path.parent, ignore_errors=True)

    return FileResponse(
        zip_path,
        media_type="application/zip",
        filename=download_name,
        background=BackgroundTask(cleanup),
    )


@app.post("/api/scenes/{scene_id}/layers")
def post_layer(scene_id: str, body: AddLayerRequest) -> dict:
    try:
        png_bytes = base64.b64decode(body.image_base64, validate=True)
    except Exception as error:
        raise HTTPException(status_code=400, detail="图片数据无法读取") from error
    try:
        return add_layer(scene_id, png_bytes, body.name, depth=body.depth)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到场景") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.patch("/api/scenes/{scene_id}/layers/{layer_id}")
def patch_layer(scene_id: str, layer_id: str, body: UpdateLayerRequest) -> dict:
    try:
        return update_layer(
            scene_id,
            layer_id,
            x=body.x,
            y=body.y,
            scale=body.scale,
            background=body.background,
        )
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到场景") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.delete("/api/scenes/{scene_id}/layers/{layer_id}")
def remove_layer(scene_id: str, layer_id: str) -> dict:
    try:
        return delete_layer(scene_id, layer_id)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到场景") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.post("/api/scenes/{scene_id}/layers/merge")
def post_merge(scene_id: str, body: MergeRequest) -> dict:
    try:
        return merge_layers(scene_id, body.ids[0], body.ids[1], depth=body.depth)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到场景") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/api/scenes/{scene_id}/files/{filename}")
def get_scene_file(scene_id: str, filename: str) -> FileResponse:
    try:
        path = layer_file(scene_id, filename)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到图层文件") from error
    return FileResponse(path)


@app.post("/api/solve")
def post_solve(body: SolveRequest) -> dict:
    try:
        scene = apply_depths(load_scene(body.scene), body.depths)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到场景") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return solve(scene, body.stroke)


def _graph(scene_id: str, depths: dict[str, int] | None) -> dict:
    try:
        scene = apply_depths(load_scene(scene_id), depths)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到场景") from error
    except (KeyError, TypeError, ValueError) as error:
        raise HTTPException(status_code=400, detail=str(error) or "场景清单无法读取") from error
    return build_scene_graph(scene).to_dict()


@app.post("/api/scenes/{scene_id}/graph")
def post_graph(scene_id: str, body: GraphRequest | None = None) -> dict:
    return _graph(scene_id, body.depths if body else None)


@app.post("/api/scenes/{scene_id}/graph/export", response_model=None)
def post_graph_export(scene_id: str, body: GraphExportRequest) -> dict | Response:
    try:
        scene = apply_depths(load_scene(scene_id), body.depths)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到场景") from error
    except (KeyError, TypeError, ValueError) as error:
        raise HTTPException(status_code=400, detail=str(error) or "场景清单无法读取") from error

    scope_tag = body.scope
    depth_tag = "-with-depth" if body.include_depth_levels else ""
    if body.format == "matrix":
        payload = export_relation_matrix(
            scene,
            scope=body.scope,
            stroke=body.stroke,
            layer_ids=body.layer_ids,
            include_depth_levels=body.include_depth_levels,
        )
        payload["filename"] = f"{scene.id}-matrix-{payload['scope']}{depth_tag}.md"
        return payload

    if body.format == "triplets":
        payload = export_relation_triplets(
            scene,
            scope=body.scope,
            stroke=body.stroke,
            layer_ids=body.layer_ids,
            include_depth_levels=body.include_depth_levels,
        )
        payload["filename"] = f"{scene.id}-triplets-{payload['scope']}{depth_tag}.txt"
        return payload

    png_bytes = render_graph_overlay_png(
        scene,
        scope=body.scope,
        stroke=body.stroke,
        layer_ids=body.layer_ids,
        base_style=body.base_style,
        include_depth_levels=body.include_depth_levels,
        with_stroke=body.with_stroke,
    )
    stroke_tag = "-stroke" if (body.with_stroke and body.stroke and len(body.stroke) >= 2) else ""
    filename = f"{scene.id}-overlay-{body.base_style}-{scope_tag}{depth_tag}{stroke_tag}.png"
    encoded = quote(filename)
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


@app.patch("/api/scenes/{scene_id}/instances/{instance_id}")
def patch_instance(scene_id: str, instance_id: str, body: InstanceRequest) -> dict:
    fields = {name: getattr(body, name) for name in ("category", "metric_width", "metric_height") if name in body.model_fields_set}
    try:
        annotate_instance(scene_id, instance_id, **fields)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到场景") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return _graph(scene_id, body.depths)


@app.patch("/api/scenes/{scene_id}")
def patch_scene(scene_id: str, body: SceneMetaRequest) -> dict:
    fields = {
        key: getattr(body, key)
        for key in ("name", "meters_per_pixel")
        if key in body.model_fields_set
    }
    try:
        return update_scene_meta(scene_id, **fields)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到场景") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


class VlmSelectRequest(BaseModel):
    scene: str
    depths: dict[str, int] | None = None
    stroke: list[list[float]] = Field(min_length=0)
    user_intent: str = ""
    stroke_order: bool = False
    occlusion_text: bool = False
    scene_triplets: bool = False
    triplet_depth: bool = False
    scene_scope: Literal["global", "local"] = "global"
    scene_overlay: bool = False
    solid_mask: bool = False
    intent_rules: bool = False
    segment_annotation: bool = False
    annotation_signature: str | None = None
    prompt_override: str = ""
    seed: int | None = None
    max_candidates: int | None = Field(default=None, ge=1, le=256)
    base_url: str | None = None

    @field_validator("depths")
    @classmethod
    def depths_are_positive(cls, value: dict[str, int] | None) -> dict[str, int] | None:
        return _check_depths(value)

    @field_validator("stroke")
    @classmethod
    def stroke_points(cls, value: list[list[float]]) -> list[list[float]]:
        for point in value:
            if len(point) != 2 or not all(math.isfinite(item) for item in point):
                raise ValueError("笔触点必须是有限的二维坐标")
        return value


def _vlm_conditions(body: VlmSelectRequest) -> SelectConditions:
    return SelectConditions(
        user_intent=body.user_intent,
        stroke_order=body.stroke_order,
        occlusion_text=body.occlusion_text,
        scene_triplets=body.scene_triplets,
        triplet_depth=body.triplet_depth,
        scene_scope=body.scene_scope,
        scene_overlay=body.scene_overlay,
        solid_mask=body.solid_mask,
        intent_rules=body.intent_rules,
        segment_annotation=body.segment_annotation,
        prompt_override=body.prompt_override,
    )


@app.get("/api/vlm/status")
async def get_vlm_status() -> dict:
    error = None
    models: list[str] = []
    try:
        models = await asyncio.wait_for(list_models(), timeout=3)
    except Exception as exc:  # noqa: BLE001 — status must answer even when vLLM is down
        error = str(exc)
    configured_model = vlm_config.model_name()
    return {
        "configured": True,
        "reachable": error is None and bool(models or configured_model),
        "error": error,
        "provider": "transformers",
        "base_url": vlm_config.model_path(),
        "model": configured_model or (models[0] if models else ""),
        "loaded": model_is_loaded(),
        "available_models": models,
        "api_key_configured": bool(vlm_config.api_key()),
        "allow_client_base_url": vlm_config.allow_client_base_url(),
        "conditions": list(CONDITION_FIELDS),
        "presets": [
            {"id": key, "name": item["name"], "description": item["description"], "flags": item["flags"]}
            for key, item in PRESETS.items()
        ],
        "defaults": {
            "temperature": vlm_config.temperature(),
            "top_p": vlm_config.top_p(),
            "top_k": vlm_config.top_k(),
            "max_tokens": vlm_config.max_tokens(),
            "max_candidates": vlm_config.max_candidates(),
            "max_images_per_request": vlm_config.max_images(),
            "scene_scope": "global",
        },
    }


@app.post("/api/vlm/preview")
async def post_vlm_preview(body: VlmSelectRequest) -> dict:
    try:
        return await preview_prompt(
            body.scene,
            body.depths,
            body.stroke,
            _vlm_conditions(body),
            seed=body.seed,
            max_candidates=body.max_candidates,
            annotation_signature=body.annotation_signature,
        )
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到场景") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


class SegmentAnnotationRequest(BaseModel):
    scene: str
    depths: dict[str, int] | None = None
    stroke: list[list[float]] = Field(min_length=0)
    signature: str = ""
    format: Literal["png", "json"] = "png"

    @field_validator("depths")
    @classmethod
    def depths_are_positive(cls, value: dict[str, int] | None) -> dict[str, int] | None:
        return _check_depths(value)

    @field_validator("stroke")
    @classmethod
    def stroke_points(cls, value: list[list[float]]) -> list[list[float]]:
        for point in value:
            if len(point) != 2 or not all(math.isfinite(item) for item in point):
                raise ValueError("笔触点必须是有限的二维坐标")
        return value


@app.post("/api/vlm/segment-annotation", response_model=None)
async def post_segment_annotation(body: SegmentAnnotationRequest) -> dict | Response:
    try:
        payload = await asyncio.to_thread(
            build_segment_annotation, body.scene, body.depths, body.stroke, body.signature
        )
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到场景") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if body.format == "json":
        return {
            "text": payload["text"],
            "segments": payload["segments"],
            "width": payload["width"],
            "height": payload["height"],
            "png_base64": base64.b64encode(payload["png"]).decode("ascii"),
        }
    return Response(
        content=payload["png"],
        media_type="image/png",
        headers={"Content-Disposition": "attachment; filename=segment-annotation.png"},
    )


@app.post("/api/vlm/select")
async def post_vlm_select(body: VlmSelectRequest, request: Request) -> dict:
    if body.base_url is not None and not vlm_config.allow_client_base_url():
        raise HTTPException(status_code=400, detail="不允许从客户端修改模型服务地址。")
    task = asyncio.create_task(
        select_best(
            body.scene,
            body.depths,
            body.stroke,
            _vlm_conditions(body),
            seed=body.seed,
            max_candidates=body.max_candidates,
            annotation_signature=body.annotation_signature,
        )
    )
    while not task.done():
        if await request.is_disconnected():
            task.cancel()
            raise HTTPException(status_code=400, detail="选优已取消。")
        await asyncio.wait({task}, timeout=0.25)
    try:
        return task.result()
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到场景") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except VlmUpstreamError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error


@app.get("/api/vlm/runs/{run_id}/images/{index}")
def get_vlm_image(run_id: str, index: int) -> Response:
    payload = debug_store.get(run_id, index)
    if payload is None:
        raise HTTPException(status_code=404, detail="调试图像不存在或已过期。")
    return Response(content=payload, media_type="image/png", headers={"Cache-Control": "private, max-age=600"})


@app.delete("/api/scenes/{scene_id}")
def remove_scene(scene_id: str) -> dict[str, str]:
    try:
        return delete_scene(scene_id)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="找不到场景") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
