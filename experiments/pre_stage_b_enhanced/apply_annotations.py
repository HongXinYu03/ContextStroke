"""Apply semantic intent prompts, Gold annotations, and active flags to Pre-Stage B Enhanced manifest."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from config import DEFAULT_OUTPUT_DIR
from prepare_enhanced import write_overview_html

# Default annotations aligned with original Pre-Stage B for apples-to-apples comparison.
DEFAULT_ANNOTATIONS: dict[str, dict] = {
    "stroke_01": {
        "active": True,
        "semantic_category": "细结构交替缠绕",
        "intent_free_gold": ["C15", "C16"],
        "intent_guided_prompt": "我想画一条从上到下交替缠绕在吊灯线上的彩带",
        "intent_guided_gold": ["C15", "C16"],
    },
    "stroke_02": {
        "active": True,
        "semantic_category": "多层跨越与镂空缠绕",
        "intent_free_gold": ["C20", "C18", "C14"],
        "intent_guided_prompt": "我想画一条从沙发背后绕过，再在棕色桌腿缠绕的丝巾",
        "intent_guided_gold": ["C20", "C18"],
    },
    "stroke_03": {
        "active": True,
        "semantic_category": "悬挂语义",
        "intent_free_gold": [
            "C05", "C08", "C15", "C18", "C21", "C22",
            "C23", "C27", "C30", "C31", "C32",
        ],
        "intent_guided_prompt": "我想画一条挂在衣架上的围巾",
        "intent_guided_gold": [
            "C05", "C08", "C15", "C18", "C21", "C22",
            "C23", "C27", "C30", "C31", "C32",
        ],
    },
    "stroke_04": {
        "active": False,
        "semantic_category": "",
        "intent_free_gold": [],
        "intent_guided_prompt": "",
        "intent_guided_gold": [],
    },
}


def apply_annotations(
    output_root: Path,
    annotations_map: dict[str, dict] | None = None,
) -> dict:
    manifest_path = output_root / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    merged = dict(DEFAULT_ANNOTATIONS)
    if annotations_map:
        for sid, cfg in annotations_map.items():
            base = dict(merged.get(sid, {}))
            base.update(cfg)
            merged[sid] = base

    for st in manifest["strokes"]:
        sid = st["stroke_id"]
        cfg = merged.get(sid)
        if not cfg:
            continue
        if "active" in cfg:
            st["active"] = bool(cfg["active"])
        ann = st.setdefault("annotations", {})
        for key in (
            "intent_free_gold",
            "intent_guided_prompt",
            "intent_guided_gold",
            "semantic_category",
        ):
            if key in cfg:
                ann[key] = cfg[key]
        print(
            f"{sid}: active={st.get('active', True)} | N={st['num_candidates']} | "
            f"guided_gold={len(ann.get('intent_guided_gold') or [])} | "
            f"free_gold={len(ann.get('intent_free_gold') or [])}"
        )

    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    write_overview_html(manifest, output_root)
    print(f"Updated {manifest_path} & refreshed {output_root / 'overview.html'}")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply Gold & semantic intent annotations.")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument(
        "--annotations-file",
        type=Path,
        default=None,
        help="Optional JSON file mapping stroke_id -> {active, intent_guided_prompt, intent_guided_gold, intent_free_gold}",
    )
    args = parser.parse_args()
    custom = (
        json.loads(args.annotations_file.read_text(encoding="utf-8"))
        if args.annotations_file
        else None
    )
    apply_annotations(args.output_dir, custom)


if __name__ == "__main__":
    main()

