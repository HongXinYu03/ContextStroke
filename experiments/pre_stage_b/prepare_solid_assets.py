"""Incrementally generate solid-color mask assets inside an existing Pre-Stage B directory.

Preserves ALL existing S-a / S-b / S-c runs, original candidates/, grids/, and
manifest.json candidate ordering, perm_1/perm_2 mappings, and Gold annotations.

Only adds:
  - solid_layers/<layer_id>.png & palette.json
  - strokes/<sid>/mask_clean.png & mask_stroke_6px.png
  - strokes/<sid>/candidates_mask/C01..CN.png
  - strokes/<sid>/grids_mask/perm_{1,2}/grid_page_*.png
  - manifest.json top-level key `color_legend_shuffled`
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[2]
ENHANCED_DIR = REPO_ROOT / "experiments" / "pre_stage_b_enhanced"
PRE_STAGE_A_DIR = REPO_ROOT / "experiments" / "pre_stage_a"
BACKEND_DIR = REPO_ROOT / "backend"

for p in (str(BACKEND_DIR), str(PRE_STAGE_A_DIR), str(ENHANCED_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from contextstroke.algorithm.scene import Scene, apply_depths, load_scene  # noqa: E402
from contextstroke.algorithm.solve import solve  # noqa: E402
from prepare_cases import draw_solid_polyline, flatten_candidate_points  # noqa: E402
from prepare_enhanced import (  # noqa: E402
    PER_PAGE,
    build_contact_sheet,
    parse_stroke_payload,
    render_occlude,
)
from solid_mask import (  # noqa: E402
    MASK_BG_RGB,
    STROKE_RGB,
    load_solid_mask_canvases,
)

SCENES_ROOT = BACKEND_DIR / "scenes"
DEFAULT_PRE_B_DIR = Path(
    os.environ.get("CONTEXTSTROKE_PRE_B_DIR", "/Users/heric/workspace/experiments/pre_stage_b")
)


def prepare_solid_assets(
    output_root: Path,
    *,
    scenes_root: Path = SCENES_ROOT,
    include_inactive: bool = False,
    force: bool = False,
) -> dict:
    manifest_path = output_root / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing manifest.json in {output_root}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    scene_id = manifest.get("scene_id", "living_room")
    line_width = int(manifest.get("line_width", 6))
    base_scene = load_scene(scene_id, scenes_root)
    scene_dir = scenes_root / scene_id
    solid_layers_dir = output_root / "solid_layers"

    mask_cache: dict[
        tuple[tuple[str, int], ...],
        tuple[Scene, dict[int, Image.Image], tuple[int, int, int, int], list[dict]],
    ] = {}
    color_legend_shuffled: list[dict] = list(manifest.get("color_legend_shuffled") or [])

    for st in manifest["strokes"]:
        if not include_inactive and not st.get("active", True):
            continue
        sid = st["stroke_id"]
        sdir = output_root / "strokes" / sid
        src_json = sdir / "source_stroke.json"
        if not src_json.is_file():
            raise FileNotFoundError(f"Missing {src_json}")

        cand_mask_dir = sdir / "candidates_mask"
        if (
            not force
            and (sdir / "mask_stroke_6px.png").is_file()
            and cand_mask_dir.is_dir()
            and len(list(cand_mask_dir.glob("C*.png"))) == len(st.get("candidates", []))
            and all((sdir / "grids_mask" / pname).is_dir() for pname in st.get("permutations", {}))
        ):
            print(f"{sid}: preserved existing solid-mask assets ({len(st['candidates'])} candidates)")
            continue

        raw_data = json.loads(src_json.read_text(encoding="utf-8"))
        stroke_pts, depths, _ = parse_stroke_payload(raw_data)
        depth_sig = tuple(sorted((k, int(v)) for k, v in depths.items()))

        if depth_sig not in mask_cache:
            scene = apply_depths(base_scene, depths)
            mask_canvases, crop_box, legend = load_solid_mask_canvases(
                scene,
                scene_dir,
                save_cutouts_dir=solid_layers_dir if not color_legend_shuffled else None,
            )
            mask_cache[depth_sig] = (scene, mask_canvases, crop_box, legend)
            if not color_legend_shuffled:
                color_legend_shuffled = legend

        scene, mask_canvases, crop_box, _ = mask_cache[depth_sig]
        solved = solve(scene, stroke_pts)
        tracks = solved["tracks"]
        by_id = {str(t["id"]): t for t in tracks}
        by_summary = {t["summary"]: t for t in tracks}

        # Render solid-mask clean + 6px unoccluded stroke reference
        mask_clean_full = Image.new("RGBA", (scene.width, scene.height), (*MASK_BG_RGB, 255))
        for d in sorted(mask_canvases.keys(), reverse=True):
            mask_clean_full.alpha_composite(mask_canvases[d])
        mask_clean_full.crop(crop_box).convert("RGB").save(sdir / "mask_clean.png")

        ref_pts = [(p.x, p.y) for p in flatten_candidate_points(tracks[0])]
        mask_stroke_full = mask_clean_full.copy()
        draw_solid_polyline(mask_stroke_full, ref_pts, (*STROKE_RGB, 255), line_width)
        mask_stroke_full.crop(crop_box).convert("RGB").save(sdir / "mask_stroke_6px.png")

        cand_mask_dir = sdir / "candidates_mask"
        cand_mask_dir.mkdir(parents=True, exist_ok=True)

        # Match every manifest candidate strictly 1-to-1 by track_id -> summary fallback
        for cand in st["candidates"]:
            cid = cand["cand_id"]
            tid = str(cand["track_id"])
            track = by_id.get(tid)
            if track is None or track.get("summary") != cand.get("summary"):
                track = by_summary.get(cand["summary"], track)
            if track is None:
                raise RuntimeError(f"Could not match {sid}/{cid} (track_id={tid}) in solve() output")
            occ_mask = render_occlude(
                scene, mask_canvases, crop_box, track, lw=line_width, bg_rgb=MASK_BG_RGB
            )
            occ_mask.save(cand_mask_dir / f"{cid}.png")

        # Build 2x3 contact sheets matching existing perm_1 / perm_2 order verbatim
        for perm_name, perm in st["permutations"].items():
            shuffled: list[str] = perm["order"]
            pdir_mask = sdir / "grids_mask" / perm_name
            pdir_mask.mkdir(parents=True, exist_ok=True)
            for page_idx in range(0, len(shuffled), PER_PAGE):
                chunk = shuffled[page_idx : page_idx + PER_PAGE]
                page_no = page_idx // PER_PAGE + 1
                grid_name = f"grid_page_{page_no}.png"
                items_mask = [
                    (f"#{page_idx + j + 1}", cand_mask_dir / f"{cid}.png")
                    for j, cid in enumerate(chunk)
                ]
                build_contact_sheet(items_mask, pdir_mask / grid_name)

        print(
            f"{sid}: rendered mask_stroke_6px + {len(st['candidates'])} solid-mask candidates "
            f"+ {len(st['permutations'])} perm grid sets"
        )

    manifest["color_legend_shuffled"] = color_legend_shuffled
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\nUpdated {manifest_path} with color_legend_shuffled ({len(color_legend_shuffled)} layers)")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Incrementally render solid-color mask assets into existing Pre-Stage B directory."
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_PRE_B_DIR)
    parser.add_argument("--include-inactive", action="store_true")
    args = parser.parse_args()
    prepare_solid_assets(args.output_dir, include_inactive=args.include_inactive)


if __name__ == "__main__":
    main()
