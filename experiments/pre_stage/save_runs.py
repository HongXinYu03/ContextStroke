"""Persist a batch of VLM responses into runs/<model>/<condition>/<case_id>/ and refresh report."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from build_web import build_web
from evaluate import OUTPUT_ROOT, extract_json_from_text
from prompts import build_prompt

MODEL_NAME = "gemini_web_auto"


def prompt_mode_for_condition(condition: str) -> str:
    if condition.startswith("clean_occlude"):
        return "clean_occlude"
    if condition.startswith("ghost"):
        return "ghost"
    if condition.startswith("stroke"):
        return "stroke"
    return "occlude"


def save_batch(batch_json_path: Path) -> None:
    batch = json.loads(batch_json_path.read_text(encoding="utf-8"))
    condition = batch["condition"]
    model = batch.get("model") or MODEL_NAME
    mode_label = batch.get("gemini_mode_observed", "auto")
    responses: dict[str, str] = batch["responses"]

    manifest = json.loads((OUTPUT_ROOT / "manifest.json").read_text(encoding="utf-8"))
    case_to_group = {c["case_id"]: c["stroke_group"] for c in manifest["cases"]}
    group_to_cases: dict[str, list[str]] = manifest["stroke_groups"]

    prompt_text = build_prompt(prompt_mode_for_condition(condition))
    now_iso = datetime.now(timezone.utc).isoformat()

    saved_count = 0
    for case_id, raw_text in responses.items():
        # For unoccluded stroke control, mirror each group representative to all siblings in that group.
        target_ids = (
            group_to_cases.get(case_to_group.get(case_id, ""), [case_id])
            if condition.startswith("stroke")
            else [case_id]
        )
        pred = extract_json_from_text(raw_text)
        for tid in target_ids:
            run_dir = OUTPUT_ROOT / "runs" / model / condition / tid
            run_dir.mkdir(parents=True, exist_ok=True)
            (run_dir / "prompt.txt").write_text(prompt_text, encoding="utf-8")
            (run_dir / "raw_response.txt").write_text(raw_text, encoding="utf-8")
            if pred is not None:
                (run_dir / "pred.json").write_text(
                    json.dumps(pred, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            elif (run_dir / "pred.json").exists():
                (run_dir / "pred.json").unlink()
            meta = {
                "model": model,
                "condition": condition,
                "case_id": tid,
                "source_case_id": case_id,
                "mirrored_from_group": tid != case_id,
                "gemini_mode_observed": mode_label,
                "json_parsed": pred is not None,
                "saved_at": now_iso,
            }
            (run_dir / "meta.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            saved_count += 1
            print(f"Saved {model}/{condition}/{tid} (json_parsed={pred is not None}, mirrored={tid != case_id})")

    print(f"Total saved in batch: {saved_count}")
    build_web()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("Usage: python save_runs.py <batch.json>")
    save_batch(Path(sys.argv[1]))
