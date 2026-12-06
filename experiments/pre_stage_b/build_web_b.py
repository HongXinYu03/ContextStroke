"""Build offline-ready static HTML viewer for Pre-Stage B (Full-Candidate Selection)."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from evaluate_b import OUTPUT_ROOT, evaluate_all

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
  .legend-bar { display:flex; gap:8px; flex-wrap:wrap; align-items:center; padding:10px 14px; margin-bottom:16px; background:var(--panel); border:1px solid var(--border); border-radius:10px; font-size:12px; }
  .swatch-chip { display:inline-flex; align-items:center; gap:6px; padding:3px 8px; border-radius:999px; background:var(--panel-2); border:1px solid #303848; }
  .swatch-chip i { width:12px; height:12px; border-radius:3px; display:inline-block; }
  .toggle-btn { padding:5px 10px; border-radius:8px; border:1px solid #364156; background:var(--panel-2); color:var(--text); font-size:12px; cursor:pointer; }
  .toggle-btn.active { border-color:var(--accent); color:var(--accent); }
  .perm-box { margin-top:10px; padding:8px 10px; background:var(--panel-2); border:1px solid var(--border); border-radius:8px; }
  .perm-head { display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; font-size:11.5px; color:var(--muted); margin-bottom:6px; }
  .perm-legend { display:flex; gap:10px; flex-wrap:wrap; font-size:11px; }
  .perm-legend span { display:inline-flex; align-items:center; gap:4px; }
  .perm-legend i { width:8px; height:8px; border-radius:2px; display:inline-block; }
  .perm-pages { display:flex; flex-wrap:wrap; gap:6px; align-items:center; }
  .perm-page { display:inline-flex; flex-wrap:wrap; align-items:center; gap:3px; padding:2px 5px; border-radius:6px; background:rgba(15,17,21,.55); border:1px solid #262d3b; }
  .perm-page-tag { font-size:10px; color:#64748b; font-weight:700; margin-right:2px; }
  .perm-chip { display:inline-flex; align-items:center; gap:2px; padding:1px 5px; border-radius:4px; font-family:Consolas,Menlo,monospace; font-size:11px; line-height:1.4; border:1px solid #2c3342; background:#171a21; color:#9aa4b2; cursor:pointer; }
  .perm-chip:hover { border-color:var(--accent); color:var(--text); }
  .perm-chip.is-finalist { border-color:rgba(56,189,248,.45); color:#bae6fd; }
  .perm-chip.is-gold { background:rgba(34,197,94,.14); border-color:rgba(34,197,94,.55); color:#86efac; }
  .perm-chip.is-pick-wrong { background:rgba(244,63,94,.18); border-color:#f43f5e; color:#fda4af; font-weight:700; }
  .perm-chip.is-pick-gold { background:rgba(34,197,94,.28); border-color:#f0a202; color:#fef08a; font-weight:700; }
  .perm-rank { font-size:10px; font-family:sans-serif; }
  .sec-head { display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; margin:24px 0 12px; }
  .sec-head h2 { margin:0; }
  .cond-group { margin-bottom:10px; border:1px solid var(--border); border-radius:12px; background:var(--panel); overflow:hidden; }
  .cond-group-bar { width:100%; display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; padding:11px 14px; background:var(--panel-2); border:0; color:var(--text); font:inherit; text-align:left; cursor:pointer; }
  .cond-group-bar:hover { background:#252b38; }
  .cond-group-left { display:flex; align-items:center; gap:8px; font-size:13.5px; }
  .cond-caret { display:inline-block; width:14px; color:var(--accent); font-size:12px; text-align:center; }
  .cond-group-stats { display:flex; align-items:center; gap:6px; flex-wrap:wrap; font-size:12px; }
  .cond-group-body { border-top:1px solid var(--border); overflow-x:auto; }
  .th-filter { display:flex; align-items:center; gap:5px; }
  .th-select { padding:2px 6px; border-radius:6px; border:1px solid #364156; background:var(--panel); color:var(--text); font-size:11.5px; font-weight:500; cursor:pointer; }
  .th-select.active { border-color:var(--accent); color:var(--accent); }
  .filter-bar { display:flex; align-items:center; gap:8px; flex-wrap:wrap; padding:8px 12px; margin-bottom:10px; border:1px solid var(--border); border-radius:10px; background:var(--panel); font-size:12px; color:var(--muted); }
  .filter-bar label { display:inline-flex; align-items:center; gap:5px; }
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
    <a class="tab" href="../overview.html">全量候选图库 &amp; Gold 标注</a>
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
  "S-d": "S-d 拼图+纯色crop",
  "S-e": "S-e 拼图+纯色crop + 结构化文字",
};
const INTENT_LABELS = {
  intent_free: "无意图(物理合理性)",
  intent_guided: "有意图(语义匹配)",
};
let activeRunKey = null;
let inspectorVisual = null;
const openGroups = {};
const COND_ORDER = ["S-a", "S-b", "S-c", "S-d", "S-e"];
const filters = { condition: "ALL", intent: "ALL", stroke: "ALL", perm: "ALL" };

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

  if ((manifest.color_legend_shuffled || []).length) {
    html += `<div class="legend-bar"><strong>S-d / S-e 纯色 Mask 色卡（非深度排序）：</strong>${manifest.color_legend_shuffled.map(item => `<span class="swatch-chip"><i style="background:${esc(item.hex)};"></i>${esc(item.object_name)} (${esc(item.color_name)})</span>`).join("")}</div>`;
  }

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

  const allConds = [...new Set(records.map(r => r.condition))].sort((a, b) => {
    const ia = COND_ORDER.indexOf(a);
    const ib = COND_ORDER.indexOf(b);
    if (ia !== -1 || ib !== -1) return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
    return a.localeCompare(b);
  });
  const allIntents = [...new Set(records.map(r => r.intent_mode))];
  const allStrokes = [...new Set(records.map(r => r.stroke_id))].sort();
  const allPerms = [...new Set(records.map(r => r.perm))].sort();

  const hasFilter = Object.values(filters).some(v => v !== "ALL");
  const filteredRecords = records.filter(r =>
    (filters.condition === "ALL" || r.condition === filters.condition) &&
    (filters.intent === "ALL" || r.intent_mode === filters.intent) &&
    (filters.stroke === "ALL" || r.stroke_id === filters.stroke) &&
    (filters.perm === "ALL" || r.perm === filters.perm)
  );

  const condGroupsMap = {};
  filteredRecords.forEach(r => {
    (condGroupsMap[r.condition] ||= []).push(r);
  });
  const orderedConds = Object.keys(condGroupsMap).sort((a, b) => {
    const ia = COND_ORDER.indexOf(a);
    const ib = COND_ORDER.indexOf(b);
    if (ia !== -1 || ib !== -1) return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
    return a.localeCompare(b);
  });
  if (allConds.length && Object.keys(openGroups).length === 0) {
    const activeCond = activeRunKey ? activeRunKey.split("::")[0] : allConds[0];
    allConds.forEach(c => { openGroups[c] = (c === activeCond); });
  }

  const buildSelect = (key, options, labelFn) => {
    const val = filters[key];
    const cls = val !== "ALL" ? "th-select active" : "th-select";
    const optsHtml = `<option value="ALL"${val === "ALL" ? " selected" : ""}>全部</option>` +
      options.map(o => `<option value="${esc(o)}"${val === o ? " selected" : ""}>${esc(labelFn ? labelFn(o) : o)}</option>`).join("");
    return `<select class="${cls}" onchange="setFilter('${key}', this.value)">${optsHtml}</select>`;
  };

  html += `<div class="sec-head">
    <h2>2. 逐次运行详情矩阵（按对照组折叠 · 支持多列筛选）</h2>
    <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
      <span class="pill pill-tag">显示 ${filteredRecords.length} / ${records.length} 条</span>
      ${hasFilter ? `<button class="toggle-btn active" type="button" onclick="resetFilters()">重置筛选</button>` : ""}
      <button class="toggle-btn" type="button" onclick="setAllGroups(true)">全部展开</button>
      <button class="toggle-btn" type="button" onclick="setAllGroups(false)">全部收起</button>
    </div>
  </div>`;

  html += `<div class="filter-bar">
    <strong>快速筛选：</strong>
    <label>对照组 ${buildSelect("condition", allConds, c => COND_LABELS[c] || c)}</label>
    <label>设定 ${buildSelect("intent", allIntents, i => INTENT_LABELS[i] || i)}</label>
    <label>笔触 ${buildSelect("stroke", allStrokes)}</label>
    <label>排列 ${buildSelect("perm", allPerms)}</label>
  </div>`;

  if (!orderedConds.length) {
    html += `<div class="card" style="color:var(--muted);text-align:center;">当前筛选条件下无匹配运行记录。</div>`;
  }

  orderedConds.forEach(cond => {
    const rows = condGroupsMap[cond];
    const isOpen = !!openGroups[cond];
    const top1Hits = rows.filter(r => r.top1_hit).length;
    const top3Hits = rows.filter(r => r.top3_hit).length;
    const top1Rate = rows.length ? top1Hits / rows.length : 0;
    const freeRows = rows.filter(r => r.intent_mode === "intent_free");
    const guidedRows = rows.filter(r => r.intent_mode === "intent_guided");
    const freeTop1 = mean(freeRows, r => r.top1_hit ? 1 : 0);
    const guidedTop1 = mean(guidedRows, r => r.top1_hit ? 1 : 0);

    html += `<div class="cond-group">
      <button class="cond-group-bar" type="button" onclick="toggleGroup('${esc(cond)}')">
        <span class="cond-group-left">
          <span class="cond-caret">${isOpen ? "▾" : "▸"}</span>
          <strong>${esc(COND_LABELS[cond] || cond)}</strong>
          <span class="pill pill-tag">${rows.length} 次运行</span>
        </span>
        <span class="cond-group-stats">
          <span class="pill ${top1Rate >= 0.5 ? "pill-ok" : top1Rate >= 0.25 ? "pill-warn" : "pill-bad"}">Top-1 ${pct(top1Rate)} (${top1Hits}/${rows.length})</span>
          <span class="pill pill-info">Top-3 ${pct(rows.length ? top3Hits / rows.length : 0)} (${top3Hits}/${rows.length})</span>
          ${freeRows.length ? `<span class="pill pill-tag">无意图 ${pct(freeTop1)}</span>` : ""}
          ${guidedRows.length ? `<span class="pill pill-tag">有意图 ${pct(guidedTop1)}</span>` : ""}
        </span>
      </button>`;

    if (isOpen) {
      html += `<div class="cond-group-body"><table><thead><tr>
        <th><span class="th-filter">对照组 ${buildSelect("condition", allConds)}</span></th>
        <th><span class="th-filter">设定 ${buildSelect("intent", allIntents, i => INTENT_LABELS[i] || i)}</span></th>
        <th><span class="th-filter">笔触 ${buildSelect("stroke", allStrokes)}</span></th>
        <th><span class="th-filter">排列 ${buildSelect("perm", allPerms)}</span></th>
        <th>VLM 首选</th><th>Top-1</th><th>Top-3</th><th>VLM Top-3</th><th>Gold 集合</th><th>选中候选真实遮挡序列</th>
      </tr></thead><tbody>`;
      rows.forEach(r => {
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
    }
    html += `</div>`;
  });

  // Inspector
  const activeRun = records.find(r => `${r.condition}::${r.intent_mode}::${r.stroke_id}::${r.perm}` === activeRunKey);
  if (activeRun) {
    const st = strokeMap[activeRun.stroke_id];
    const candMap = Object.fromEntries((st?.candidates || []).map(c => [c.cand_id, c]));
    const goldSet = new Set(activeRun.gold_cands || []);
    const raw = rawRuns[`${activeRun.model}::${activeRunKey}`] || {};
    const isMaskCond = activeRun.condition === "S-d" || activeRun.condition === "S-e";
    const visualMode = inspectorVisual || (isMaskCond ? "mask" : "orig");
    const candSub = visualMode === "mask" ? "candidates_mask" : "candidates";
    const refFile = visualMode === "mask" ? "mask_stroke_6px.png" : "stroke_6px.png";
    const permObj = st?.permutations?.[activeRun.perm] || { order: [], cand_to_option: {} };
    const permOrder = permObj.order || [];
    const candToOpt = permObj.cand_to_option || {};
    const top3RankMap = Object.fromEntries((activeRun.top3_cands || []).map((cid, i) => [cid, i + 1]));
    const finalistSet = new Set(activeRun.meta?.finalists || []);
    const isGridCond = activeRun.condition !== "S-a";
    const rankGlyphs = ["", "①", "②", "③"];

    const formatDualLabel = (cid) => {
      const opt = candToOpt[cid];
      if (!opt) return cid;
      if (!isGridCond) return `${opt} → ${cid}`;
      const idx0 = permOrder.indexOf(cid);
      const pageTag = idx0 >= 0 ? ` · P${Math.floor(idx0 / 6) + 1}` : "";
      return `${opt} → ${cid}${pageTag}`;
    };

    let permStripHtml = "";
    if (permOrder.length) {
      const renderChip = (cid, idx) => {
        const opt = `#${idx + 1}`;
        const isGold = goldSet.has(cid);
        const rank = top3RankMap[cid] || 0;
        const isFinalist = finalistSet.has(opt);
        let cls = "perm-chip";
        if (rank && isGold) cls += " is-pick-gold";
        else if (rank) cls += " is-pick-wrong";
        else if (isGold) cls += " is-gold";
        else if (isFinalist) cls += " is-finalist";
        const rankHtml = rank ? `<span class="perm-rank">${rankGlyphs[rank]}</span>` : "";
        const imgSrc = `./assets/strokes/${esc(activeRun.stroke_id)}/${candSub}/${esc(cid)}.png`;
        const title = `${opt} → ${cid}${isGold ? " [Gold]" : ""}${rank ? ` [VLM第${rank}名]` : ""}${isFinalist ? " [决赛]" : ""} · 点击查看大图`;
        return `<span class="${cls}" title="${esc(title)}" onclick="openLb('${imgSrc}')">${rankHtml}${opt}→${esc(cid)}</span>`;
      };

      let groupsHtml = "";
      if (isGridCond) {
        for (let start = 0; start < permOrder.length; start += 6) {
          const pageNo = Math.floor(start / 6) + 1;
          const chips = permOrder.slice(start, start + 6).map((cid, j) => renderChip(cid, start + j)).join("");
          groupsHtml += `<span class="perm-page"><span class="perm-page-tag">P${pageNo}</span>${chips}</span>`;
        }
      } else {
        groupsHtml = `<span class="perm-page">${permOrder.map((cid, i) => renderChip(cid, i)).join("")}</span>`;
      }

      permStripHtml = `<div class="perm-box">
        <div class="perm-head">
          <span><strong>本次 VLM 排列顺序（${esc(activeRun.perm)}，#1–#${permOrder.length} → 原图编号）</strong> · 点击任意标签查看大图</span>
          <span class="perm-legend">
            <span><i style="background:#22c55e;"></i>Gold</span>
            <span><i style="background:#f0a202;"></i>①②③ 命中 Gold</span>
            <span><i style="background:#f43f5e;"></i>①②③ 未中</span>
            ${activeRun.condition === "S-a" ? '<span><i style="background:#38bdf8;"></i>晋级决赛</span>' : ""}
          </span>
        </div>
        <div class="perm-pages">${groupsHtml}</div>
      </div>`;
    }

    html += `<div class="inspector" id="inspector">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;border-bottom:1px solid var(--border);padding-bottom:10px;">
        <div>
          <strong style="font-size:16px;">${esc(COND_LABELS[activeRun.condition] || activeRun.condition)} · ${esc(INTENT_LABELS[activeRun.intent_mode])} · ${esc(activeRun.stroke_id)} (${esc(activeRun.perm)})</strong>
          ${activeRun.top1_hit ? '<span class="pill pill-ok">Top-1 命中</span>' : '<span class="pill pill-bad">Top-1 未命中</span>'}
          <a class="pill pill-info" style="text-decoration:none;margin-left:4px;" href="../overview.html#${esc(activeRun.stroke_id)}">查看 ${esc(activeRun.stroke_id)} 全部 ${activeRun.num_candidates} 个候选（含 Gold 标注）→</a>
          ${activeRun.intent_mode === "intent_guided" ? `<div style="font-size:13px;color:#fcd34d;margin-top:4px;">绘画意图：「${esc(st?.annotations?.intent_guided_prompt || "")}」</div>` : ""}
        </div>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
          <button class="toggle-btn ${visualMode === "orig" ? "active" : ""}" onclick="setInspectorVisual('orig')">原图视图</button>
          <button class="toggle-btn ${visualMode === "mask" ? "active" : ""}" onclick="setInspectorVisual('mask')">纯色 Mask 视图</button>
        </div>
      </div>
      <div style="font-size:12px;color:var(--muted);margin-top:6px;">VLM 选优总结：${esc(activeRun.selection_rationale)}</div>
      ${permStripHtml}

      <h3 style="font-size:14px;margin:14px 0 6px;">参考图 + VLM 选出的 Top-3 候选 vs 典型 Gold 候选</h3>
      <div class="pick-grid">
        <div class="pick-card">
          <div><strong>参考图（${visualMode === "mask" ? "纯色 Mask" : "原图"} 完整无遮挡笔触 6px）</strong></div>
          <img src="./assets/strokes/${esc(activeRun.stroke_id)}/${refFile}" onclick="openLb(this.src)" />
          <div class="seq">全量候选数：${activeRun.num_candidates} · Gold：${esc(activeRun.gold_cands.join(", "))}</div>
        </div>
        ${(activeRun.top3_cands || []).map((cid, idx) => {
          const isGold = goldSet.has(cid);
          const cm = candMap[cid] || {};
          const ev = (activeRun.top3_eval || [])[idx] || {};
          return `<div class="pick-card ${isGold ? "gold" : "wrong"}">
            <div><strong>VLM 第 ${idx+1} 名：${esc(formatDualLabel(cid))}</strong> ${isGold ? '<span class="pill pill-ok">Gold</span>' : '<span class="pill pill-bad">非 Gold</span>'}</div>
            <img src="./assets/strokes/${esc(activeRun.stroke_id)}/${candSub}/${esc(cid)}.png" onclick="openLb(this.src)" />
            <div class="seq"><strong>真实遮挡：</strong>${esc(cm.occlusion_text || "")}</div>
            ${ev.perceived_behavior ? `<div style="font-size:12px;color:#cbd5e1;margin-top:4px;"><strong>VLM 认为：</strong>${esc(ev.perceived_behavior)}</div>` : ""}
            ${ev.reason ? `<div style="font-size:12px;color:#9aa4b2;margin-top:2px;"><strong>理由：</strong>${esc(ev.reason)}</div>` : ""}
          </div>`;
        }).join("")}
        ${(activeRun.gold_cands || []).filter(cid => !(activeRun.top3_cands || []).includes(cid)).slice(0, 2).map(cid => {
          const cm = candMap[cid] || {};
          return `<div class="pick-card gold">
            <div><strong>未入 Top-3 的 Gold：${esc(formatDualLabel(cid))}</strong> <span class="pill pill-ok">Gold</span></div>
            <img src="./assets/strokes/${esc(activeRun.stroke_id)}/${candSub}/${esc(cid)}.png" onclick="openLb(this.src)" />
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
  inspectorVisual = null;
  const cond = key.split("::")[0];
  if (cond) openGroups[cond] = true;
  render();
  document.getElementById("inspector")?.scrollIntoView({ behavior: "smooth", block: "start" });
}
function toggleGroup(cond) {
  openGroups[cond] = !openGroups[cond];
  render();
}
function setAllGroups(open) {
  Object.keys(openGroups).forEach(k => { openGroups[k] = open; });
  render();
}
function setFilter(key, value) {
  filters[key] = value;
  if (value !== "ALL") {
    Object.keys(openGroups).forEach(k => { openGroups[k] = true; });
  }
  render();
}
function resetFilters() {
  filters.condition = "ALL";
  filters.intent = "ALL";
  filters.stroke = "ALL";
  filters.perm = "ALL";
  render();
}
function setInspectorVisual(mode) {
  inspectorVisual = mode;
  render();
}
window.addEventListener("keydown", e => { if (e.key === "Escape") closeLb(); });
render();
</script>
</body>
</html>
"""


