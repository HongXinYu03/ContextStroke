"""Evaluate Pre-Stage B Enhanced (Solid-Color Mask Semantic Stroke Selection) runs."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import defaultdict
from pathlib import Path

from config import DEFAULT_OUTPUT_DIR, ensure_import_paths

ensure_import_paths()

from evaluate import extract_json_from_text  # noqa: E402

BASELINE_PAIRINGS: dict[str, str] = {
    "M-a": "S-a",
    "M-b": "S-b",
    "M-c": "S-c",
}


def normalize_option(opt: str) -> str:
    m = re.search(r"(\d+)", str(opt or ""))
    return f"#{int(m.group(1))}" if m else str(opt or "").strip()


def avg(values: list[float | int | bool | None]) -> float | None:
    clean = [float(v) for v in values if v is not None]
    return round(sum(clean) / len(clean), 4) if clean else None


def evaluate_all(
    output_root: Path,
    *,
    baseline_summary_path: Path | None = None,
) -> dict:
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
                                        json.dumps(pred, ensure_ascii=False, indent=2),
                                        encoding="utf-8",
                                    )

                            opt_to_cand: dict[str, str] = st["permutations"][perm_name]["option_to_cand"]
                            cand_meta_map = {c["cand_id"]: c for c in st["candidates"]}
                            gold_list: list[str] = (
                                st["annotations"].get("intent_guided_gold") or []
                                if intent_mode == "intent_guided"
                                else st["annotations"].get("intent_free_gold") or []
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

    by_mci: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for r in records:
        by_mci[(r["model"], r["condition"], r["intent_mode"])].append(r)

    summaries: list[dict] = []
    for (model, condition, intent_mode), rows in sorted(by_mci.items()):
        by_stroke: dict[str, dict[str, dict]] = defaultdict(dict)
        for r in rows:
            by_stroke[r["stroke_id"]][r["perm"]] = r
        pair_total = 0
        exact_same_cand = 0
        both_gold = 0
        for _, pmap in by_stroke.items():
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

    # Optional delta vs baseline summary (external Pre-Stage B or internal S-*-orig).
    baseline_map: dict[tuple[str, str, str], dict] = {}
    if baseline_summary_path and baseline_summary_path.is_file():
        b_data = json.loads(baseline_summary_path.read_text(encoding="utf-8"))
        for row in b_data.get("summaries", []):
            baseline_map[(row["model"], row["condition"], row["intent_mode"])] = row
    for row in summaries:
        if row["condition"].endswith("-orig"):
            orig_key = row["condition"].removesuffix("-orig")
            baseline_map.setdefault((row["model"], orig_key, row["intent_mode"]), row)

    comparisons: list[dict] = []
    for row in summaries:
        base_cond = BASELINE_PAIRINGS.get(row["condition"])
        if not base_cond:
            continue
        base_row = baseline_map.get((row["model"], base_cond, row["intent_mode"]))
        if not base_row:
            continue

        def delta(a: float | None, b: float | None) -> float | None:
            return None if (a is None or b is None) else round(a - b, 4)

        comparisons.append(
            {
                "model": row["model"],
                "enhanced_condition": row["condition"],
                "baseline_condition": base_row["condition"],
                "intent_mode": row["intent_mode"],
                "delta_top1": delta(row["top1_accuracy"], base_row["top1_accuracy"]),
                "delta_top3": delta(row["top3_accuracy"], base_row["top3_accuracy"]),
                "delta_mrr3": delta(row["mrr3"], base_row["mrr3"]),
            }
        )

    eval_dir = output_root / "evaluation"
    eval_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "summaries": summaries,
        "comparisons": comparisons,
        "total_runs": len(records),
    }
    (eval_dir / "metrics_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (eval_dir / "run_records.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
    )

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

    def signed_pct(v: float | None) -> str:
        if v is None:
            return "-"
        sign = "+" if v >= 0 else ""
        return f"{sign}{v * 100:.1f}pp"

    stroke_desc = " / ".join(f"`{sid}` ({st['num_candidates']}候选)" for sid, st in strokes_by_id.items())
    md = [
        "# Pre-Stage B Enhanced 实验报告：纯色 Mask 视觉增强 × 语义笔触深度选优",
        "",
        f"- 场景：`{manifest['scene_id']}`（前景纯色 Mask 增强 + 统一 `{manifest.get('line_width', 6)}px` 红线）",
        f"- 有效笔触数：{len(strokes_by_id)} 条（{stroke_desc}）",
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

    if comparisons:
        md.extend(
            [
                "",
                "## 2. 纯色 Mask 增强 vs 原图基线增益对比",
                "",
                "| 模型 | 增强组 | 基线组 | 任务设定 | ΔTop-1 | ΔTop-3 | ΔMRR@3 |",
                "|---|---|---|---|---:|---:|---:|",
            ]
        )
        for c in comparisons:
            md.append(
                f"| {c['model']} | `{c['enhanced_condition']}` | `{c['baseline_condition']}` | "
                f"`{c['intent_mode']}` | **{signed_pct(c['delta_top1'])}** | "
                f"{signed_pct(c['delta_top3'])} | {signed_pct(c['delta_mrr3'])} |"
            )

    md.extend(
        [
            "",
            "## 3. 逐笔触详细结果",
            "",
            "| 对照组 | 设定 | 笔触 | 排列 | 选中候选 | 命中Top-1 | 命中Top-3 | 选中序列 |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    for r in records:
        md.append(
            f"| `{r['condition']}` | `{r['intent_mode']}` | `{r['stroke_id']}` | `{r['perm']}` | "
            f"`{r['best_cand']}` ({r['best_option']}) | {'✓' if r['top1_hit'] else '✗'} | "
            f"{'✓' if r['top3_hit'] else '✗'} | {r['best_cand_occlusion']} |"
        )

    (eval_dir / "report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"Evaluated {len(records)} Pre-Stage B Enhanced runs -> {eval_dir}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate Pre-Stage B Enhanced runs.")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--baseline-summary", type=Path, default=None)
    args = parser.parse_args()
    evaluate_all(args.output_dir, baseline_summary_path=args.baseline_summary)


if __name__ == "__main__":
    main()

