"""Build offline-ready static HTML experiment viewer for Pre-Stage results.

Outputs to C:\\Users\\78324\\Desktop\\experiments\\pre_stage\\web\\:
- index.html   (zero external CDN dependencies; works via double-click file://)
- data.js      (embeds manifest, GTs, metrics, and case diffs without CORS issues)
- assets/      (copied PNGs referenced via relative paths so web/ is self-contained)
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from evaluate import OUTPUT_ROOT, evaluate_all

WEB_DIR = OUTPUT_ROOT / "web"

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>ContextStroke 实验结果看板 — Pre-Stage VLM 遮挡感知评测</title>
<style>
  :root {
    --bg: #0f1115;
    --panel: #171a21;
    --panel-2: #1f242e;
    --border: #2c3342;
    --text: #eceff4;
    --muted: #9aa4b2;
    --accent: #f0a202;
    --green: #22c55e;
    --red: #f43f5e;
    --amber: #f59e0b;
    --blue: #38bdf8;
    --purple: #a855f7;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
  }
  header {
    position: sticky;
    top: 0;
    z-index: 30;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    padding: 12px 24px;
    background: rgba(15, 17, 21, 0.94);
    backdrop-filter: blur(8px);
    border-bottom: 1px solid var(--border);
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 10px;
    font-weight: 700;
    font-size: 16px;
  }
  .brand .dot {
    width: 10px;
    height: 10px;
    border-radius: 50%;
    background: var(--accent);
  }
  .stage-tabs {
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
  }
  .stage-tab {
    padding: 6px 12px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--panel);
    color: var(--muted);
    font-size: 13px;
    cursor: pointer;
  }
  .stage-tab.active {
    background: var(--accent);
    color: #141414;
    border-color: var(--accent);
    font-weight: 650;
  }
  .stage-tab.disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }
  main {
    width: 100%;
    max-width: min(96vw, 2200px);
    margin: 0 auto;
    padding: 20px 24px 60px;
  }
  h2 {
    margin: 24px 0 12px;
    font-size: 17px;
    font-weight: 650;
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .subtitle {
    color: var(--muted);
    font-size: 13px;
    margin-bottom: 16px;
  }
  .kpi-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(195px, 1fr));
    gap: 12px;
    margin-bottom: 20px;
  }
  .card {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 16px;
  }
  .kpi-label {
    font-size: 12px;
    color: var(--muted);
  }
  .kpi-value {
    font-size: 26px;
    font-weight: 700;
    margin-top: 4px;
    color: var(--text);
  }
  .kpi-sub {
    font-size: 12px;
    color: var(--muted);
    margin-top: 4px;
  }
  .table-wrap {
    overflow-x: auto;
    border-radius: 12px;
    border: 1px solid var(--border);
    background: var(--panel);
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
  }
  th, td {
    padding: 10px 12px;
    border-bottom: 1px solid var(--border);
    text-align: left;
    vertical-align: middle;
  }
  th {
    background: var(--panel-2);
    color: var(--muted);
    font-weight: 600;
    white-space: nowrap;
  }
  tr:last-child td { border-bottom: none; }
  tbody tr.clickable:hover {
    background: rgba(240, 162, 2, 0.08);
    cursor: pointer;
  }
  .pill {
    display: inline-block;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 600;
    margin: 2px 3px 2px 0;
    border: 1px solid transparent;
    white-space: nowrap;
  }
  .pill-tag { background: #232938; color: #cbd5e1; border-color: #364156; }
  .pill-ok { background: rgba(34, 197, 94, 0.16); color: #86efac; border-color: rgba(34, 197, 94, 0.35); }
  .pill-warn { background: rgba(245, 158, 11, 0.16); color: #fcd34d; border-color: rgba(245, 158, 11, 0.35); }
  .pill-bad { background: rgba(244, 63, 94, 0.16); color: #fda4af; border-color: rgba(244, 63, 94, 0.35); }
  .pill-info { background: rgba(56, 189, 248, 0.15); color: #7dd3fc; border-color: rgba(56, 189, 248, 0.35); }
  .pill-extra { background: rgba(168, 85, 247, 0.16); color: #d8b4fe; border-color: rgba(168, 85, 247, 0.35); }
  .filters {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    align-items: center;
    margin-bottom: 14px;
  }
  select, button.btn {
    background: var(--panel-2);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 13px;
    cursor: pointer;
  }
  button.btn.active {
    background: var(--accent);
    color: #141414;
    border-color: var(--accent);
    font-weight: 650;
  }
  .thumb {
    width: 112px;
    height: 74px;
    object-fit: cover;
    border-radius: 6px;
    border: 1px solid var(--border);
    display: block;
  }
  .grid-2 {
    display: grid;
    grid-template-columns: 1.15fr 1fr;
    gap: 18px;
    align-items: start;
  }
  @media (max-width: 1080px) {
    .grid-2 { grid-template-columns: 1fr; }
  }
  .inspector {
    margin-top: 20px;
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 18px;
  }
  .inspector-head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding-bottom: 12px;
    border-bottom: 1px solid var(--border);
    margin-bottom: 14px;
  }
  .img-stage {
    position: relative;
    background: #090b0f;
    border: 1px solid var(--border);
    border-radius: 10px;
    overflow: hidden;
    cursor: zoom-in;
  }
  .img-stage img {
    width: 100%;
    display: block;
  }
  .img-bar {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 10px;
  }
  .img-bar button {
    padding: 5px 10px;
    font-size: 12px;
  }
  .seq-line {
    font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
    font-size: 12px;
    color: #cbd5e1;
    word-break: break-word;
  }
  details {
    margin-top: 12px;
    background: var(--panel-2);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 8px 12px;
  }
  summary {
    cursor: pointer;
    font-size: 13px;
    font-weight: 600;
    color: var(--accent);
  }
  pre {
    white-space: pre-wrap;
    word-break: break-word;
    font-size: 12px;
    max-height: 360px;
    overflow: auto;
    margin: 8px 0 0;
    color: #dbe3ef;
  }
  .chart-box {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 16px;
    margin-bottom: 18px;
    overflow-x: auto;
  }
  .lightbox {
    position: fixed;
    inset: 0;
    z-index: 100;
    background: rgba(0, 0, 0, 0.92);
    display: none;
    align-items: center;
    justify-content: center;
    padding: 24px;
    cursor: zoom-out;
  }
  .lightbox.open { display: flex; }
  .lightbox img {
    max-width: 96vw;
    max-height: 94vh;
    border-radius: 8px;
    box-shadow: 0 12px 48px rgba(0,0,0,0.7);
  }
  .empty-banner {
    background: rgba(240, 162, 2, 0.1);
    border: 1px solid rgba(240, 162, 2, 0.35);
    color: #fde68a;
    padding: 14px 16px;
    border-radius: 10px;
    font-size: 13px;
    margin-bottom: 16px;
  }
</style>
</head>
<body>
<header>
  <div class="brand"><span class="dot"></span>ContextStroke 实验结果看板</div>
  <div class="stage-tabs">
    <button class="stage-tab active" type="button">Pre-Stage A：VLM 遮挡感知</button>
    <a class="stage-tab" style="text-decoration:none;" href="../../pre_stage_b/web/index.html">Pre-Stage B：全量候选选优</a>
    <button class="stage-tab disabled" type="button" title="后续阶段接入">Stage 0：Prompt 优化</button>
    <button class="stage-tab disabled" type="button" title="后续阶段接入">Stage 1–4：视觉编码与回贴</button>
  </div>
</header>

<main id="app"></main>
<div id="lightbox" class="lightbox" onclick="closeLightbox()"><img id="lightbox-img" src="" alt="放大预览" /></div>

<script src="./data.js"></script>
<script>
const DATA = window.EXPERIMENT_DATA || {};
const COND_LABELS = {
  occlude_3px: "P0-a 真遮挡 (3px)",
  occlude_6px: "线宽对照 真遮挡 (6px)",
  occlude_9px: "线宽对照 真遮挡 (9px)",
  ghost_3px: "P0-b 遮挡可辨 (3px)",
  ghost_6px: "线宽对照 遮挡可辨 (6px)",
  ghost_9px: "线宽对照 遮挡可辨 (9px)",
  clean_occlude_3px: "P0-c 双图原图+遮挡 (3px)",
  stroke_3px: "P0-d 无遮挡纯红线 (3px)",
};

const state = {
  selectedModel: null,
  selectedCondition: "ALL",
  selectedGroup: "ALL",
  selectedTag: "ALL",
  statusFilter: "ALL",
  activeCaseId: null,
  activeRunCondition: null,
  activeImgKey: "occlude_3px",
};

function fmtPct(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return (v * 100).toFixed(1) + "%";
}

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function relBadge(rel) {
  if (rel === "in_front_of") return '<span class="pill pill-ok">前方 in_front_of</span>';
  if (rel === "behind") return '<span class="pill pill-bad">后方 behind</span>';
  if (rel === "weaving") return '<span class="pill pill-warn">穿插 weaving</span>';
  if (rel === "no_intersection") return '<span class="pill pill-tag">无相交</span>';
  return '<span class="pill pill-warn">' + esc(rel || "uncertain") + '</span>';
}

function scoreBadge(acc) {
  if (acc === null || acc === undefined) return '<span class="pill pill-tag">未跑</span>';
  const cls = acc >= 0.999 ? "pill-ok" : acc >= 0.6 ? "pill-warn" : "pill-bad";
  return `<span class="pill ${cls}">${fmtPct(acc)}</span>`;
}

function openLightbox(src) {
  const lb = document.getElementById("lightbox");
  document.getElementById("lightbox-img").src = src;
  lb.classList.add("open");
}
function closeLightbox() {
  document.getElementById("lightbox").classList.remove("open");
}

function renderBarChart(summaries) {
  if (!summaries.length) return "";
  const metrics = [
    { key: "intersection_f1", label: "交互F1", color: "#38bdf8" },
    { key: "segment_accuracy", label: "段级遮挡准确率", color: "#22c55e" },
    { key: "sequence_similarity_dir_inv", label: "序列相似度", color: "#f0a202" },
    { key: "counterfactual_sensitivity", label: "反事实敏感度", color: "#a855f7" },
  ];
  const groupW = 148;
  const padL = 44, padT = 26, chartH = 190, padB = 58;
  const width = Math.max(640, padL + summaries.length * groupW + 30);
  const height = padT + chartH + padB;

  let svg = `<svg width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">`;
  for (let i = 0; i <= 4; i++) {
    const y = padT + chartH - (chartH * i) / 4;
    svg += `<line x1="${padL}" y1="${y}" x2="${width - 16}" y2="${y}" stroke="#2c3342" stroke-dasharray="3,3" />`;
    svg += `<text x="${padL - 8}" y="${y + 4}" fill="#9aa4b2" font-size="11" text-anchor="end">${i * 25}%</text>`;
  }

  summaries.forEach((row, idx) => {
    const gx = padL + idx * groupW + 18;
    metrics.forEach((m, mi) => {
      const val = row[m.key];
      const barW = 22;
      const bx = gx + mi * (barW + 6);
      if (val !== null && val !== undefined) {
        const bh = Math.max(2, val * chartH);
        const by = padT + chartH - bh;
        svg += `<rect x="${bx}" y="${by}" width="${barW}" height="${bh}" rx="4" fill="${m.color}" />`;
        svg += `<text x="${bx + barW / 2}" y="${by - 5}" fill="#e2e8f0" font-size="10" text-anchor="middle">${Math.round(val * 100)}</text>`;
      } else {
        svg += `<text x="${bx + barW / 2}" y="${padT + chartH - 6}" fill="#64748b" font-size="10" text-anchor="middle">—</text>`;
      }
    });
    const label = COND_LABELS[row.condition] || row.condition;
    svg += `<text x="${gx + 52}" y="${padT + chartH + 20}" fill="#cbd5e1" font-size="11" text-anchor="middle">${esc(label)}</text>`;
    svg += `<text x="${gx + 52}" y="${padT + chartH + 36}" fill="#64748b" font-size="10" text-anchor="middle">n=${row.n_cases}</text>`;
  });
  svg += `</svg>`;

  const legend = metrics
    .map((m) => `<span style="display:inline-flex;align-items:center;gap:6px;margin-right:16px;font-size:12px;color:#cbd5e1;"><i style="width:12px;height:12px;border-radius:3px;background:${m.color};display:inline-block;"></i>${m.label}</span>`)
    .join("");
  return `<div class="chart-box"><div style="margin-bottom:10px;">${legend}</div>${svg}</div>`;
}

function render() {
  const manifest = DATA.manifest || { cases: [], stroke_groups: {} };
  const summary = DATA.summary || { condition_summaries: [], tag_summaries: [], width_consistency: [] };
  const diffs = DATA.case_diffs || [];
  const cases = manifest.cases || [];

  const models = [...new Set(diffs.map((d) => d.model))];
  if (!state.selectedModel && models.length) state.selectedModel = models[0];
  if (!state.activeCaseId && cases.length) state.activeCaseId = cases[0].case_id;

  const modelSummaries = summary.condition_summaries.filter(
    (s) => !state.selectedModel || s.model === state.selectedModel
  );
  const modelDiffs = diffs.filter((d) => !state.selectedModel || d.model === state.selectedModel);
  const conditions = [...new Set(modelDiffs.map((d) => d.condition))];
  const allTags = [...new Set(cases.flatMap((c) => c.difficulty_tags || []))];

  const diffMap = new Map();
  modelDiffs.forEach((d) => diffMap.set(`${d.case_id}::${d.condition}`, d));

  // Overall KPIs across primary occlusion conditions (excluding stroke negative control).
  const occRuns = modelDiffs.filter((d) => !d.condition.startsWith("stroke"));
  const strokeRuns = modelDiffs.filter((d) => d.condition.startsWith("stroke"));
  const meanOf = (arr, fn) => {
    const vals = arr.map(fn).filter((v) => v !== null && v !== undefined);
    return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
  };

  let html = "";
  html += `<div class="subtitle">场景：<code>${esc(manifest.scene_id || "living_room")}</code> · 共 ${cases.length} 条深度候选（${Object.keys(manifest.stroke_groups || {}).length} 条独立笔触） · 已完成评测 ${modelDiffs.length} 次${state.selectedModel ? ` · 当前模型：<strong>${esc(state.selectedModel)}</strong>` : ""}</div>`;

  if (!modelDiffs.length) {
    html += `<div class="empty-banner">当前尚未写入 VLM 预测结果（已就绪 ${cases.length} 条用例的 Ground Truth 与多线宽渲染图）。你可以先点击下方任意用例核对真值与渲染效果；完成网页版 Gemini 评测后重新运行 <code>evaluate.py</code> + <code>build_web.py</code> 即可自动填充全部得分与 Diff。</div>`;
  }

  // KPI Cards
  html += `<div class="kpi-grid">
    <div class="card"><div class="kpi-label">遮挡组总体段级准确率</div><div class="kpi-value">${fmtPct(meanOf(occRuns, (r) => r.scores.segment_accuracy))}</div><div class="kpi-sub">不含无遮挡对照组 (n=${occRuns.length})</div></div>
    <div class="card"><div class="kpi-label">交互主体检测 F1</div><div class="kpi-value">${fmtPct(meanOf(occRuns, (r) => r.scores.intersection_f1))}</div><div class="kpi-sub">闭集 11 物体精确检测</div></div>
    <div class="card"><div class="kpi-label">反常识遮挡准确率</div><div class="kpi-value">${fmtPct(meanOf(occRuns, (r) => r.scores.counter_intuitive_accuracy))}</div><div class="kpi-sub">如贴墙挂画后方穿过</div></div>
    <div class="card"><div class="kpi-label">连续性识别率</div><div class="kpi-value">${fmtPct(meanOf(occRuns, (r) => r.scores.continuity_correct ? 1 : 0))}</div><div class="kpi-sub">遮挡断开仍认作单条笔触</div></div>
    <div class="card"><div class="kpi-label">无遮挡脑补率 (P0-d)</div><div class="kpi-value">${fmtPct(meanOf(strokeRuns, (r) => r.scores.prior_hallucination_rate))}</div><div class="kpi-sub">纯红线无遮挡却误判为 behind</div></div>
  </div>`;

  // Condition Summary Chart & Table
  if (modelSummaries.length) {
    html += `<h2>1. 分对照组核心指标对比</h2>`;
    html += renderBarChart(modelSummaries);
    html += `<div class="table-wrap"><table><thead><tr>
      <th>对照组</th><th>用例数</th><th>JSON合法</th><th>交互Precision</th><th>交互Recall</th><th>交互F1</th>
      <th>段级遮挡准确率</th><th>物体级准确率(相交)</th><th>序列相似度</th><th>连续性</th><th>反常识</th><th>反事实敏感度</th><th>无遮挡脑补率</th><th>高频错误归因</th>
    </tr></thead><tbody>`;
    modelSummaries.forEach((s) => {
      const errs = Object.entries(s.error_counts || {})
        .map(([k, v]) => `<span class="pill pill-bad">${esc(k)} ×${v}</span>`)
        .join("") || '<span class="pill pill-ok">无</span>';
      html += `<tr>
        <td><strong>${esc(COND_LABELS[s.condition] || s.condition)}</strong><br><code style="font-size:11px;color:#9aa4b2">${esc(s.condition)}</code></td>
        <td>${s.n_cases}</td>
        <td>${fmtPct(s.json_valid_rate)}</td>
        <td>${fmtPct(s.intersection_precision)}</td>
        <td>${fmtPct(s.intersection_recall)}</td>
        <td><strong>${fmtPct(s.intersection_f1)}</strong></td>
        <td>${scoreBadge(s.segment_accuracy)}</td>
        <td>${fmtPct(s.intersected_object_overall_accuracy)}</td>
        <td>${fmtPct(s.sequence_similarity_dir_inv)}</td>
        <td>${fmtPct(s.continuity_rate)}</td>
        <td>${fmtPct(s.counter_intuitive_accuracy)}</td>
        <td>${fmtPct(s.counterfactual_sensitivity)}</td>
        <td>${fmtPct(s.prior_hallucination_rate)}</td>
        <td>${errs}</td>
      </tr>`;
    });
    html += `</tbody></table></div>`;
  }

  // Line-width consistency table
  const widthRows = (summary.width_consistency || []).filter(
    (w) => !state.selectedModel || w.model === state.selectedModel
  );
  if (widthRows.length) {
    html += `<h2>2. 笔触线宽对照（3px vs 6px vs 9px）</h2>`;
    html += `<div class="table-wrap"><table><thead><tr><th>用例</th><th>跨线宽输出是否完全一致</th><th>3px 段级准确率</th><th>6px 段级准确率</th><th>9px 段级准确率</th></tr></thead><tbody>`;
    widthRows.forEach((w) => {
      const acc = w.segment_accuracy_by_width || {};
      html += `<tr class="clickable" onclick="selectCase('${esc(w.case_id)}', 'occlude_3px')">
        <td><strong>${esc(w.case_id)}</strong></td>
        <td>${w.identical_across_widths ? '<span class="pill pill-ok">完全一致</span>' : '<span class="pill pill-warn">存在差异</span>'}</td>
        <td>${scoreBadge(acc.occlude_3px)}</td>
        <td>${scoreBadge(acc.occlude_6px)}</td>
        <td>${scoreBadge(acc.occlude_9px)}</td>
      </tr>`;
    });
    html += `</tbody></table></div>`;
  }

  // Case Matrix
  html += `<h2>3. 逐用例矩阵（点击任意行查看图文与逐段 Diff）</h2>`;
  html += `<div class="filters">
    ${models.length > 1 ? `<label>模型：<select onchange="state.selectedModel=this.value;render()">${models.map((m) => `<option value="${esc(m)}" ${m===state.selectedModel?"selected":""}>${esc(m)}</option>`).join("")}</select></label>` : ""}
    <label>笔触分组：<select onchange="state.selectedGroup=this.value;render()">
      <option value="ALL">全部笔触组</option>
      ${Object.keys(manifest.stroke_groups || {}).map((g) => `<option value="${esc(g)}" ${g===state.selectedGroup?"selected":""}>${esc(g)}</option>`).join("")}
    </select></label>
    <label>难例类型：<select onchange="state.selectedTag=this.value;render()">
      <option value="ALL">全部类型</option>
      ${allTags.map((t) => `<option value="${esc(t)}" ${t===state.selectedTag?"selected":""}>${esc(t)}</option>`).join("")}
    </select></label>
    <label>筛选状态：<select onchange="state.statusFilter=this.value;render()">
      <option value="ALL" ${state.statusFilter==="ALL"?"selected":""}>全部用例</option>
      <option value="ERRORS" ${state.statusFilter==="ERRORS"?"selected":""}>仅看存在错判</option>
      <option value="PERFECT" ${state.statusFilter==="PERFECT"?"selected":""}>仅看全对</option>
    </select></label>
  </div>`;

  const displayConds = conditions.length ? conditions : ["occlude_3px", "ghost_3px", "clean_occlude_3px", "stroke_3px"];
  const filteredCases = cases.filter((c) => {
    if (state.selectedGroup !== "ALL" && c.stroke_group !== state.selectedGroup) return false;
    if (state.selectedTag !== "ALL" && !(c.difficulty_tags || []).includes(state.selectedTag)) return false;
    if (state.statusFilter !== "ALL" && conditions.length) {
      const cRuns = conditions.map((cond) => diffMap.get(`${c.case_id}::${cond}`)).filter(Boolean);
      const hasErr = cRuns.some((r) => r.scores.segment_accuracy < 0.999 || (r.scores.error_tags || []).length > 0);
      if (state.statusFilter === "ERRORS" && !hasErr) return false;
      if (state.statusFilter === "PERFECT" && (hasErr || !cRuns.length)) return false;
    }
    return true;
  });

  html += `<div class="table-wrap"><table><thead><tr>
    <th>用例</th><th>缩略图</th><th>笔触组 / 标签</th><th>真值交互序列（有序）</th>
    ${displayConds.map((cond) => `<th>${esc(COND_LABELS[cond] || cond)}</th>`).join("")}
  </tr></thead><tbody>`;
  filteredCases.forEach((c) => {
    const activeStyle = c.case_id === state.activeCaseId ? ' style="background:rgba(240,162,2,0.12);"' : "";
    html += `<tr class="clickable"${activeStyle} onclick="selectCase('${esc(c.case_id)}')">
      <td><strong>${esc(c.case_id)}</strong><br><span style="font-size:11px;color:#9aa4b2">${esc(c.source_file)}</span></td>
      <td><img class="thumb" src="./assets/cases/${esc(c.case_id)}/occlude_3px.png" alt="${esc(c.case_id)}" /></td>
      <td><span class="pill pill-info">${esc(c.stroke_group)}</span><br>${(c.difficulty_tags || []).map((t) => `<span class="pill pill-tag">${esc(t)}</span>`).join("")}</td>
      <td><div class="seq-line">${esc(c.gt_sequence_text)}</div></td>
      ${displayConds.map((cond) => {
        const d = diffMap.get(`${c.case_id}::${cond}`);
        if (!d) return '<td><span class="pill pill-tag">未跑</span></td>';
        return `<td onclick="event.stopPropagation();selectCase('${esc(c.case_id)}','${esc(cond)}')">${scoreBadge(d.scores.segment_accuracy)}<br><span style="font-size:11px;color:#9aa4b2">F1 ${fmtPct(d.scores.intersection_f1)}</span></td>`;
      }).join("")}
    </tr>`;
  });
  html += `</tbody></table></div>`;

  // Case Inspector
  const activeCase = cases.find((c) => c.case_id === state.activeCaseId) || cases[0];
  if (activeCase) {
    const cid = activeCase.case_id;
    const caseGt = (DATA.gts || {})[cid] || {};
    const availConds = conditions.filter((cond) => diffMap.has(`${cid}::${cond}`));
    if (!state.activeRunCondition || !availConds.includes(state.activeRunCondition)) {
      state.activeRunCondition = availConds[0] || null;
    }
    const activeRun = state.activeRunCondition ? diffMap.get(`${cid}::${state.activeRunCondition}`) : null;
    const rawBundle = activeRun ? ((DATA.raw_runs || {})[`${activeRun.model}::${activeRun.condition}::${cid}`] || {}) : {};

    const imgModes = [
      ["occlude_3px", "真遮挡 3px"],
      ["occlude_6px", "真遮挡 6px"],
      ["occlude_9px", "真遮挡 9px"],
      ["ghost_3px", "遮挡可辨 3px"],
      ["ghost_6px", "遮挡可辨 6px"],
      ["ghost_9px", "遮挡可辨 9px"],
      ["stroke_3px", "无遮挡纯红线 3px"],
      ["clean", "无笔触原图"],
      ["gt_overlay", "真值分段标注"],
    ];
    const imgSrc = `./assets/cases/${esc(cid)}/${esc(state.activeImgKey)}.png`;

    html += `<div class="inspector" id="inspector">
      <div class="inspector-head">
        <div>
          <strong style="font-size:16px;">用例详情：${esc(cid)}</strong>
          <span class="pill pill-info">${esc(activeCase.stroke_group)}</span>
          ${(activeCase.difficulty_tags || []).map((t) => `<span class="pill pill-tag">${esc(t)}</span>`).join("")}
          <div style="font-size:12px;color:#9aa4b2;margin-top:4px;">来源：${esc(activeCase.source_file)} · 深度带摘要：<code>${esc(activeCase.candidate_summary)}</code> · 遮挡断点数：${activeCase.visible_breaks_count}</div>
        </div>
        <div class="filters" style="margin:0;">
          ${availConds.length ? `<label>查看对照组结果：<select onchange="selectRunCondition(this.value)">${availConds.map((cond) => `<option value="${esc(cond)}" ${cond===state.activeRunCondition?"selected":""}>${esc(COND_LABELS[cond] || cond)}</option>`).join("")}</select></label>` : '<span class="pill pill-tag">尚无该用例的 VLM 预测</span>'}
        </div>
      </div>

      <div class="grid-2">
        <div>
          <div class="img-bar">
            ${imgModes.map(([k, label]) => `<button type="button" class="btn ${state.activeImgKey===k?"active":""}" onclick="state.activeImgKey='${k}';render()">${label}</button>`).join("")}
          </div>
          <div class="img-stage" onclick="openLightbox('${imgSrc}')">
            <img src="${imgSrc}" alt="${esc(cid)} ${esc(state.activeImgKey)}" />
          </div>
          <div style="font-size:12px;color:#9aa4b2;margin-top:6px;">提示：点击图片可全屏放大检查吊灯线、茶几边缘等细小像素。</div>
        </div>

        <div>
          <h3 style="margin:0 0 8px;font-size:14px;">逐段遮挡对齐（Ground Truth vs VLM 预测）</h3>`;

    if (activeRun) {
      const sc = activeRun.scores;
      html += `<div style="margin-bottom:10px;">
        段级准确率 ${scoreBadge(sc.segment_accuracy)}
        交互F1 ${scoreBadge(sc.intersection_f1)}
        连续性 ${sc.continuity_correct ? '<span class="pill pill-ok">识别正确</span>' : '<span class="pill pill-bad">误判断裂</span>'}
        ${sc.used_reversed ? '<span class="pill pill-info">反向对齐</span>' : ""}
        ${(sc.error_tags || []).map((t) => `<span class="pill pill-bad">${esc(t)}</span>`).join("")}
      </div>`;
      html += `<div class="table-wrap"><table><thead><tr><th>状态</th><th>GT 真值</th><th>VLM 预测</th><th>VLM 像素依据</th></tr></thead><tbody>`;
      (sc.alignment || []).forEach((row) => {
        const badge =
          row.status === "exact" ? '<span class="pill pill-ok">正确</span>' :
          row.status === "relation_wrong" ? '<span class="pill pill-bad">前后判反</span>' :
          row.status === "missed" ? '<span class="pill pill-warn">漏检</span>' :
          row.status === "extra" ? '<span class="pill pill-extra">多余/幻觉</span>' :
          '<span class="pill pill-bad">物体错配</span>';
        const gtCell = row.gt ? `#${row.gt.step} <strong>${esc(row.gt.object_name)}</strong> ${relBadge(row.gt.relation)}` : "—";
        const prCell = row.pred ? `#${row.pred.step} <strong>${esc(row.pred.object_name)}</strong> ${relBadge(row.pred.relation)}` : "—";
        const evCell = row.pred ? esc(row.pred.visual_evidence || row.pred.part_detail || "") : "—";
        html += `<tr><td>${badge}</td><td>${gtCell}</td><td>${prCell}</td><td style="font-size:12px;color:#cbd5e1">${evCell}</td></tr>`;
      });
      html += `</tbody></table></div>`;
    } else {
      html += `<div class="table-wrap"><table><thead><tr><th>段号</th><th>物体</th><th>真值前后关系</th><th>真值说明</th></tr></thead><tbody>`;
      (caseGt.ordered_interactions || []).forEach((it) => {
        html += `<tr><td>#${it.step}</td><td><strong>${esc(it.object_name)}</strong></td><td>${relBadge(it.relation)}</td><td style="font-size:12px;color:#cbd5e1">${esc(it.visual_evidence)}</td></tr>`;
      });
      html += `</tbody></table></div>`;
    }

    html += `<details><summary>展开 Ground-Truth JSON</summary><pre>${esc(JSON.stringify(caseGt, null, 2))}</pre></details>`;
    if (rawBundle.pred) {
      html += `<details><summary>展开 VLM 预测 JSON</summary><pre>${esc(JSON.stringify(rawBundle.pred, null, 2))}</pre></details>`;
    }
    if (rawBundle.raw_response) {
      html += `<details><summary>展开 VLM 原始回复文本</summary><pre>${esc(rawBundle.raw_response)}</pre></details>`;
    }
    if (rawBundle.prompt) {
      html += `<details><summary>展开完整评测 Prompt</summary><pre>${esc(rawBundle.prompt)}</pre></details>`;
    }
    html += `</div></div></div>`;
  }

  document.getElementById("app").innerHTML = html;
}

function selectCase(caseId, cond) {
  state.activeCaseId = caseId;
  if (cond) {
    state.activeRunCondition = cond;
    const imgKey = cond === "clean_occlude_3px" ? "occlude_3px" : cond;
    state.activeImgKey = imgKey;
  }
  render();
  document.getElementById("inspector")?.scrollIntoView({ behavior: "smooth", block: "start" });
}

function selectRunCondition(cond) {
  state.activeRunCondition = cond;
  state.activeImgKey = cond === "clean_occlude_3px" ? "occlude_3px" : cond;
  render();
}

window.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeLightbox();
});

render();
</script>
</body>
</html>
"""