def build_web(output_root: Path = OUTPUT_ROOT) -> None:
    summary = evaluate_all(output_root)
    manifest = json.loads((output_root / "manifest.json").read_text(encoding="utf-8"))
    eval_dir = output_root / "evaluation"
    records = json.loads((eval_dir / "run_records.json").read_text(encoding="utf-8"))

    web_dir = output_root / "web"
    # Copy active stroke assets into web/assets/strokes/ for portability.
    assets_root = web_dir / "assets" / "strokes"
    for st in manifest["strokes"]:
        if not st.get("active", True):
            continue
        sid = st["stroke_id"]
        src_sdir = output_root / "strokes" / sid
        dst_sdir = assets_root / sid
        for sub in ("candidates", "candidates_mask"):
            src_sub = src_sdir / sub
            if not src_sub.is_dir():
                continue
            (dst_sdir / sub).mkdir(parents=True, exist_ok=True)
            for png in src_sub.glob("*.png"):
                dst = dst_sdir / sub / png.name
                if not dst.exists() or dst.stat().st_mtime < png.stat().st_mtime:
                    shutil.copy2(png, dst)
        for fname in ("stroke_6px.png", "clean.png", "mask_stroke_6px.png", "mask_clean.png"):
            src = src_sdir / fname
            dst = dst_sdir / fname
            if src.is_file() and (not dst.exists() or dst.stat().st_mtime < src.stat().st_mtime):
                shutil.copy2(src, dst)

    raw_runs: dict[str, dict] = {}
    runs_root = output_root / "runs"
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

    web_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "manifest": manifest,
        "summary": summary,
        "records": records,
        "raw_runs": raw_runs,
    }
    (web_dir / "data.js").write_text(
        "window.SELECTION_DATA = " + json.dumps(payload, ensure_ascii=False) + ";\n",
        encoding="utf-8",
    )
    (web_dir / "index.html").write_text(HTML_TEMPLATE, encoding="utf-8")
    print(f"Built Pre-Stage B static viewer -> {web_dir / 'index.html'}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Pre-Stage B static viewer.")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_ROOT)
    args = parser.parse_args()
    build_web(args.output_dir)


if __name__ == "__main__":
    main()
