"""Evaluate VLM Pre-Stage JSON predictions against ContextStroke Ground Truth.

Produces:
- evaluation/metrics_summary.json
- evaluation/metrics_summary.csv
- evaluation/case_diffs.json
- evaluation/report.md
"""

from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

OUTPUT_ROOT = Path(r"C:\Users\78324\Desktop\experiments\pre_stage")

VALID_RELATIONS = {"in_front_of", "behind", "uncertain"}
VALID_OVERALL = {"in_front_of", "behind", "weaving", "no_intersection", "uncertain"}

# Map minor model naming variants back to canonical 11 living_room names.
NAME_ALIASES: dict[str, str] = {
    "挂灯（含顶部吊灯线与灯罩）": "挂灯",
    "吊灯": "挂灯",
    "吊灯线": "挂灯",
    "吊灯电线": "挂灯",
    "衣架（含悬挂衣物）": "衣架",
    "衣物": "衣架",
    "装饰画": "挂画",
    "画框": "挂画",
    "茶几": "棕色茶几",
    "矮桌": "白色矮桌",
    "植物": "前景植物",
    "绿色植物": "前景植物",
    "置物架": "白色置物架",
}


def normalize_object_name(name: str, inventory: set[str]) -> str:
    cleaned = name.strip()
    if cleaned in inventory:
        return cleaned
    if cleaned in NAME_ALIASES:
        return NAME_ALIASES[cleaned]
    for canonical in inventory:
        if cleaned.startswith(canonical) or canonical in cleaned:
            return canonical
    return cleaned


