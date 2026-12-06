"""Zero-dependency Chrome CDP runner for Pre-Stage B (Full-Candidate Selection).

Reuses the pure-stdlib CDPClient from experiments/pre_stage/run_gemini_web_cdp.py.
Supports S-b (2x3 grids), S-c (2x3 grids + structured text), and S-a (2-round tournament
of independent 6px high-res images, staying <= 9 images per chat).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (
    str(REPO_ROOT / "experiments" / "pre_stage_a"),
    str(REPO_ROOT / "experiments" / "pre_stage"),
    str(REPO_ROOT / "experiments" / "pre_stage_b_enhanced"),
):
    if Path(_p).is_dir() and _p not in sys.path:
        sys.path.insert(0, _p)

from config import discover_browser_ws_url  # noqa: E402
from evaluate import extract_json_from_text  # noqa: E402
from run_gemini_web_cdp import (  # noqa: E402
    CDPClient,
    GEMINI_URL,
    fill_prompt_and_send,
    upload_images_via_cdp,
    wait_for_composer,
    wait_for_gemini_response,
)

from build_web_b import build_web  # noqa: E402
from evaluate_b import OUTPUT_ROOT, normalize_option  # noqa: E402
from prompts_b import build_selection_prompt, build_tournament_prelim_prompt  # noqa: E402

DEFAULT_MODEL = "gemini_web_auto"
DEFAULT_CONDITIONS = ["S-b", "S-c", "S-a", "S-d", "S-e"]
DEFAULT_INTENTS = ["intent_free", "intent_guided"]
DEFAULT_PERMS = ["perm_1", "perm_2"]
MASK_CONDITIONS = {"S-d", "S-e"}
TEXT_CONDITIONS = {"S-c", "S-e"}
MAX_GEMINI_IMAGES = 10


def run_single_chat(
    cdp: CDPClient,
    sid: str,
    image_paths: list[Path],
    prompt_text: str,
    delay_retry: float = 6.0,
) -> str:
    for attempt in range(1, 4):
        try:
            cdp.send("Page.navigate", {"url": GEMINI_URL}, session_id=sid)
            wait_for_composer(cdp, sid, timeout=30.0)
            time.sleep(1.5)
            upload_images_via_cdp(cdp, sid, image_paths)
            fill_prompt_and_send(cdp, sid, prompt_text)
            return wait_for_gemini_response(cdp, sid, timeout_sec=140.0)
        except (TimeoutError, RuntimeError) as err:
            print(f"    Attempt {attempt} failed: {err}")
            if attempt == 3:
                raise
            time.sleep(delay_retry)
    raise RuntimeError("Unreachable")


def plan_grid_task(
    output_root: Path,
    manifest: dict,
    st: dict,
    condition: str,
    intent_mode: str,
    perm_name: str,
) -> tuple[list[Path], str, dict[str, str]]:
    stroke_id = st["stroke_id"]
    sdir = output_root / "strokes" / stroke_id
    perm = st["permutations"][perm_name]
    opt_to_cand: dict[str, str] = perm["option_to_cand"]
    options = [f"#{i + 1}" for i in range(len(perm["order"]))]

    is_mask = condition in MASK_CONDITIONS
    ref_img = sdir / "stroke_6px.png"
    if is_mask:
        mask_ref_img = sdir / "mask_stroke_6px.png"
        grid_imgs = [sdir / "grids_mask" / perm_name / fname for fname in perm["grid_pages"]]
        images = [ref_img, mask_ref_img] + grid_imgs
    else:
        grid_imgs = [sdir / "grids" / perm_name / fname for fname in perm["grid_pages"]]
        images = [ref_img] + grid_imgs

    if len(images) > MAX_GEMINI_IMAGES:
        raise ValueError(
            f"{condition}/{stroke_id} requires {len(images)} images (> {MAX_GEMINI_IMAGES} limit)"
        )

    cand_map = {c["cand_id"]: c for c in st["candidates"]}
    opt_descs = {opt: cand_map[cid]["occlusion_text"] for opt, cid in opt_to_cand.items()}

    prompt_text = build_selection_prompt(
        condition,
        intent_mode,
        options,
        len(images),
        user_intent=st["annotations"].get("intent_guided_prompt", ""),
        option_descriptions=opt_descs if condition in TEXT_CONDITIONS else None,
        color_legend=manifest.get("color_legend_shuffled") if is_mask else None,
    )
    return images, prompt_text, opt_to_cand


def run_grid_task(
    cdp: CDPClient,
    sid: str,
    output_root: Path,
    manifest: dict,
    st: dict,
    condition: str,
    intent_mode: str,
    perm_name: str,
    model_name: str,
) -> bool:
    stroke_id = st["stroke_id"]
    images, prompt_text, opt_to_cand = plan_grid_task(
        output_root, manifest, st, condition, intent_mode, perm_name
    )

    t0 = time.time()
    raw_text = run_single_chat(cdp, sid, images, prompt_text)
    elapsed = time.time() - t0
    pred = extract_json_from_text(raw_text)

    run_dir = output_root / "runs" / model_name / condition / intent_mode / stroke_id / perm_name
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "prompt.txt").write_text(prompt_text, encoding="utf-8")
    (run_dir / "raw_response.txt").write_text(raw_text, encoding="utf-8")
    if pred is not None:
        (run_dir / "pred.json").write_text(json.dumps(pred, ensure_ascii=False, indent=2), encoding="utf-8")
    meta = {
        "model": model_name,
        "condition": condition,
        "intent_mode": intent_mode,
        "stroke_id": stroke_id,
        "perm": perm_name,
        "images_uploaded": len(images),
        "json_parsed": pred is not None,
        "elapsed_sec": round(elapsed, 2),
        "saved_at": datetime.now(timezone.utc).isoformat(),
    }
    (run_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    best = (pred or {}).get("best_choice")
    print(f"  Done in {elapsed:.1f}s | parsed={pred is not None} | best={best} ({opt_to_cand.get(normalize_option(best or ''), '?')})")
    return pred is not None


def run_tournament_task(
    cdp: CDPClient,
    sid: str,
    output_root: Path,
    st: dict,
    intent_mode: str,
    perm_name: str,
    model_name: str,
    delay: float,
) -> bool:
    """S-a: independent high-res 6px images via 2-round tournament (<= 9 images/chat)."""
    stroke_id = st["stroke_id"]
    sdir = output_root / "strokes" / stroke_id
    perm = st["permutations"][perm_name]
    opt_to_cand: dict[str, str] = perm["option_to_cand"]
    options = [f"#{i + 1}" for i in range(len(perm["order"]))]
    ref_img = sdir / "stroke_6px.png"
    user_intent = st["annotations"].get("intent_guided_prompt", "")

    run_dir = output_root / "runs" / model_name / "S-a" / intent_mode / stroke_id / perm_name
    prelim_dir = run_dir / "prelims"
    prelim_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    # Partition into chunks of at most 8 candidates (1 ref + 8 cands = 9 <= 10).
    n_groups = math.ceil(len(options) / 8)
    chunk_size = math.ceil(len(options) / n_groups)
    chunks = [options[i : i + chunk_size] for i in range(0, len(options), chunk_size)]
    advance_k = 3 if len(chunks) <= 2 else 2  # ensures finalists <= 8

    finalists: list[str] = []
    for g_idx, group_opts in enumerate(chunks, start=1):
        g_pred_path = prelim_dir / f"group_{g_idx}_pred.json"
        if g_pred_path.is_file():
            g_pred = json.loads(g_pred_path.read_text(encoding="utf-8"))
            print(f"    [Prelim {g_idx}/{len(chunks)}] cached")
        else:
            imgs = [ref_img] + [sdir / "candidates" / f"{opt_to_cand[o]}.png" for o in group_opts]
            g_prompt = build_tournament_prelim_prompt(
                intent_mode, group_opts, advance_k, user_intent=user_intent
            )
            print(f"    [Prelim {g_idx}/{len(chunks)}] {group_opts[0]}..{group_opts[-1]} ({len(imgs)} imgs)...")
            raw = run_single_chat(cdp, sid, imgs, g_prompt)
            g_pred = extract_json_from_text(raw)
            (prelim_dir / f"group_{g_idx}_prompt.txt").write_text(g_prompt, encoding="utf-8")
            (prelim_dir / f"group_{g_idx}_raw.txt").write_text(raw, encoding="utf-8")
            if g_pred is not None:
                g_pred_path.write_text(json.dumps(g_pred, ensure_ascii=False, indent=2), encoding="utf-8")
            time.sleep(delay)

        picked: list[str] = []
        for item in (g_pred or {}).get("advancing") or []:
            opt = normalize_option(item)
            if opt in group_opts and opt not in picked:
                picked.append(opt)
        for fallback in group_opts:
            if len(picked) >= advance_k:
                break
            if fallback not in picked:
                picked.append(fallback)
        finalists.extend(picked[:advance_k])

    # Final round with all finalists (<= 8 + 1 ref = <= 9 images).
    final_imgs = [ref_img] + [sdir / "candidates" / f"{opt_to_cand[o]}.png" for o in finalists]
    final_prompt = build_selection_prompt(
        "S-a",
        intent_mode,
        finalists,
        len(final_imgs),
        user_intent=user_intent,
    )
    print(f"    [Final] finalists={finalists} ({len(final_imgs)} imgs)...")
    raw_final = run_single_chat(cdp, sid, final_imgs, final_prompt)
    pred = extract_json_from_text(raw_final)
    elapsed = time.time() - t0

    (run_dir / "prompt.txt").write_text(final_prompt, encoding="utf-8")
    (run_dir / "raw_response.txt").write_text(raw_final, encoding="utf-8")
    if pred is not None:
        (run_dir / "pred.json").write_text(json.dumps(pred, ensure_ascii=False, indent=2), encoding="utf-8")
    meta = {
        "model": model_name,
        "condition": "S-a",
        "intent_mode": intent_mode,
        "stroke_id": stroke_id,
        "perm": perm_name,
        "prelim_groups": len(chunks),
        "finalists": finalists,
        "json_parsed": pred is not None,
        "elapsed_sec": round(elapsed, 2),
        "saved_at": datetime.now(timezone.utc).isoformat(),
    }
    (run_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    best = (pred or {}).get("best_choice")
    print(f"  Tournament done in {elapsed:.1f}s | parsed={pred is not None} | best={best} ({opt_to_cand.get(normalize_option(best or ''), '?')})")
    return pred is not None


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Pre-Stage B selection benchmark on Web Gemini via Chrome CDP.")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_ROOT)
    parser.add_argument("--cdp-url", default=None)
    parser.add_argument("--model-name", default=DEFAULT_MODEL)
    parser.add_argument("--conditions", nargs="+", default=DEFAULT_CONDITIONS)
    parser.add_argument("--intents", nargs="+", default=DEFAULT_INTENTS)
    parser.add_argument("--perms", nargs="+", default=DEFAULT_PERMS)
    parser.add_argument("--strokes", nargs="+", default=None)
    parser.add_argument("--delay", type=float, default=4.0)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    output_root: Path = args.output_dir
    manifest = json.loads((output_root / "manifest.json").read_text(encoding="utf-8"))
    active_strokes = [s for s in manifest["strokes"] if s.get("active", True)]
    if args.strokes:
        allowed = set(args.strokes)
        active_strokes = [s for s in active_strokes if s["stroke_id"] in allowed]

    tasks: list[tuple[str, str, dict, str]] = []
    for cond in args.conditions:
        for intent in args.intents:
            for st in active_strokes:
                for perm in args.perms:
                    pred_p = output_root / "runs" / args.model_name / cond / intent / st["stroke_id"] / perm / "pred.json"
                    if not args.force and pred_p.is_file():
                        continue
                    tasks.append((cond, intent, st, perm))

    if args.dry_run:
        print(f"[DRY-RUN] Validating {len(tasks)} pending Pre-Stage B tasks in {output_root}...")
        for idx, (cond, intent, st, perm) in enumerate(tasks, start=1):
            if cond == "S-a":
                print(f"  [{idx}/{len(tasks)}] {cond} | {intent} | {st['stroke_id']} | {perm} -> tournament")
            else:
                imgs, prompt, _ = plan_grid_task(output_root, manifest, st, cond, intent, perm)
                missing = [str(p) for p in imgs if not p.is_file()]
                if missing:
                    raise SystemExit(f"Missing image files: {missing}")
                print(
                    f"  [{idx}/{len(tasks)}] {cond} | {intent} | {st['stroke_id']} | {perm} -> "
                    f"imgs={len(imgs)} (<=10 OK), prompt_chars={len(prompt)}"
                )
        print("[DRY-RUN] All checks passed!")
        return

    if not tasks:
        print("All requested Pre-Stage B tasks already completed! Refreshing web report...")
        build_web(output_root)
        return

    ws_url = discover_browser_ws_url(args.cdp_url)
    print(f"Connecting to Chrome CDP: {ws_url}")
    print(f"Pending Pre-Stage B tasks: {len(tasks)}")

    cdp = CDPClient(ws_url, timeout=60.0)
    target_id: str | None = None
    completed = 0
    last_cond: str | None = None
    try:
        created = cdp.send("Target.createTarget", {"url": "about:blank"})
        target_id = created["targetId"]
        attached = cdp.send("Target.attachToTarget", {"targetId": target_id, "flatten": True})
        sid = attached["sessionId"]
        cdp.send("Page.enable", session_id=sid)
        cdp.send("DOM.enable", session_id=sid)
        cdp.send("Runtime.enable", session_id=sid)

        for idx, (cond, intent, st, perm) in enumerate(tasks, start=1):
            print(f"\n[{idx}/{len(tasks)}] {cond} | {intent} | {st['stroke_id']} | {perm}")
            if cond == "S-a":
                run_tournament_task(cdp, sid, output_root, st, intent, perm, args.model_name, args.delay)
            else:
                run_grid_task(cdp, sid, output_root, manifest, st, cond, intent, perm, args.model_name)
            completed += 1
            if last_cond is not None and cond != last_cond:
                build_web(output_root)
            last_cond = cond
            if idx < len(tasks):
                time.sleep(args.delay)
    except KeyboardInterrupt:
        print("\nInterrupted by user; saving progress...")
    finally:
        if target_id:
            try:
                cdp.send("Target.closeTarget", {"targetId": target_id})
            except Exception:
                pass
        cdp.close()
        if completed > 0:
            print(f"\nCompleted {completed} tasks. Updating evaluation & static webpage...")
            build_web(output_root)


if __name__ == "__main__":
    main()