def build_web() -> None:
    # Always refresh evaluation metrics first.
    summary = evaluate_all()
    manifest = json.loads((OUTPUT_ROOT / "manifest.json").read_text(encoding="utf-8"))
    eval_dir = OUTPUT_ROOT / "evaluation"
    case_diffs = json.loads((eval_dir / "case_diffs.json").read_text(encoding="utf-8"))

    gts: dict[str, dict] = {}
    assets_cases = WEB_DIR / "assets" / "cases"
    assets_cases.mkdir(parents=True, exist_ok=True)

    for case in manifest["cases"]:
        cid = case["case_id"]
        src_dir = OUTPUT_ROOT / "cases" / cid
        gts[cid] = json.loads((src_dir / "gt.json").read_text(encoding="utf-8"))
        dst_dir = assets_cases / cid
        dst_dir.mkdir(parents=True, exist_ok=True)
        for png in src_dir.glob("*.png"):
            dst_png = dst_dir / png.name
            if not dst_png.exists() or dst_png.stat().st_mtime < png.stat().st_mtime:
                shutil.copy2(png, dst_png)

    raw_runs: dict[str, dict] = {}
    runs_root = OUTPUT_ROOT / "runs"
    if runs_root.exists():
        for item in case_diffs:
            key = f"{item['model']}::{item['condition']}::{item['case_id']}"
            rdir = runs_root / item["model"] / item["condition"] / item["case_id"]
            bundle: dict = {}
            for fname, bkey in (
                ("prompt.txt", "prompt"),
                ("raw_response.txt", "raw_response"),
            ):
                p = rdir / fname
                if p.is_file():
                    bundle[bkey] = p.read_text(encoding="utf-8")
            pred_p = rdir / "pred.json"
            if pred_p.is_file():
                try:
                    bundle["pred"] = json.loads(pred_p.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    bundle["pred"] = None
            raw_runs[key] = bundle

    payload = {
        "manifest": manifest,
        "summary": summary,
        "case_diffs": case_diffs,
        "gts": gts,
        "raw_runs": raw_runs,
    }
    WEB_DIR.mkdir(parents=True, exist_ok=True)
    (WEB_DIR / "data.js").write_text(
        "window.EXPERIMENT_DATA = " + json.dumps(payload, ensure_ascii=False) + ";\n",
        encoding="utf-8",
    )
    (WEB_DIR / "index.html").write_text(HTML_TEMPLATE, encoding="utf-8")
    print(f"Built static experiment viewer -> {WEB_DIR / 'index.html'}")


if __name__ == "__main__":
    build_web()
