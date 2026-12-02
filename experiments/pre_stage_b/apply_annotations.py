"""Apply user Gold annotations and active stroke flags to Pre-Stage B manifest."""

from __future__ import annotations

import json
from pathlib import Path

OUTPUT_ROOT = Path(r"C:\Users\78324\Desktop\experiments\pre_stage_b")

ANNOTATIONS = {
    "stroke_01": {
        "active": True,
        "intent_free_gold": ["C15", "C16"],
        "intent_guided_prompt": "我想画一条从上到下交替缠绕在吊灯线上的彩带",
        "intent_guided_gold": ["C15", "C16"],
    },
    "stroke_02": {
        "active": True,
        "intent_free_gold": ["C20", "C18", "C14"],
        "intent_guided_prompt": "我想画一条从沙发背后绕过，再在棕色桌腿缠绕的丝巾",
        "intent_guided_gold": ["C20", "C18"],
    },
    "stroke_03": {
        "active": True,
        "intent_free_gold": ["C05", "C08", "C15", "C18", "C21", "C22", "C23", "C27", "C30", "C31", "C32"],
        "intent_guided_prompt": "我想画一条挂在衣架上的围巾",
        "intent_guided_gold": ["C05", "C08", "C15", "C18", "C21", "C22", "C23", "C27", "C30", "C31", "C32"],
    },
    "stroke_04": {
        "active": False,
        "intent_free_gold": [],
        "intent_guided_prompt": "",
        "intent_guided_gold": [],
    },
}


def main() -> None:
    manifest_path = OUTPUT_ROOT / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for st in manifest["strokes"]:
        sid = st["stroke_id"]
        cfg = ANNOTATIONS.get(sid)
        if not cfg:
            continue
        st["active"] = cfg["active"]
        st["annotations"]["intent_free_gold"] = cfg["intent_free_gold"]
        st["annotations"]["intent_guided_prompt"] = cfg["intent_guided_prompt"]
        st["annotations"]["intent_guided_gold"] = cfg["intent_guided_gold"]
        print(
            f"{sid}: active={st['active']} | N={st['num_candidates']} | "
            f"free_gold={len(cfg['intent_free_gold'])} | guided_gold={len(cfg['intent_guided_gold'])}"
        )
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Updated {manifest_path}")


if __name__ == "__main__":
    main()
