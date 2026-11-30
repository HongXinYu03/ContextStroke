"""Add, update, delete, merge layers and sync depths."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import math
import shutil
import uuid

from PIL import Image

from . import paths
from .model import InstanceNote
from .store import load_manifest, load_scene, save_manifest, scene_manifest
from .util import (
    MAX_METERS_PER_PIXEL,
    composite_at,
    display_name,
    file_unused,
    instance_note_to_dict,
    next_depth,
    pin_background_manifest,
    read_category,
    read_instance_notes,
    read_metric,
    read_scale,
    scene_folder_name,
    unique_token,
)


def add_layer(
    scene_id: str,
    png_bytes: bytes,
    name: str,
    *,
    depth: int | None = None,
    root: Path | None = None,
) -> dict:
    """Save a PNG into the scene. Depth defaults to one past the current maximum."""
    folder, data = load_manifest(scene_id, root)
    if len(png_bytes) > 8 * 1024 * 1024:
        raise ValueError("图片不能超过 8MB")
    try:
        image = Image.open(BytesIO(png_bytes)).convert("RGBA")
    except Exception as error:
        raise ValueError("无法读取这张图片") from error
    if image.width == 0 or image.height == 0 or image.getextrema()[3][1] == 0:
        raise ValueError("图片里没有不透明的像素")
    layers = data["layers"]
    used = {str(item["id"]) for item in layers} | {Path(str(item["file"])).stem for item in layers}
    layer_id = unique_token(used, Path(name).stem)
    filename = f"{layer_id}.png"
    image.save(folder / filename)
    stored_depth = int(depth) if depth is not None else next_depth(layers)
    if stored_depth < 1:
        raise ValueError("深度必须是正整数")
    layers.append(
        {
            "id": layer_id,
            "name": display_name(Path(name).stem),
            "file": filename,
            "x": 0,
            "y": 0,
            "scale": 1.0,
            "background": False,
            "depth": stored_depth,
        }
    )
    data.pop("generator", None)
    pin_background_manifest(data)
    save_manifest(folder, data)
    return scene_manifest(scene_id, root)


def update_layer(
    scene_id: str,
    layer_id: str,
    *,
    x: int | None = None,
    y: int | None = None,
    scale: float | None = None,
    background: bool | None = None,
    root: Path | None = None,
) -> dict:
    """Move, scale, or mark a layer as the scene background."""
    folder, data = load_manifest(scene_id, root)
    target = next((item for item in data["layers"] if str(item["id"]) == layer_id), None)
    if target is None:
        raise ValueError("找不到要更新的图层")
    if x is not None:
        target["x"] = int(x)
    if y is not None:
        target["y"] = int(y)
    if scale is not None:
        if not math.isfinite(scale) or scale < 0.05 or scale > 20:
            raise ValueError("缩放必须在 0.05 到 20 之间")
        target["scale"] = round(float(scale), 4)
    if background is True:
        for item in data["layers"]:
            item["background"] = str(item["id"]) == layer_id
        target["x"] = int(target.get("x", 0)) if x is None else int(x)
        target["y"] = int(target.get("y", 0)) if y is None else int(y)
        path = folder / str(target["file"])
        with Image.open(path) as image:
            data["width"] = max(int(data["width"]), image.width)
            data["height"] = max(int(data["height"]), image.height)
        if x is None:
            target["x"] = 0
        if y is None:
            target["y"] = 0
        if scale is None and "scale" not in target:
            target["scale"] = 1.0
    elif background is False:
        target["background"] = False
    data.pop("generator", None)
    pin_background_manifest(data)
    save_manifest(folder, data)
    return scene_manifest(scene_id, root)


def delete_layer(scene_id: str, layer_id: str, root: Path | None = None) -> dict:
    folder, data = load_manifest(scene_id, root)
    layers = data["layers"]
    removed = [item for item in layers if str(item["id"]) == layer_id]
    if not removed:
        raise ValueError("找不到要删除的图层")
    data["layers"] = [item for item in layers if str(item["id"]) != layer_id]
    data.pop("generator", None)
    pin_background_manifest(data)
    save_manifest(folder, data)
    for item in removed:
        filename = str(item["file"])
        if file_unused(data["layers"], filename):
            target = folder / filename
            if target.is_file() and paths.SAFE_NAME.fullmatch(filename):
                target.unlink()
    return scene_manifest(scene_id, root)


def merge_layers(
    scene_id: str,
    left_id: str,
    right_id: str,
    *,
    depth: int | None = None,
    root: Path | None = None,
) -> dict:
    """Union the two alpha masks. The result keeps the nearer depth, then both sources go."""
    if left_id == right_id:
        raise ValueError("请选择两个不同的图层")
    folder, data = load_manifest(scene_id, root)
    layers = data["layers"]
    by_id = {str(item["id"]): item for item in layers}
    if left_id not in by_id or right_id not in by_id:
        raise ValueError("找不到要合并的图层")
    left = by_id[left_id]
    right = by_id[right_id]
    width = int(data["width"])
    height = int(data["height"])
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    if bool(left.get("background")) or bool(right.get("background")):
        raise ValueError("背景图层不能合并")
    nearer_first = sorted((left, right), key=lambda item: int(item["depth"]), reverse=True)
    for item in nearer_first:
        with Image.open(folder / str(item["file"])) as opened:
            sprite = opened.convert("RGBA")
        scale = read_scale(item)
        if abs(scale - 1.0) > 1e-6:
            width_px = max(1, int(round(sprite.width * scale)))
            height_px = max(1, int(round(sprite.height * scale)))
            sprite = sprite.resize((width_px, height_px), Image.Resampling.BILINEAR)
        composite_at(canvas, sprite, int(item["x"]), int(item["y"]))
    stored_depth = int(depth) if depth is not None else min(int(left["depth"]), int(right["depth"]))
    if stored_depth < 1:
        raise ValueError("深度必须是正整数")
    used = {str(item["id"]) for item in layers} | {Path(str(item["file"])).stem for item in layers}
    layer_id = unique_token(used, "merged")
    filename = f"{layer_id}.png"
    canvas.save(folder / filename)
    data["layers"] = [item for item in layers if str(item["id"]) not in {left_id, right_id}]
    data["layers"].append(
        {
            "id": layer_id,
            "name": display_name(f"{left['name']}与{right['name']}"),
            "file": filename,
            "x": 0,
            "y": 0,
            "scale": 1.0,
            "background": False,
            "depth": stored_depth,
        }
    )
    data.pop("generator", None)
    pin_background_manifest(data)
    save_manifest(folder, data)
    for item in (left, right):
        filename_old = str(item["file"])
        if file_unused(data["layers"], filename_old) and paths.SAFE_NAME.fullmatch(filename_old):
            target = folder / filename_old
            if target.is_file():
                target.unlink()
    return scene_manifest(scene_id, root)


def sync_depths(scene_id: str, depths: dict[str, int], root: Path | None = None) -> dict:
    """Write the caller's depth order into the scene manifest."""
    folder, data = load_manifest(scene_id, root)
    known = {str(item["id"]) for item in data["layers"]}
    unknown = [layer_id for layer_id in depths if layer_id not in known]
    if unknown:
        raise ValueError(f"找不到图层：{unknown[0]}")
    for item in data["layers"]:
        layer_id = str(item["id"])
        if layer_id not in depths:
            continue
        depth = int(depths[layer_id])
        if depth < 1:
            raise ValueError(f"{item.get('name', layer_id)} 的深度必须是正整数")
        item["depth"] = depth
    data.pop("generator", None)
    pin_background_manifest(data)
    save_manifest(folder, data)
    return scene_manifest(scene_id, root)


