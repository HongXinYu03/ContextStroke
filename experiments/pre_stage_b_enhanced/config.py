"""Cross-platform path, font, and Chrome CDP discovery utilities for Pre-Stage B Enhanced."""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path

from PIL import ImageFont

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
PRE_STAGE_A_ROOT = REPO_ROOT / "experiments" / "pre_stage_a"
SCENES_ROOT = BACKEND_ROOT / "scenes"

DEFAULT_EXP_ROOT = Path(os.environ.get("CONTEXTSTROKE_EXP_DIR", str(REPO_ROOT / "experiments_data")))
DEFAULT_INPUT_DIR = DEFAULT_EXP_ROOT / "selection_json"
DEFAULT_OUTPUT_DIR = DEFAULT_EXP_ROOT / "pre_stage_b_enhanced"


def ensure_import_paths() -> None:
    """Ensure backend and pre_stage_a modules are importable regardless of cwd."""
    for target in (str(BACKEND_ROOT), str(PRE_STAGE_A_ROOT)):
        if target not in sys.path:
            sys.path.insert(0, target)


def load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a crisp bold/CJK-capable font across macOS, Windows, and Linux."""
    candidates = [
        # macOS
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/Library/Fonts/Arial Bold.ttf",
        # Windows
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/simhei.ttf",
        # Linux
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def discover_browser_ws_url(explicit_url: str | None = None) -> str:
    """Discover Chrome CDP WebSocket URL across macOS, Windows, and Linux."""
    if explicit_url:
        if explicit_url.startswith("ws://") or explicit_url.startswith("wss://"):
            return explicit_url
        with urllib.request.urlopen(explicit_url.rstrip("/") + "/json/version", timeout=5) as resp:
            info = json.loads(resp.read().decode("utf-8"))
            return info["webSocketDebuggerUrl"]

    port_files: list[Path] = [
        # macOS Chrome / Chrome Canary / Chromium
        Path.home() / "Library" / "Application Support" / "Google" / "Chrome" / "DevToolsActivePort",
        Path.home() / "Library" / "Application Support" / "Google" / "Chrome Canary" / "DevToolsActivePort",
        Path.home() / "Library" / "Application Support" / "Chromium" / "DevToolsActivePort",
        # Linux
        Path.home() / ".config" / "google-chrome" / "DevToolsActivePort",
        Path.home() / ".config" / "chromium" / "DevToolsActivePort",
    ]
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        port_files.insert(0, Path(local_app) / "Google" / "Chrome" / "User Data" / "DevToolsActivePort")

    for active_port_file in port_files:
        if not active_port_file.is_file():
            continue
        lines = [
            line.strip()
            for line in active_port_file.read_text(encoding="utf-8", errors="ignore").splitlines()
            if line.strip()
        ]
        if len(lines) >= 2:
            return f"ws://127.0.0.1:{lines[0]}{lines[1]}"
        if len(lines) == 1:
            with urllib.request.urlopen(f"http://127.0.0.1:{lines[0]}/json/version", timeout=5) as resp:
                return json.loads(resp.read().decode("utf-8"))["webSocketDebuggerUrl"]

    with urllib.request.urlopen("http://127.0.0.1:9222/json/version", timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))["webSocketDebuggerUrl"]

