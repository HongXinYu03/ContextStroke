"""Scene directory helpers."""

from __future__ import annotations

from pathlib import Path
import re

SAFE_NAME = re.compile(r"[A-Za-z0-9._-]+")
SCENE_FORMAT = "contextstroke-scene-v1"
MAX_IMPORT_BYTES = 64 * 1024 * 1024

_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_FORBIDDEN_SCENE_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def is_safe_scene_id(scene_id: str) -> bool:
    """Allow safe cross-platform folder names (including Unicode/CJK) without path traversal."""
    if not scene_id or len(scene_id) > 64:
        return False
    if scene_id in {".", ".."} or scene_id.startswith(".") or scene_id.endswith((".", " ")):
        return False
    if _FORBIDDEN_SCENE_CHARS.search(scene_id):
        return False
    if scene_id.split(".")[0].upper() in _WINDOWS_RESERVED:
        return False
    return True


def scenes_root() -> Path:
    # algorithm/scene/paths.py -> backend/scenes
    return Path(__file__).resolve().parents[3] / "scenes"
