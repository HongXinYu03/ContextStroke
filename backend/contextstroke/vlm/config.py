"""Environment settings for the local OpenAI-compatible VLM."""

from __future__ import annotations

import os
from pathlib import Path


def _load_dotenv() -> None:
    path = Path(__file__).resolve().parents[2] / ".env"
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()


def _text(name: str, default: str) -> str:
    return os.environ.get(name, default).strip()


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def base_url() -> str:
    return _text("VLM_BASE_URL", "")


def api_key() -> str:
    return _text("VLM_API_KEY", "")


def model_name() -> str:
    return _text("VLM_MODEL", "")


def model_path() -> str:
    return _text("VLM_MODEL_PATH", "/home/ubuntu/workspace/HXY/modelscope/models/Qwen3-VL-8B")


def max_pixels() -> int:
    return _int("VLM_MAX_PIXELS", 786432)


def timeout_sec() -> float:
    return _float("VLM_TIMEOUT_SEC", 120)


def connect_timeout_sec() -> float:
    return _float("VLM_CONNECT_TIMEOUT_SEC", 10)


def max_retries() -> int:
    return _int("VLM_MAX_RETRIES", 2)


def temperature() -> float:
    return _float("VLM_TEMPERATURE", 0.1)


def top_p() -> float:
    return _float("VLM_TOP_P", 1.0)


def top_k() -> int:
    return _int("VLM_TOP_K", 20)


def max_tokens() -> int:
    return _int("VLM_MAX_TOKENS", 1536)


def grid_cell_width() -> int:
    return _int("VLM_GRID_CELL_WIDTH", 640)


def grid_cell_height() -> int:
    return _int("VLM_GRID_CELL_HEIGHT", 426)


def ref_max_side() -> int:
    return _int("VLM_REF_MAX_SIDE", 1280)


def max_images() -> int:
    return _int("VLM_MAX_IMAGES_PER_REQUEST", 10)


def max_candidates() -> int:
    return _int("VLM_MAX_CANDIDATES", 36)


def allow_client_base_url() -> bool:
    return _text("VLM_ALLOW_CLIENT_BASE_URL", "0") == "1"


def stroke_px() -> int:
    """Line width in the image the model actually receives."""
    return 6
