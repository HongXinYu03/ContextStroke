"""Build offline-ready static HTML viewer for Pre-Stage B (Full-Candidate Selection)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from evaluate_b import OUTPUT_ROOT, evaluate_all

WEB_DIR = OUTPUT_ROOT / "web"

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>ContextStroke 实验看板 — Pre-Stage B 全量深度候选选优</title>
<style>
  :root {
    --bg: #0f1115; --panel: #171a21; --panel-2: #1f242e; --border: #2c3342;
    --text: #eceff4; --muted: #9aa4b2; --accent: #f0a202;
    --green: #22c55e; --red: #f43f5e; --amber: #f59e0b; --blue: #38bdf8;
  }
  * { box-sizing: border-box; }
  body { margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif; background:var(--bg); color:var(--text); line-height:1.5; }
  header { position:sticky; top:0; z-index:30; display:flex; align-items:center; justify-content:space-between; gap:16px; padding:12px 24px; background:rgba(15,17,21,.95); border-bottom:1px solid var(--border); }
  .brand { font-weight:700; font-size:16px; display:flex; align-items:center; gap:10px; }
  .dot { width:10px; height:10px; border-radius:50%; background:var(--accent); }
  .tabs { display:flex; gap:6px; flex-wrap:wrap; }
  .tab { padding:6px 12px; border-radius:8px; border:1px solid var(--border); background:var(--panel); color:var(--muted); font-size:13px; text-decoration:none; }
  .tab.active { background:var(--accent); color:#141414; border-color:var(--accent); font-weight:650; }
  main { width:100%; max-width:min(96vw,2200px); margin:0 auto; padding:20px 24px 60px; }
  h2 { margin:24px 0 12px; font-size:17px; }
  .sub { color:var(--muted); font-size:13px; margin-bottom:16px; }
  .kpi-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:12px; margin-bottom:18px; }
  .card { background:var(--panel); border:1px solid var(--border); border-radius:12px; padding:14px 16px; }
  .kpi-label { font-size:12px; color:var(--muted); }
  .kpi-val { font-size:26px; font-weight:700; margin-top:4px; }
  .kpi-sub { font-size:12px; color:var(--muted); margin-top:4px; }
  .table-wrap { overflow-x:auto; border-radius:12px; border:1px solid var(--border); background:var(--panel); }
  table { width:100%; border-collapse:collapse; font-size:13px; }
  th, td { padding:10px 12px; border-bottom:1px solid var(--border); text-align:left; vertical-align:middle; }
  th { background:var(--panel-2); color:var(--muted); font-weight:600; white-space:nowrap; }
  tr:last-child td { border-bottom:none; }
  tbody tr.clickable:hover { background:rgba(240,162,2,.08); cursor:pointer; }
  .pill { display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:600; margin:2px 3px 2px 0; border:1px solid transparent; white-space:nowrap; }
  .pill-ok { background:rgba(34,197,94,.16); color:#86efac; border-color:rgba(34,197,94,.35); }
  .pill-bad { background:rgba(244,63,94,.16); color:#fda4af; border-color:rgba(244,63,94,.35); }
  .pill-warn { background:rgba(245,158,11,.16); color:#fcd34d; border-color:rgba(245,158,11,.35); }
  .pill-info { background:rgba(56,189,248,.16); color:#7dd3fc; border-color:rgba(56,189,248,.35); }
  .pill-tag { background:#232938; color:#cbd5e1; border-color:#364156; }
  .chart-box { background:var(--panel); border:1px solid var(--border); border-radius:12px; padding:16px; margin-bottom:16px; overflow-x:auto; }
  .inspector { margin-top:20px; background:var(--panel); border:1px solid var(--border); border-radius:14px; padding:18px; }
  .pick-grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(270px,1fr)); gap:12px; margin-top:12px; }
  .pick-card { background:var(--panel-2); border:1px solid var(--border); border-radius:10px; padding:10px; }
  .pick-card.gold { border-color:var(--green); }
  .pick-card.wrong { border-color:var(--red); }
  .pick-card img { width:100%; border-radius:6px; cursor:zoom-in; display:block; margin:6px 0; }
  .seq { font-family:Consolas,monospace; font-size:11.5px; color:#cbd5e1; }
  details { margin-top:10px; background:var(--panel-2); border:1px solid var(--border); border-radius:8px; padding:8px 12px; }
  summary { cursor:pointer; font-size:13px; font-weight:600; color:var(--accent); }
  pre { white-space:pre-wrap; word-break:break-word; font-size:12px; max-height:360px; overflow:auto; margin:8px 0 0; }
  .lb { position:fixed; inset:0; background:rgba(0,0,0,.92); display:none; align-items:center; justify-content:center; z-index:99; cursor:zoom-out; }
  .lb.open { display:flex; }
  .lb img { max-width:96vw; max-height:94vh; border-radius:8px; }
</style>
</head>
<body>
<header>
  <div class="brand"><span class="dot"></span>ContextStroke 实验结果看板</div>
  <div class="tabs">
    <a class="tab" href="../../pre_stage/web/index.html">Pre-Stage A：VLM 遮挡感知</a>
    <span class="tab active">Pre-Stage B：全量候选选优</span>
    <span class="tab" style="opacity:.45;cursor:not-allowed;" title="后续阶段接入">Stage 0：Prompt 优化</span>
    <span class="tab" style="opacity:.45;cursor:not-allowed;" title="后续阶段接入">Stage 1–4：视觉编码与回贴</span>
  </div>
</header>
<main id="app"></main>
<div id="lb" class="lb" onclick="closeLb()"><img id="lb-img" src="" /></div>
<script src="./data.js"></script>
<script>
const DATA = window.SELECTION_DATA || {};
const COND_LABELS = {
  "S-a": "S-a 独立大图(两轮锦标赛)",
  "S-b": "S-b 参考图+2×3拼图(纯视觉)",
  "S-c": "S-c 拼图+结构化文字(图文联合)",
};
const INTENT_LABELS = {
  intent_free: "无意图(物理合理性)",
  intent_guided: "有意图(语义匹配)",
};
let activeRunKey = null;

function esc(s) { return String(s ?? "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;"); }
function pct(v) { return (v === null || v === undefined) ? "—" : (v * 100).toFixed(1) + "%"; }
function openLb(src) { document.getElementById("lb-img").src = src; document.getElementById("lb").classList.add("open"); }
function closeLb() { document.getElementById("lb").classList.remove("open"); }

function renderChart(summaries) {
  if (!summaries.length) return "";
  const metrics = [
    { key: "top1_accuracy", label: "Top-1 命中率", color: "#22c55e" },
    { key: "top3_accuracy", label: "Top-3 命中率", color: "#38bdf8" },
    { key: "mrr3", label: "MRR@3", color: "#f0a202" },
    { key: "random_top1_baseline", label: "随机基线(Top-1)", color: "#64748b" },
  ];
  const gw = 160, padL = 44, padT = 24, ch = 185, padB = 62;
  const w = Math.max(680, padL + summaries.length * gw + 24);
  const h = padT + ch + padB;
  let svg = `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">`;
  for (let i = 0; i <= 4; i++) {
    const y = padT + ch - (ch * i) / 4;
    svg += `<line x1="${padL}" y1="${y}" x2="${w-16}" y2="${y}" stroke="#2c3342" stroke-dasharray="3,3" />`;
    svg += `<text x="${padL-8}" y="${y+4}" fill="#9aa4b2" font-size="11" text-anchor="end">${i*25}%</text>`;
  }
  summaries.forEach((row, idx) => {
    const gx = padL + idx * gw + 18;
    metrics.forEach((m, mi) => {
      const val = row[m.key];
      const bw = 24, bx = gx + mi * (bw + 6);
      if (val !== null && val !== undefined) {
        const bh = Math.max(2, val * ch), by = padT + ch - bh;
        svg += `<rect x="${bx}" y="${by}" width="${bw}" height="${bh}" rx="4" fill="${m.color}" />`;
        svg += `<text x="${bx+bw/2}" y="${by-5}" fill="#e2e8f0" font-size="10" text-anchor="middle">${Math.round(val*100)}</text>`;
      }
    });
    svg += `<text x="${gx+58}" y="${padT+ch+20}" fill="#e2e8f0" font-size="11" text-anchor="middle">${esc(row.condition)}</text>`;
    svg += `<text x="${gx+58}" y="${padT+ch+36}" fill="#9aa4b2" font-size="10" text-anchor="middle">${esc(INTENT_LABELS[row.intent_mode] || row.intent_mode)}</text>`;
  });
  svg += "</svg>";
  const legend = metrics.map(m => `<span style="display:inline-flex;align-items:center;gap:6px;margin-right:16px;font-size:12px;"><i style="width:12px;height:12px;border-radius:3px;background:${m.color};display:inline-block;"></i>${m.label}</span>`).join("");
  return `<div class="chart-box"><div style="margin-bottom:10px;">${legend}</div>${svg}</div>`;
}

function render() {
  const manifest = DATA.manifest || { strokes: [] };
  const summary = DATA.summary || { summaries: [] };
  const records = DATA.records || [];
  const rawRuns = DATA.raw_runs || {};
  const activeStrokes = (manifest.strokes || []).filter(s => s.active !== false);
  const strokeMap = Object.fromEntries(activeStrokes.map(s => [s.stroke_id, s]));

  if (!activeRunKey && records.length) {
    const r0 = records[0];
    activeRunKey = `${r0.condition}::${r0.intent_mode}::${r0.stroke_id}::${r0.perm}`;
  }

  const mean = (arr, fn) => {
    const vs = arr.map(fn).filter(v => v !== null && v !== undefined);
    return vs.length ? vs.reduce((a,b) => a+b, 0) / vs.length : null;
  };

  let html = `<div class="sub">场景：<code>${esc(manifest.scene_id || "living_room")}</code> · 线宽：<code>6px</code> · 有效笔触：${activeStrokes.map(s => `${s.stroke_id}(N=${s.num_candidates})`).join(" / ")} · 已完成运行：${records.length} 次</div>`;

  html += `<div class="kpi-grid">
    <div class="card"><div class="kpi-label">总体 Top-1 命中率</div><div class="kpi-val">${pct(mean(records, r => r.top1_hit ? 1 : 0))}</div><div class="kpi-sub">随机基线 ${pct(mean(records, r => r.random_top1_baseline))}</div></div>
    <div class="card"><div class="kpi-label">总体 Top-3 命中率</div><div class="kpi-val">${pct(mean(records, r => r.top3_hit ? 1 : 0))}</div><div class="kpi-sub">前 3 名包含 Gold</div></div>
    <div class="card"><div class="kpi-label">平均 MRR@3</div><div class="kpi-val">${pct(mean(records, r => r.mrr3))}</div><div class="kpi-sub">首个 Gold 排名倒数均值</div></div>
    <div class="card"><div class="kpi-label">无意图 Top-1</div><div class="kpi-val">${pct(mean(records.filter(r => r.intent_mode==="intent_free"), r => r.top1_hit ? 1 : 0))}</div><div class="kpi-sub">纯三维物理合理性</div></div>
    <div class="card"><div class="kpi-label">有意图 Top-1</div><div class="kpi-val">${pct(mean(records.filter(r => r.intent_mode==="intent_guided"), r => r.top1_hit ? 1 : 0))}</div><div class="kpi-sub">带 1 句绘画意图约束</div></div>
  </div>`;

  if (summary.summaries.length) {
    html += `<h2>1. 分对照组 × 任务设定核心指标对比</h2>`;
    html += renderChart(summary.summaries);
    html += `<div class="table-wrap"><table><thead><tr>
      <th>对照组</th><th>任务设定</th><th>运行数</th><th>Top-1 命中率</th><th>随机基线</th><th>Top-3 命中率</th><th>MRR@3</th><th>换序同选率</th><th>换序双命中率</th>
    </tr></thead><tbody>`;
    summary.summaries.forEach(s => {
      html += `<tr>
        <td><strong>${esc(COND_LABELS[s.condition] || s.condition)}</strong></td>
        <td><span class="pill pill-info">${esc(INTENT_LABELS[s.intent_mode] || s.intent_mode)}</span></td>
        <td>${s.n_runs}</td>
        <td><span class="pill ${s.top1_accuracy >= 0.6 ? "pill-ok" : s.top1_accuracy >= 0.3 ? "pill-warn" : "pill-bad"}">${pct(s.top1_accuracy)}</span></td>
        <td>${pct(s.random_top1_baseline)}</td>
        <td><strong>${pct(s.top3_accuracy)}</strong></td>
        <td>${pct(s.mrr3)}</td>
        <td>${pct(s.perm_exact_consistency)}</td>
        <td>${pct(s.perm_both_gold_rate)}</td>
      </tr>`;
    });
    html += `</tbody></table></div>`;
  }

  html += `<h2>2. 逐次运行详情矩阵（点击任意行对比选中候选 vs Gold）</h2>`;
  html += `<div class="table-wrap"><table><thead><tr>
    <th>对照组</th><th>设定</th><th>笔触 (N)</th><th>排列</th><th>VLM 首选</th><th>Top-1</th><th>Top-3</th><th>VLM Top-3</th><th>Gold 集合</th><th>选中候选真实遮挡序列</th>
  </tr></thead><tbody>`;
  records.forEach(r => {
    const key = `${r.condition}::${r.intent_mode}::${r.stroke_id}::${r.perm}`;
    const bg = key === activeRunKey ? ' style="background:rgba(240,162,2,.12);"' : "";
    html += `<tr class="clickable"${bg} onclick="selectRun('${esc(key)}')">
      <td><strong>${esc(r.condition)}</strong></td>
      <td>${esc(INTENT_LABELS[r.intent_mode] || r.intent_mode)}</td>
      <td><code>${esc(r.stroke_id)}</code> (${r.num_candidates})</td>
      <td><code>${esc(r.perm)}</code></td>
      <td><strong>${esc(r.best_cand || "—")}</strong> <span style="color:#9aa4b2">(${esc(r.best_option || "")})</span></td>
      <td>${r.top1_hit ? '<span class="pill pill-ok">命中</span>' : '<span class="pill pill-bad">未中</span>'}</td>
      <td>${r.top3_hit ? '<span class="pill pill-ok">命中</span>' : '<span class="pill pill-bad">未中</span>'}</td>
      <td><code>${esc((r.top3_cands || []).join(", "))}</code></td>
      <td style="max-width:260px;white-space:normal;word-break:break-word;"><code>${esc((r.gold_cands || []).join(", "))}</code></td>
      <td class="seq">${esc(r.best_cand_occlusion)}</td>
    </tr>`;
  });
  html += `</tbody></table></div>`;

  // Inspector
  const activeRun = records.find(r => `${r.condition}::${r.intent_mode}::${r.stroke_id}::${r.perm}` === activeRunKey);
  if (activeRun) {
    const st = strokeMap[activeRun.stroke_id];
    const candMap = Object.fromEntries((st?.candidates || []).map(c => [c.cand_id, c]));
    const goldSet = new Set(activeRun.gold_cands || []);
    const raw = rawRuns[`${activeRun.model}::${activeRunKey}`] || {};

    html += `<div class="inspector" id="inspector">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;border-bottom:1px solid var(--border);padding-bottom:10px;">
        <div>
          <strong style="font-size:16px;">${esc(activeRun.condition)} · ${esc(INTENT_LABELS[activeRun.intent_mode])} · ${esc(activeRun.stroke_id)} (${esc(activeRun.perm)})</strong>
          ${activeRun.top1_hit ? '<span class="pill pill-ok">Top-1 命中</span>' : '<span class="pill pill-bad">Top-1 未命中</span>'}
          <a class="pill pill-info" style="text-decoration:none;margin-left:4px;" href="../overview.html#${esc(activeRun.stroke_id)}">查看 ${esc(activeRun.stroke_id)} 全部 ${activeRun.num_candidates} 个候选（含 Gold 标注）→</a>
          ${activeRun.intent_mode === "intent_guided" ? `<div style="font-size:13px;color:#fcd34d;margin-top:4px;">绘画意图：「${esc(st?.annotations?.intent_guided_prompt || "")}」</div>` : ""}
        </div>
        <div style="font-size:12px;color:var(--muted);">VLM 选优总结：${esc(activeRun.selection_rationale)}</div>
      </div>

      <h3 style="font-size:14px;margin:14px 0 6px;">参考图 + VLM 选出的 Top-3 候选 vs 典型 Gold 候选</h3>
      <div class="pick-grid">
        <div class="pick-card">
          <div><strong>参考图：完整无遮挡笔触 (6px)</strong></div>
          <img src="./assets/strokes/${esc(activeRun.stroke_id)}/stroke_6px.png" onclick="openLb(this.src)" />
          <div class="seq">全量候选数：${activeRun.num_candidates} · Gold：${esc(activeRun.gold_cands.join(", "))}</div>
        </div>
        ${(activeRun.top3_cands || []).map((cid, idx) => {
          const isGold = goldSet.has(cid);
          const cm = candMap[cid] || {};
          const ev = (activeRun.top3_eval || [])[idx] || {};
          return `<div class="pick-card ${isGold ? "gold" : "wrong"}">
            <div><strong>VLM 第 ${idx+1} 名：${esc(cid)}</strong> ${isGold ? '<span class="pill pill-ok">Gold</span>' : '<span class="pill pill-bad">非 Gold</span>'}</div>
            <img src="./assets/strokes/${esc(activeRun.stroke_id)}/candidates/${esc(cid)}.png" onclick="openLb(this.src)" />
            <div class="seq"><strong>真实遮挡：</strong>${esc(cm.occlusion_text || "")}</div>
            ${ev.perceived_behavior ? `<div style="font-size:12px;color:#cbd5e1;margin-top:4px;"><strong>VLM 认为：</strong>${esc(ev.perceived_behavior)}</div>` : ""}
            ${ev.reason ? `<div style="font-size:12px;color:#9aa4b2;margin-top:2px;"><strong>理由：</strong>${esc(ev.reason)}</div>` : ""}
          </div>`;
        }).join("")}
        ${(activeRun.gold_cands || []).filter(cid => !(activeRun.top3_cands || []).includes(cid)).slice(0, 2).map(cid => {
          const cm = candMap[cid] || {};
          return `<div class="pick-card gold">
            <div><strong>未入 Top-3 的 Gold 候选：${esc(cid)}</strong> <span class="pill pill-ok">Gold</span></div>
            <img src="./assets/strokes/${esc(activeRun.stroke_id)}/candidates/${esc(cid)}.png" onclick="openLb(this.src)" />
            <div class="seq"><strong>真实遮挡：</strong>${esc(cm.occlusion_text || "")}</div>
          </div>`;
        }).join("")}
      </div>

      ${raw.pred ? `<details><summary>展开 VLM 完整预测 JSON</summary><pre>${esc(JSON.stringify(raw.pred, null, 2))}</pre></details>` : ""}
      ${raw.prompt ? `<details><summary>展开本次发送的完整 Prompt</summary><pre>${esc(raw.prompt)}</pre></details>` : ""}
    </div>`;
  }

  document.getElementById("app").innerHTML = html;
}

function selectRun(key) {
  activeRunKey = key;
  render();
  document.getElementById("inspector")?.scrollIntoView({ behavior: "smooth", block: "start" });
}
window.addEventListener("keydown", e => { if (e.key === "Escape") closeLb(); });
render();
</script>
</body>
</html>
"""