UNSET = object()


def annotate_instance(
    scene_id: str,
    instance_id: str,
    *,
    category=UNSET,
    metric_width=UNSET,
    metric_height=UNSET,
    root: Path | None = None,
) -> None:
    """Write category / metric size for one detected object instance.

    Pass ``None`` to clear a field; leave it ``UNSET`` to keep it. The note is
    tied to the instance by a layer-local seed pixel inside it.
    """
    from ..graph.instances import detect_instances, match_notes, seed_for

    layer_id, _, _ = instance_id.rpartition(":")
    if not layer_id:
        raise ValueError("实例编号无效")
    folder, data = load_manifest(scene_id, root)
    scene = load_scene(scene_id, root)
    layer = next((item for item in scene.layers if item.id == layer_id), None)
    target = next((item for item in data["layers"] if str(item["id"]) == layer_id), None)
    if layer is None or target is None:
        raise ValueError("找不到实例所在的图层")
    if layer.background:
        raise ValueError("背景图层没有实例")
    instances = detect_instances(layer)
    instance = next((item for item in instances if item.id == instance_id), None)
    if instance is None:
        raise ValueError("找不到这个实例")

    notes = list(read_instance_notes(target))
    matched, _ = match_notes(instances, notes)
    existing = matched.get(instance_id)
    index = notes.index(existing) if existing is not None else None
    base = existing or InstanceNote(seed=seed_for(instance))

    def pick(value, current, reader, label):
        if value is UNSET:
            return current
        if value is None:
            return None
        parsed = reader(value)
        if parsed is None:
            raise ValueError(label)
        return parsed

    if isinstance(category, str) and not category.strip():
        category = None
    updated = InstanceNote(
        seed=base.seed,
        category=pick(category, base.category, read_category, "类别无效"),
        metric_width=pick(metric_width, base.metric_width, read_metric, "宽度必须在 0 到 1000 米之间"),
        metric_height=pick(metric_height, base.metric_height, read_metric, "高度必须在 0 到 1000 米之间"),
    )
    empty = updated.category is None and updated.metric_width is None and updated.metric_height is None
    if index is None:
        if not empty:
            notes.append(updated)
    elif empty:
        notes.pop(index)
    else:
        notes[index] = updated
    if notes:
        target["instances"] = [instance_note_to_dict(note) for note in notes]
    else:
        target.pop("instances", None)
    save_manifest(folder, data)