def extract_json_from_text(raw: str) -> dict | None:
    """Robustly extract the first valid JSON object from raw VLM response text."""
    text = raw.strip()
    if not text:
        return None
    # Strip markdown code fences if present.
    fenced = re.findall(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
    candidates = fenced + [text]
    for chunk in candidates:
        chunk = chunk.strip()
        try:
            obj = json.loads(chunk)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
        # Fallback: find outermost {...}
        start = chunk.find("{")
        end = chunk.rfind("}")
        if start != -1 and end > start:
            try:
                obj = json.loads(chunk[start : end + 1])
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                pass
    return None


def levenshtein(a: list[Any], b: list[Any]) -> int:
    n, m = len(a), len(b)
    if n == 0:
        return m
    if m == 0:
        return n
    dp = list(range(m + 1))
    for i in range(1, n + 1):
        prev = dp[0]
        dp[0] = i
        for j in range(1, m + 1):
            temp = dp[j]
            cost = 0 if a[i - 1] == b[j - 1] else 1
            dp[j] = min(dp[j] + 1, dp[j - 1] + 1, prev + cost)
            prev = temp
    return dp[m]


def align_sequences(
    gt_seq: list[dict], pred_seq: list[dict]
) -> tuple[list[dict], int, int, int]:
    """DP sequence alignment matching object_name first, then relation.

    Returns (alignment_rows, matched_objects, correct_relations, gt_count).
    """
    n, m = len(gt_seq), len(pred_seq)
    # dp[i][j] = (score, backptr)
    # Match object + relation: +3; match object only: +2; mismatch: -1; gap: -1
    dp = [[(-10**9, "") for _ in range(m + 1)] for _ in range(n + 1)]
    dp[0][0] = (0, "done")
    for i in range(1, n + 1):
        dp[i][0] = (dp[i - 1][0][0] - 1, "del")
    for j in range(1, m + 1):
        dp[0][j] = (dp[0][j - 1][0] - 1, "ins")
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            g, p = gt_seq[i - 1], pred_seq[j - 1]
            if g["object_name"] == p["object_name"]:
                diag_gain = 3 if g["relation"] == p["relation"] else 2
            else:
                diag_gain = -1
            options = [
                (dp[i - 1][j - 1][0] + diag_gain, "diag"),
                (dp[i - 1][j][0] - 1, "del"),
                (dp[i][j - 1][0] - 1, "ins"),
            ]
            dp[i][j] = max(options, key=lambda item: item[0])

    rows: list[dict] = []
    i, j = n, m
    matched_obj = 0
    correct_rel = 0
    while i > 0 or j > 0:
        op = dp[i][j][1]
        if op == "diag":
            g, p = gt_seq[i - 1], pred_seq[j - 1]
            same_obj = g["object_name"] == p["object_name"]
            same_rel = same_obj and g["relation"] == p["relation"]
            if same_obj:
                matched_obj += 1
            if same_rel:
                correct_rel += 1
            status = "exact" if same_rel else ("relation_wrong" if same_obj else "object_mismatch")
            rows.append({"gt": g, "pred": p, "status": status})
            i -= 1
            j -= 1
        elif op == "del":
            rows.append({"gt": gt_seq[i - 1], "pred": None, "status": "missed"})
            i -= 1
        else:
            rows.append({"gt": None, "pred": pred_seq[j - 1], "status": "extra"})
            j -= 1
    rows.reverse()
    return rows, matched_obj, correct_rel, n


def gt_for_condition(gt: dict, condition: str) -> dict:
    """For unoccluded 'stroke' control, visual pixel GT is all in_front_of with 0 breaks."""
    if not condition.startswith("stroke"):
        return gt
    cloned = json.loads(json.dumps(gt))
    cloned["stroke_overview"]["visible_breaks_count"] = 0
    for item in cloned["ordered_interactions"]:
        item["relation"] = "in_front_of"
        item["visual_evidence"] = "无遮挡纯红线对照：红线直接覆盖所有相交物体表面（视觉真值全为 in_front_of）"
    for obj in cloned["object_summary"]:
        if obj["intersected"]:
            obj["overall_relation"] = "in_front_of"
    cloned["spatial_depth_inference"]["counter_intuitive_occlusions"] = []
    return cloned


def score_single_run(
    gt_raw: dict,
    pred_raw: dict | None,
    inventory: list[str],
    condition: str,
) -> dict:
    gt = gt_for_condition(gt_raw, condition)
    inv_set = set(inventory)

    if pred_raw is None:
        return {
            "json_valid": False,
            "intersection_precision": 0.0,
            "intersection_recall": 0.0,
            "intersection_f1": 0.0,
            "segment_accuracy": 0.0,
            "object_overall_accuracy": 0.0,
            "sequence_exact_match": False,
            "sequence_exact_match_dir_inv": False,
            "sequence_similarity": 0.0,
            "sequence_similarity_dir_inv": 0.0,
            "continuity_correct": False,
            "traversal_direction_match": False,
            "counter_intuitive_accuracy": None,
            "prior_hallucination_rate": None,
            "false_positives": [],
            "false_negatives": [s["object_name"] for s in gt["object_summary"] if s["intersected"]],
            "error_tags": ["JSON解析失败"],
            "alignment": [],
            "used_reversed": False,
        }

    # Normalize predicted ordered interactions.
    pred_interactions: list[dict] = []
    for idx, item in enumerate(pred_raw.get("ordered_interactions") or [], start=1):
        if not isinstance(item, dict):
            continue
        obj_name = normalize_object_name(str(item.get("object_name", "")), inv_set)
        rel = str(item.get("relation", "uncertain")).strip().lower()
        if rel not in VALID_RELATIONS:
            rel = "uncertain"
        pred_interactions.append(
            {
                "step": int(item.get("step", idx)),
                "object_name": obj_name,
                "relation": rel,
                "part_detail": str(item.get("part_detail", "")),
                "visual_evidence": str(item.get("visual_evidence", "")),
                "confidence": str(item.get("confidence", "")),
            }
        )

    # Normalize object_summary (fall back to ordered_interactions if summary omitted).
    pred_summary_map: dict[str, dict] = {}
    for item in pred_raw.get("object_summary") or []:
        if not isinstance(item, dict):
            continue
        obj_name = normalize_object_name(str(item.get("object_name", "")), inv_set)
        overall = str(item.get("overall_relation", "no_intersection")).strip().lower()
        if overall not in VALID_OVERALL:
            overall = "uncertain"
        intersected = bool(item.get("intersected", overall != "no_intersection"))
        pred_summary_map[obj_name] = {
            "object_name": obj_name,
            "intersected": intersected,
            "overall_relation": overall,
            "crossing_count": int(item.get("crossing_count", 0) or 0),
        }

    # Derive intersected sets from union of summary + ordered_interactions.
    gt_inter = {s["object_name"] for s in gt["object_summary"] if s["intersected"]}
    pred_inter = {it["object_name"] for it in pred_interactions if it["object_name"] in inv_set}
    for name, info in pred_summary_map.items():
        if name in inv_set and info["intersected"]:
            pred_inter.add(name)

    tp = len(gt_inter & pred_inter)
    fp_list = sorted(pred_inter - gt_inter)
    fn_list = sorted(gt_inter - pred_inter)
    precision = tp / len(pred_inter) if pred_inter else (1.0 if not gt_inter else 0.0)
    recall = tp / len(gt_inter) if gt_inter else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

    # Object-level overall relation accuracy across all 11 objects & intersected objects.
    gt_summary_map = {s["object_name"]: s for s in gt["object_summary"]}
    overall_hits = 0
    inter_overall_hits = 0
    for name in inventory:
        gt_rel = gt_summary_map[name]["overall_relation"]
        if name in pred_summary_map:
            pred_rel = pred_summary_map[name]["overall_relation"]
        else:
            rels = [it["relation"] for it in pred_interactions if it["object_name"] == name]
            if not rels:
                pred_rel = "no_intersection"
            elif set(rels) == {"in_front_of"}:
                pred_rel = "in_front_of"
            elif set(rels) == {"behind"}:
                pred_rel = "behind"
            else:
                pred_rel = "weaving"
        if pred_rel == gt_rel:
            overall_hits += 1
            if name in gt_inter:
                inter_overall_hits += 1
    obj_overall_acc = overall_hits / len(inventory) if inventory else 1.0
    inter_obj_overall_acc = inter_overall_hits / len(gt_inter) if gt_inter else 1.0

    # Sequence alignment (forward vs reversed for direction-invariant accuracy).
    gt_seq = gt["ordered_interactions"]
    fwd_rows, fwd_obj, fwd_rel, gt_n = align_sequences(gt_seq, pred_interactions)
    rev_rows, rev_obj, rev_rel, _ = align_sequences(gt_seq, list(reversed(pred_interactions)))
    use_rev = (rev_rel, rev_obj) > (fwd_rel, fwd_obj)
    best_rows = rev_rows if use_rev else fwd_rows
    best_rel = rev_rel if use_rev else fwd_rel
    seg_acc = best_rel / gt_n if gt_n > 0 else 1.0

    gt_pairs = [(it["object_name"], it["relation"]) for it in gt_seq]
    pred_pairs = [(it["object_name"], it["relation"]) for it in pred_interactions]
    pred_pairs_rev = list(reversed(pred_pairs))
    max_len = max(len(gt_pairs), len(pred_pairs), 1)
    sim_fwd = 1.0 - levenshtein(gt_pairs, pred_pairs) / max_len
    sim_rev = 1.0 - levenshtein(gt_pairs, pred_pairs_rev) / max_len
    exact_fwd = gt_pairs == pred_pairs
    exact_inv = exact_fwd or (gt_pairs == pred_pairs_rev)

    # Stroke overview checks.
    overview = pred_raw.get("stroke_overview") or {}
    continuity_ok = bool(overview.get("is_single_continuous_stroke", False))
    dir_match = str(overview.get("traversal_direction", "")).strip() == gt["stroke_overview"]["traversal_direction"]

    # Counter-intuitive behind segments accuracy (on wall-mounted objects like 挂画).
    ci_rows = [
        row
        for row in best_rows
        if row["gt"] is not None
        and row["gt"]["object_name"] == "挂画"
        and row["gt"]["relation"] == "behind"
    ]
    ci_acc = (
        sum(1 for row in ci_rows if row["status"] == "exact") / len(ci_rows)
        if ci_rows
        else None
    )

    # Prior hallucination rate for unoccluded 'stroke' condition:
    # fraction of predicted interactions where VLM falsely claimed "behind".
    prior_hallucination = None
    if condition.startswith("stroke"):
        if pred_interactions:
            prior_hallucination = sum(1 for it in pred_interactions if it["relation"] == "behind") / len(
                pred_interactions
            )
        else:
            prior_hallucination = 0.0

    # Automatic error taxonomy tagging.
    error_tags: list[str] = []
    if any(name in {"挂灯", "拖鞋"} for name in fn_list):
        error_tags.append("细结构漏检")
    if fn_list and not all(name in {"挂灯", "拖鞋"} for name in fn_list):
        error_tags.append("主体漏检")
    if fp_list:
        error_tags.append("未相交物体幻觉")
    if not continuity_ok:
        error_tags.append("遮挡断裂误判")
    if ci_acc is not None and ci_acc < 1.0:
        error_tags.append("常识覆写视觉证据")
    if any(row["status"] == "relation_wrong" for row in best_rows):
        error_tags.append("前后关系判反")
    # Check if weaving/multi-crossing got collapsed into fewer crossings.
    for name in gt_inter:
        gt_cnt = gt_summary_map[name]["crossing_count"]
        pred_cnt = sum(1 for it in pred_interactions if it["object_name"] == name)
        if gt_cnt >= 2 and pred_cnt < gt_cnt:
            error_tags.append("镂空/多次穿插漏拆")
            break
    if prior_hallucination is not None and prior_hallucination > 0:
        error_tags.append("无遮挡脑补遮挡")

    return {
        "json_valid": True,
        "intersection_precision": round(precision, 4),
        "intersection_recall": round(recall, 4),
        "intersection_f1": round(f1, 4),
        "segment_accuracy": round(seg_acc, 4),
        "object_overall_accuracy": round(obj_overall_acc, 4),
        "intersected_object_overall_accuracy": round(inter_obj_overall_acc, 4),
        "sequence_exact_match": exact_fwd,
        "sequence_exact_match_dir_inv": exact_inv,
        "sequence_similarity": round(sim_fwd, 4),
        "sequence_similarity_dir_inv": round(max(sim_fwd, sim_rev), 4),
        "continuity_correct": continuity_ok,
        "traversal_direction_match": dir_match,
        "counter_intuitive_accuracy": round(ci_acc, 4) if ci_acc is not None else None,
        "prior_hallucination_rate": round(prior_hallucination, 4) if prior_hallucination is not None else None,
        "false_positives": fp_list,
        "false_negatives": fn_list,
        "error_tags": error_tags,
        "alignment": best_rows,
        "used_reversed": use_rev,
        "pred_normalized_interactions": pred_interactions,
    }


def avg(values: list[float | int | bool | None]) -> float | None:
    clean = [float(v) for v in values if v is not None]
    return round(sum(clean) / len(clean), 4) if clean else None


def evaluate_all() -> dict:
    manifest = json.loads((OUTPUT_ROOT / "manifest.json").read_text(encoding="utf-8"))
    inventory = manifest["object_inventory_shuffled"]
    cases_meta = {c["case_id"]: c for c in manifest["cases"]}
    gt_by_case = {
        c["case_id"]: json.loads((OUTPUT_ROOT / "cases" / c["case_id"] / "gt.json").read_text(encoding="utf-8"))
        for c in manifest["cases"]
    }

    runs_root = OUTPUT_ROOT / "runs"
    case_diffs: list[dict] = []

    if runs_root.exists():
        for model_dir in sorted(p for p in runs_root.iterdir() if p.is_dir()):
            model_name = model_dir.name
            for cond_dir in sorted(p for p in model_dir.iterdir() if p.is_dir()):
                condition = cond_dir.name
                for case_dir in sorted(p for p in cond_dir.iterdir() if p.is_dir()):
                    case_id = case_dir.name
                    if case_id not in gt_by_case:
                        continue
                    pred_path = case_dir / "pred.json"
                    raw_path = case_dir / "raw_response.txt"
                    pred_obj = None
                    if pred_path.is_file():
                        try:
                            pred_obj = json.loads(pred_path.read_text(encoding="utf-8"))
                        except json.JSONDecodeError:
                            pred_obj = None
                    if pred_obj is None and raw_path.is_file():
                        pred_obj = extract_json_from_text(raw_path.read_text(encoding="utf-8"))
                        if pred_obj is not None:
                            pred_path.write_text(json.dumps(pred_obj, ensure_ascii=False, indent=2), encoding="utf-8")

                    scores = score_single_run(gt_by_case[case_id], pred_obj, inventory, condition)
                    meta = {}
                    meta_path = case_dir / "meta.json"
                    if meta_path.is_file():
                        meta = json.loads(meta_path.read_text(encoding="utf-8"))

                    case_diffs.append(
                        {
                            "model": model_name,
                            "condition": condition,
                            "case_id": case_id,
                            "stroke_group": cases_meta[case_id]["stroke_group"],
                            "difficulty_tags": cases_meta[case_id]["difficulty_tags"],
                            "scores": scores,
                            "meta": meta,
                        }
                    )

    # Aggregate by (model, condition).
    by_mc: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in case_diffs:
        by_mc[(row["model"], row["condition"])].append(row)

    condition_summaries: list[dict] = []
    for (model, condition), rows in sorted(by_mc.items()):
        err_counts: dict[str, int] = defaultdict(int)
        for r in rows:
            for tag in r["scores"]["error_tags"]:
                err_counts[tag] += 1

        # Counterfactual sensitivity across paired candidates in the same stroke_group.
        cf_total = 0
        cf_flipped_ok = 0
        if not condition.startswith("stroke"):
            by_group: dict[str, list[dict]] = defaultdict(list)
            for r in rows:
                by_group[r["stroke_group"]].append(r)
            for gid, grows in by_group.items():
                if len(grows) < 2:
                    continue
                for i in range(len(grows)):
                    for j in range(i + 1, len(grows)):
                        ri, rj = grows[i], grows[j]
                        gti = gt_by_case[ri["case_id"]]["ordered_interactions"]
                        gtj = gt_by_case[rj["case_id"]]["ordered_interactions"]
                        if len(gti) != len(gtj):
                            continue
                        # Map gt step -> predicted relation from alignment.
                        def step_pred_rel(row_item: dict) -> dict[int, str | None]:
                            out: dict[int, str | None] = {}
                            for a in row_item["scores"]["alignment"]:
                                if a["gt"] is not None:
                                    out[a["gt"]["step"]] = (
                                        a["pred"]["relation"]
                                        if a["pred"] and a["pred"]["object_name"] == a["gt"]["object_name"]
                                        else None
                                    )
                            return out

                        pi = step_pred_rel(ri)
                        pj = step_pred_rel(rj)
                        for s_i, s_j in zip(gti, gtj):
                            if s_i["object_name"] == s_j["object_name"] and s_i["relation"] != s_j["relation"]:
                                cf_total += 1
                                if pi.get(s_i["step"]) == s_i["relation"] and pj.get(s_j["step"]) == s_j["relation"]:
                                    cf_flipped_ok += 1

        condition_summaries.append(
            {
                "model": model,
                "condition": condition,
                "n_cases": len(rows),
                "json_valid_rate": avg([r["scores"]["json_valid"] for r in rows]),
                "intersection_precision": avg([r["scores"]["intersection_precision"] for r in rows]),
                "intersection_recall": avg([r["scores"]["intersection_recall"] for r in rows]),
                "intersection_f1": avg([r["scores"]["intersection_f1"] for r in rows]),
                "segment_accuracy": avg([r["scores"]["segment_accuracy"] for r in rows]),
                "object_overall_accuracy": avg([r["scores"]["object_overall_accuracy"] for r in rows]),
                "intersected_object_overall_accuracy": avg(
                    [r["scores"]["intersected_object_overall_accuracy"] for r in rows]
                ),
                "sequence_exact_match": avg([r["scores"]["sequence_exact_match"] for r in rows]),
                "sequence_exact_match_dir_inv": avg([r["scores"]["sequence_exact_match_dir_inv"] for r in rows]),
                "sequence_similarity_dir_inv": avg([r["scores"]["sequence_similarity_dir_inv"] for r in rows]),
                "continuity_rate": avg([r["scores"]["continuity_correct"] for r in rows]),
                "counter_intuitive_accuracy": avg([r["scores"]["counter_intuitive_accuracy"] for r in rows]),
                "prior_hallucination_rate": avg([r["scores"]["prior_hallucination_rate"] for r in rows]),
                "counterfactual_sensitivity": round(cf_flipped_ok / cf_total, 4) if cf_total > 0 else None,
                "counterfactual_pairs_checked": cf_total,
                "error_counts": dict(sorted(err_counts.items(), key=lambda kv: -kv[1])),
            }
        )

    # Aggregate by (model, condition, difficulty_tag).
    by_tag: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for row in case_diffs:
        for tag in row["difficulty_tags"]:
            by_tag[(row["model"], row["condition"], tag)].append(row)

    tag_summaries = [
        {
            "model": model,
            "condition": condition,
            "tag": tag,
            "n_cases": len(rows),
            "intersection_f1": avg([r["scores"]["intersection_f1"] for r in rows]),
            "segment_accuracy": avg([r["scores"]["segment_accuracy"] for r in rows]),
            "sequence_similarity_dir_inv": avg([r["scores"]["sequence_similarity_dir_inv"] for r in rows]),
        }
        for (model, condition, tag), rows in sorted(by_tag.items())
    ]

    # Line-width consistency across occlude_3px / occlude_6px / occlude_9px.
    width_consistency: list[dict] = []
    by_model_case: dict[tuple[str, str], dict[str, dict]] = defaultdict(dict)
    for row in case_diffs:
        if row["condition"].startswith("occlude_"):
            by_model_case[(row["model"], row["case_id"])][row["condition"]] = row
    for (model, case_id), cmap in sorted(by_model_case.items()):
        if len(cmap) >= 2:
            seqs = {
                cond: [
                    (it["object_name"], it["relation"])
                    for it in r["scores"].get("pred_normalized_interactions", [])
                ]
                for cond, r in sorted(cmap.items())
            }
            unique_seqs = len({tuple(v) for v in seqs.values()})
            width_consistency.append(
                {
                    "model": model,
                    "case_id": case_id,
                    "conditions": sorted(cmap.keys()),
                    "identical_across_widths": unique_seqs == 1,
                    "segment_accuracy_by_width": {
                        cond: r["scores"]["segment_accuracy"] for cond, r in sorted(cmap.items())
                    },
                }
            )

    summary = {
        "condition_summaries": condition_summaries,
        "tag_summaries": tag_summaries,
        "width_consistency": width_consistency,
        "total_runs": len(case_diffs),
    }

    eval_dir = OUTPUT_ROOT / "evaluation"
    eval_dir.mkdir(parents=True, exist_ok=True)
    (eval_dir / "metrics_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (eval_dir / "case_diffs.json").write_text(
        json.dumps(case_diffs, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # Write CSV table.
    csv_path = eval_dir / "metrics_summary.csv"
    fieldnames = [
        "model",
        "condition",
        "n_cases",
        "json_valid_rate",
        "intersection_precision",
        "intersection_recall",
        "intersection_f1",
        "segment_accuracy",
        "object_overall_accuracy",
        "intersected_object_overall_accuracy",
        "sequence_exact_match_dir_inv",
        "sequence_similarity_dir_inv",
        "continuity_rate",
        "counter_intuitive_accuracy",
        "counterfactual_sensitivity",
        "prior_hallucination_rate",
    ]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in condition_summaries:
            writer.writerow({k: row.get(k) for k in fieldnames})

    # Write human-readable Markdown report.
    def pct(v: float | None) -> str:
        return "-" if v is None else f"{v * 100:.1f}%"

    md_lines = [
        "# Pre-Stage 实验报告：SOTA VLM 笔触-主体空间遮挡感知评测",
        "",
        f"- 场景：`{manifest['scene_id']}`",
        f"- 测试用例数：{len(manifest['cases'])} 条深度候选（覆盖 {len(manifest['stroke_groups'])} 条独立笔触）",
        f"- 已评测运行数：{len(case_diffs)}",
        "",
        "## 1. 分对照组核心指标汇总",
        "",
        "| 模型 | 对照组 | 用例数 | 交互F1 | 段级遮挡准确率 | 物体级准确率(相交) | 序列相似度 | 连续性识别 | 反常识准确率 | 反事实敏感度 | 无遮挡脑补率 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in condition_summaries:
        md_lines.append(
            f"| {row['model']} | `{row['condition']}` | {row['n_cases']} | {pct(row['intersection_f1'])} | "
            f"{pct(row['segment_accuracy'])} | {pct(row['intersected_object_overall_accuracy'])} | "
            f"{pct(row['sequence_similarity_dir_inv'])} | {pct(row['continuity_rate'])} | "
            f"{pct(row['counter_intuitive_accuracy'])} | {pct(row['counterfactual_sensitivity'])} | "
            f"{pct(row['prior_hallucination_rate'])} |"
        )

    if width_consistency:
        md_lines.extend(
            [
                "",
                "## 2. 笔触线宽对照（3px vs 6px vs 9px）",
                "",
                "| 用例 | 跨线宽结论完全一致 | 各线宽段级准确率 |",
                "|---|---|---|",
            ]
        )
        for wc in width_consistency:
            acc_str = ", ".join(f"`{k}`: {pct(v)}" for k, v in wc["segment_accuracy_by_width"].items())
            md_lines.append(
                f"| `{wc['case_id']}` | {'是' if wc['identical_across_widths'] else '否'} | {acc_str} |"
            )

    if condition_summaries:
        md_lines.extend(["", "## 3. 高频错误归因统计", ""])
        for row in condition_summaries:
            errs = ", ".join(f"{k}({v})" for k, v in row["error_counts"].items()) or "无"
            md_lines.append(f"- **{row['model']} / `{row['condition']}`**：{errs}")

    (eval_dir / "report.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print(f"Evaluated {len(case_diffs)} runs -> {eval_dir}")
    return summary


if __name__ == "__main__":
    evaluate_all()