def build_web() -> None:
    summary = evaluate_all()
    manifest = json.loads((OUTPUT_ROOT / "manifest.json").read_text(encoding="utf-8"))
    eval_dir = OUTPUT_ROOT / "evaluation"
    records = json.loads((eval_dir / "run_records.json").read_text(encoding="utf-8"))

    # Copy active stroke assets into web/assets/strokes/ for portability.
    assets_root = WEB_DIR / "assets" / "strokes"
    for st in manifest["strokes"]:
        if not st.get("active", True):
            continue
        sid = st["stroke_id"]
        src_sdir = OUTPUT_ROOT / "strokes" / sid
        dst_sdir = assets_root / sid
        (dst_sdir / "candidates").mkdir(parents=True, exist_ok=True)
        for fname in ("stroke_6px.png", "clean.png"):
            src = src_sdir / fname
            dst = dst_sdir / fname
            if src.is_file() and (not dst.exists() or dst.stat().st_mtime < src.stat().st_mtime):
                shutil.copy2(src, dst)
        for png in (src_sdir / "candidates").glob("*.png"):
            dst = dst_sdir / "candidates" / png.name
            if not dst.exists() or dst.stat().st_mtime < png.stat().st_mtime:
                shutil.copy2(png, dst)

    raw_runs: dict[str, dict] = {}
    runs_root = OUTPUT_ROOT / "runs"
    for r in records:
        key = f"{r['model']}::{r['condition']}::{r['intent_mode']}::{r['stroke_id']}::{r['perm']}"
        rdir = runs_root / r["model"] / r["condition"] / r["intent_mode"] / r["stroke_id"] / r["perm"]
        bundle: dict = {}
        if (rdir / "prompt.txt").is_file():
            bundle["prompt"] = (rdir / "prompt.txt").read_text(encoding="utf-8")
        if (rdir / "pred.json").is_file():
            try:
                bundle["pred"] = json.loads((rdir / "pred.json").read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                bundle["pred"] = None
        raw_runs[key] = bundle

    WEB_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "manifest": manifest,
        "summary": summary,
        "records": records,
        "raw_runs": raw_runs,
    }
    (WEB_DIR / "data.js").write_text(
        "window.SELECTION_DATA = " + json.dumps(payload, ensure_ascii=False) + ";\n",
        encoding="utf-8",
    )
    (WEB_DIR / "index.html").write_text(HTML_TEMPLATE, encoding="utf-8")
    print(f"Built Pre-Stage B static viewer -> {WEB_DIR / 'index.html'}")


if __name__ == "__main__":
    build_web()