def rename_scene(scene_id: str, name: str, *, root: Path | None = None) -> dict:
    """Rename a scene and its backing folder on disk."""
    folder, data = load_manifest(scene_id, root)
    cleaned = " ".join(str(name).split()).strip()[:40].strip()
    if not cleaned:
        raise ValueError("场景名称不能为空")
    new_id = scene_folder_name(cleaned)
    base_root = folder.parent
    target = base_root / new_id
    if target.resolve().parent != base_root.resolve():
        raise ValueError("场景名称无效")

    if new_id != scene_id:
        same_dir = target.exists() and target.resolve() == folder.resolve()
        if target.exists() and not same_dir:
            raise ValueError(f"已存在同名场景：{new_id}")
        try:
            if same_dir:
                temp_folder = base_root / f".rename-{uuid.uuid4().hex}"
                folder.rename(temp_folder)
                temp_folder.rename(target)
            else:
                folder.rename(target)
        except OSError as error:
            raise ValueError("无法重命名场景文件夹，请确认文件未被其他程序占用") from error
        folder = target

    data["id"] = new_id
    data["name"] = cleaned
    data.pop("generator", None)
    save_manifest(folder, data)
    return scene_manifest(new_id, root)


def delete_scene(scene_id: str, *, root: Path | None = None) -> dict[str, str]:
    """Delete a scene folder and all of its layer files from disk."""
    folder, _ = load_manifest(scene_id, root)
    try:
        shutil.rmtree(folder)
    except OSError as error:
        raise ValueError("无法删除场景文件夹，请确认文件未被其他程序占用") from error
    return {"deleted": scene_id}


def update_scene_meta(
    scene_id: str,
    *,
    name=UNSET,
    meters_per_pixel=UNSET,
    root: Path | None = None,
) -> dict:
    """Scene-level metadata. ``meters_per_pixel=None`` clears the manual scale."""
    folder, data = load_manifest(scene_id, root)
    if meters_per_pixel is not UNSET:
        if meters_per_pixel is None:
            data.pop("meters_per_pixel", None)
        else:
            parsed = read_metric(meters_per_pixel, limit=MAX_METERS_PER_PIXEL)
            if parsed is None:
                raise ValueError("米 / 像素必须在 0 到 10 之间")
            data["meters_per_pixel"] = parsed
        save_manifest(folder, data)
    if name is not UNSET:
        if name is None:
            raise ValueError("场景名称不能为空")
        return rename_scene(scene_id, str(name), root=root)
    return scene_manifest(scene_id, root)
