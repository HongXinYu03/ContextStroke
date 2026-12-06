"""Evaluate Pre-Stage B (Full-Candidate Depth Selection) runs."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(REPO_ROOT / "experiments" / "pre_stage_a"), str(REPO_ROOT / "experiments" / "pre_stage")):
    if Path(_p).is_dir() and _p not in sys.path:
        sys.path.insert(0, _p)

from evaluate import extract_json_from_text  # noqa: E402

OUTPUT_ROOT = Path(
    os.environ.get("CONTEXTSTROKE_PRE_B_DIR", "/Users/heric/workspace/experiments/pre_stage_b")
)
CONDITION_ORDER = {"S-a": 0, "S-b": 1, "S-c": 2, "S-d": 3, "S-e": 4}


def normalize_option(opt: str) -> str:
    m = re.search(r"(\d+)", str(opt or ""))
    return f"#{int(m.group(1))}" if m else str(opt or "").strip()


def avg(values: list[float | int | bool | None]) -> float | None:
    clean = [float(v) for v in values if v is not None]
    return round(sum(clean) / len(clean), 4) if clean else None


def evaluate_all(output_root: Path = OUTPUT_ROOT) -> dict:
    manifest = json.loads((output_root / "manifest.json").read_text(encoding="utf-8"))
    strokes_by_id = {s["stroke_id"]: s for s in manifest["strokes"] if s.get("active", True)}

    runs_root = output_root / "runs"
    records: list[dict] = []

    if runs_root.exists():
        for model_dir in sorted(p for p in runs_root.iterdir() if p.is_dir()):
            model = model_dir.name
            for cond_dir in sorted(p for p in model_dir.iterdir() if p.is_dir()):
                condition = cond_dir.name
                for intent_dir in sorted(p for p in cond_dir.iterdir() if p.is_dir()):
                    intent_mode = intent_dir.name
                    for stroke_dir in sorted(p for p in intent_dir.iterdir() if p.is_dir()):
                        stroke_id = stroke_dir.name
                        if stroke_id not in strokes_by_id:
                            continue
                        st = strokes_by_id[stroke_id]
                        for perm_dir in sorted(p for p in stroke_dir.iterdir() if p.is_dir()):
                            perm_name = perm_dir.name
                            if perm_name not in st["permutations"]:
                                continue
                            pred_path = perm_dir / "pred.json"
                            raw_path = perm_dir / "raw_response.txt"
                            pred = None
                            if pred_path.is_file():
                                try:
                                    pred = json.loads(pred_path.read_text(encoding="utf-8"))
                                except json.JSONDecodeError:
                                    pred = None
                            if pred is None and raw_path.is_file():
                                pred = extract_json_from_text(raw_path.read_text(encoding="utf-8"))
                                if pred is not None:
                                    pred_path.write_text(
                                        json.dumps(pred, ensure_ascii=False, indent=2), encoding="utf-8"
                                    )

                            opt_to_cand: dict[str, str] = st["permutations"][perm_name]["option_to_cand"]
                            cand_meta_map = {c["cand_id"]: c for c in st["candidates"]}
                            gold_list: list[str] = (
                                st["annotations"]["intent_guided_gold"]
                                if intent_mode == "intent_guided"
                                else st["annotations"]["intent_free_gold"]
                            )
                            gold_set = set(gold_list)
                            n_cands = st["num_candidates"]
                            random_top1 = round(len(gold_set) / n_cands, 4) if n_cands else 0.0

                            best_opt = None
                            best_cand = None
                            top3_opts: list[str] = []
                            top3_cands: list[str] = []
                            json_valid = pred is not None

                            if pred is not None:
                                raw_best = pred.get("best_choice")
                                if raw_best:
                                    best_opt = normalize_option(raw_best)
                                    best_cand = opt_to_cand.get(best_opt)
                                for item in (pred.get("top3_ranking") or [])[:3]:
                                    o = normalize_option(item)
                                    c = opt_to_cand.get(o)
                                    if o not in top3_opts:
                                        top3_opts.append(o)
                                    if c and c not in top3_cands:
                                        top3_cands.append(c)
                                if best_cand and (not top3_cands or top3_cands[0] != best_cand):
                                    top3_cands = [best_cand] + [c for c in top3_cands if c != best_cand]
                                    top3_cands = top3_cands[:3]

                            top1_hit = bool(best_cand and best_cand in gold_set)
                            top3_hit = any(c in gold_set for c in top3_cands)
                            mrr3 = 0.0
                            for rank_idx, cid in enumerate(top3_cands, start=1):
                                if cid in gold_set:
                                    mrr3 = round(1.0 / rank_idx, 4)
                                    break

                            meta = {}
                            if (perm_dir / "meta.json").is_file():
                                meta = json.loads((perm_dir / "meta.json").read_text(encoding="utf-8"))

                            records.append(
                                {
                                    "model": model,
                                    "condition": condition,
                                    "intent_mode": intent_mode,
                                    "stroke_id": stroke_id,
                                    "perm": perm_name,
                                    "num_candidates": n_cands,
                                    "gold_cands": gold_list,
                                    "random_top1_baseline": random_top1,
                                    "json_valid": json_valid,
                                    "best_option": best_opt,
                                    "best_cand": best_cand,
                                    "best_cand_occlusion": (
                                        cand_meta_map[best_cand]["occlusion_text"]
                                        if best_cand in cand_meta_map
                                        else ""
                                    ),
                                    "top3_options": top3_opts,
                                    "top3_cands": top3_cands,
                                    "top1_hit": top1_hit,
                                    "top3_hit": top3_hit,
                                    "mrr3": mrr3,
                                    "selection_rationale": (pred or {}).get("selection_rationale", ""),
                                    "top3_eval": (pred or {}).get("top3_eval", []),
                                    "meta": meta,
                                }
                            )

    # Aggregate by (model, condition, intent_mode) and also overall per (model, condition).
    by_mci: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for r in records:
        by_mci[(r["model"], r["condition"], r["intent_mode"])].append(r)

    summaries: list[dict] = []
    ordered_keys = sorted(
        by_mci.keys(),
        key=lambda k: (k[0], CONDITION_ORDER.get(k[1], 99), k[1], k[2]),
    )
    for model, condition, intent_mode in ordered_keys:
        rows = by_mci[(model, condition, intent_mode)]
        # Permutation consistency across perm_1 & perm_2 for the same stroke.
        by_stroke: dict[str, dict[str, dict]] = defaultdict(dict)
        for r in rows:
            by_stroke[r["stroke_id"]][r["perm"]] = r
        pair_total = 0
        exact_same_cand = 0
        both_gold = 0
        for sid, pmap in by_stroke.items():
            if "perm_1" in pmap and "perm_2" in pmap:
                pair_total += 1
                if pmap["perm_1"]["best_cand"] and pmap["perm_1"]["best_cand"] == pmap["perm_2"]["best_cand"]:
                    exact_same_cand += 1
                if pmap["perm_1"]["top1_hit"] and pmap["perm_2"]["top1_hit"]:
                    both_gold += 1

        summaries.append(
            {
                "model": model,
                "condition": condition,
                "intent_mode": intent_mode,
                "n_runs": len(rows),
                "json_valid_rate": avg([r["json_valid"] for r in rows]),
                "top1_accuracy": avg([r["top1_hit"] for r in rows]),
                "top3_accuracy": avg([r["top3_hit"] for r in rows]),
                "mrr3": avg([r["mrr3"] for r in rows]),
                "random_top1_baseline": avg([r["random_top1_baseline"] for r in rows]),
                "perm_exact_consistency": round(exact_same_cand / pair_total, 4) if pair_total else None,
                "perm_both_gold_rate": round(both_gold / pair_total, 4) if pair_total else None,
            }
        )

    eval_dir = output_root / "evaluation"
    eval_dir.mkdir(parents=True, exist_ok=True)
    summary = {"summaries": summaries, "total_runs": len(records)}
    (eval_dir / "metrics_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (eval_dir / "run_records.json").write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")

    # CSV
    fieldnames = [
        "model",
        "condition",
        "intent_mode",
        "n_runs",
        "json_valid_rate",
        "top1_accuracy",
        "top3_accuracy",
        "mrr3",
        "random_top1_baseline",
        "perm_exact_consistency",
        "perm_both_gold_rate",
    ]
    with (eval_dir / "metrics_summary.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in summaries:
            writer.writerow({k: row.get(k) for k in fieldnames})

    def pct(v: float | None) -> str:
        return "-" if v is None else f"{v * 100:.1f}%"

    md = [
        "# Pre-Stage B 实验报告：SOTA VLM 全量深度候选选优评测",
        "",
        f"- 场景：`{manifest['scene_id']}`（统一 `6px` 单色红线）",
        f"- 有效笔触数：{len(strokes_by_id)} 条（`stroke_01` 16候选 / `stroke_02` 24候选 / `stroke_03` 32候选）",
        f"- 已评测运行数：{len(records)}",
        "",
        "## 1. 分对照组 × 任务设定核心指标",
        "",
        "| 模型 | 对照组 | 任务设定 | 运行数 | Top-1 命中率 | 随机基线 | Top-3 命中率 | MRR@3 | 换序同选率 | 换序双命中率 |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in summaries:
        md.append(
            f"| {s['model']} | `{s['condition']}` | `{s['intent_mode']}` | {s['n_runs']} | "
            f"**{pct(s['top1_accuracy'])}** | {pct(s['random_top1_baseline'])} | {pct(s['top3_accuracy'])} | "
            f"{pct(s['mrr3'])} | {pct(s['perm_exact_consistency'])} | {pct(s['perm_both_gold_rate'])} |"
        )

    md.extend(["", "## 2. 逐笔触详细结果", "", "| 对照组 | 设定 | 笔触 | 排列 | 选中候选 | 命中Top-1 | 命中Top-3 | 选中序列 |", "|---|---|---|---|---|---|---|---|"])
    for r in records:
        md.append(
            f"| `{r['condition']}` | `{r['intent_mode']}` | `{r['stroke_id']}` | `{r['perm']}` | "
            f"`{r['best_cand']}` ({r['best_option']}) | {'✓' if r['top1_hit'] else '✗'} | "
            f"{'✓' if r['top3_hit'] else '✗'} | {r['best_cand_occlusion']} |"
        )

    (eval_dir / "report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"Evaluated {len(records)} Pre-Stage B runs -> {eval_dir}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate Pre-Stage B runs.")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_ROOT)
    args = parser.parse_args()
    evaluate_all(args.output_dir)


if __name__ == "__main__":
    main()
