"""Build a unified, publish-ready static website combining Pre-Stage A & Pre-Stage B.

Output layout (C:\\Users\\78324\\Desktop\\experiments\\publish\\):
  publish/
    index.html            # Experiment landing hub (logical order: Pre-Stage A -> Pre-Stage B -> Stage 0..4)
    pre-stage-a/          # Pre-Stage A viewer with fixed relative links & web-optimized JPG assets
      index.html
      data.js
      assets/...
    pre-stage-b/          # Pre-Stage B viewer with fixed relative links & web-optimized JPG assets
      index.html
      data.js
      assets/...

Works identically via local double-click (file://) AND when uploaded directly to
Cloudflare Pages, Netlify Drop, or GitHub Pages.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from PIL import Image

EXPERIMENTS_ROOT = Path(r"C:\Users\78324\Desktop\experiments")
PRE_A_WEB = EXPERIMENTS_ROOT / "pre_stage" / "web"
PRE_B_WEB = EXPERIMENTS_ROOT / "pre_stage_b" / "web"
PUBLISH_DIR = EXPERIMENTS_ROOT / "publish"

MAX_IMG_WIDTH = 1600
JPEG_QUALITY = 88


def convert_pngs_to_jpg(src_assets: Path, dst_assets: Path) -> tuple[int, int, int]:
    """Copy asset tree while converting PNGs to crisp 4:4:4 JPGs (subsampling=0 preserves thin red lines)."""
    count = 0
    src_bytes = 0
    dst_bytes = 0
    for png in src_assets.rglob("*.png"):
        rel = png.relative_to(src_assets)
        dst = (dst_assets / rel).with_suffix(".jpg")
        dst.parent.mkdir(parents=True, exist_ok=True)
        src_bytes += png.stat().st_size
        with Image.open(png) as opened:
            rgb = opened.convert("RGB")
            if rgb.width > MAX_IMG_WIDTH:
                new_h = max(1, int(round(rgb.height * (MAX_IMG_WIDTH / rgb.width))))
                rgb = rgb.resize((MAX_IMG_WIDTH, new_h), Image.Resampling.LANCZOS)
            # subsampling=0 (4:4:4) keeps thin 3px/6px red lines razor-sharp with no chroma bleed.
            rgb.save(dst, format="JPEG", quality=JPEG_QUALITY, subsampling=0, optimize=True)
        dst_bytes += dst.stat().st_size
        count += 1
    return count, src_bytes, dst_bytes


def patch_pre_stage_a_html(raw_html: str) -> str:
    # Unified top navigation bar in logical order
    nav_pattern = re.compile(r'<div class="stage-tabs">[\s\S]*?</div>', re.MULTILINE)
    new_nav = """<div class="stage-tabs">
    <a class="stage-tab" style="text-decoration:none;" href="../index.html">实验总览</a>
    <a class="stage-tab active" style="text-decoration:none;" href="./index.html">Pre-Stage A：遮挡感知</a>
    <a class="stage-tab" style="text-decoration:none;" href="../pre-stage-b/index.html">Pre-Stage B：全量候选选优</a>
    <button class="stage-tab disabled" type="button" title="后续阶段接入">Stage 0–4：生图对照</button>
  </div>"""
    html = nav_pattern.sub(new_nav, raw_html, count=1)
    # Switch image extension references from .png to .jpg for fast web loading
    html = html.replace("/occlude_3px.png", "/occlude_3px.jpg")
    html = html.replace("/${esc(state.activeImgKey)}.png", "/${esc(state.activeImgKey)}.jpg")
    return html


def patch_pre_stage_b_html(raw_html: str) -> str:
    nav_pattern = re.compile(r'<div class="tabs">[\s\S]*?</div>', re.MULTILINE)
    new_nav = """<div class="tabs">
    <a class="tab" href="../index.html">实验总览</a>
    <a class="tab" href="../pre-stage-a/index.html">Pre-Stage A：遮挡感知</a>
    <a class="tab active" href="./index.html">Pre-Stage B：全量候选选优</a>
    <span class="tab" style="opacity:.45;cursor:not-allowed;">Stage 0–4：生图对照</span>
  </div>"""
    html = nav_pattern.sub(new_nav, raw_html, count=1)
    html = html.replace("/stroke_6px.png", "/stroke_6px.jpg")
    html = html.replace("/candidates/${esc(cid)}.png", "/candidates/${esc(cid)}.jpg")
    return html


def build_landing_index(pre_a_summary: dict, pre_b_summary: dict) -> str:
    # Extract headline numbers for the hub cards
    a_conds = {r["condition"]: r for r in pre_a_summary.get("condition_summaries", [])}
    b_rows = pre_b_summary.get("summaries", [])

    def pct(v: float | None) -> str:
        return "—" if v is None else f"{v * 100:.1f}%"

    occ6 = a_conds.get("occlude_6px", {})
    occ3 = a_conds.get("occlude_3px", {})
    ghost3 = a_conds.get("ghost_3px", {})
    stroke3 = a_conds.get("stroke_3px", {})

    b_map = {(r["condition"], r["intent_mode"]): r for r in b_rows}
    sa_g = b_map.get(("S-a", "intent_guided"), {})
    sb_g = b_map.get(("S-b", "intent_guided"), {})
    sc_f = b_map.get(("S-c", "intent_free"), {})
    sc_g = b_map.get(("S-c", "intent_guided"), {})

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>ContextStroke 实验结果总览</title>
<style>
  :root {{
    --bg: #0f1115; --panel: #171a21; --panel-2: #1f242e; --border: #2c3342;
    --text: #eceff4; --muted: #9aa4b2; --accent: #f0a202;
    --green: #22c55e; --red: #f43f5e; --blue: #38bdf8;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif; background:var(--bg); color:var(--text); line-height:1.6; }}
  header {{ display:flex; align-items:center; justify-content:space-between; gap:16px; padding:14px 28px; background:#14171e; border-bottom:1px solid var(--border); flex-wrap:wrap; }}
  .brand {{ font-weight:700; font-size:17px; display:flex; align-items:center; gap:10px; }}
  .dot {{ width:10px; height:10px; border-radius:50%; background:var(--accent); }}
  .nav {{ display:flex; gap:8px; flex-wrap:wrap; }}
  .nav a, .nav span {{ padding:6px 12px; border-radius:8px; border:1px solid var(--border); background:var(--panel); color:var(--muted); font-size:13px; text-decoration:none; }}
  .nav .active {{ background:var(--accent); color:#141414; border-color:var(--accent); font-weight:650; }}
  main {{ width:100%; max-width:min(92vw, 1360px); margin:0 auto; padding:32px 24px 64px; }}
  h1 {{ margin:0 0 8px; font-size:26px; }}
  .lead {{ color:var(--muted); font-size:14px; margin:0 0 28px; max-width:900px; }}
  .stage-grid {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(380px, 1fr)); gap:20px; }}
  .stage-card {{ background:var(--panel); border:1px solid var(--border); border-radius:14px; padding:22px; display:flex; flex-direction:column; gap:14px; transition:border-color .15s; }}
  .stage-card:hover {{ border-color:var(--accent); }}
  .stage-card.future {{ opacity:.55; }}
  .stage-card.future:hover {{ border-color:var(--border); }}
  .badge {{ display:inline-block; padding:3px 10px; border-radius:999px; font-size:11px; font-weight:650; width:fit-content; }}
  .badge-done {{ background:rgba(34,197,94,.16); color:#86efac; border:1px solid rgba(34,197,94,.35); }}
  .badge-todo {{ background:#232938; color:#94a3b8; border:1px solid #364156; }}
  .stage-title {{ margin:0; font-size:19px; font-weight:700; }}
  .stage-desc {{ margin:0; font-size:13.5px; color:#cbd5e1; }}
  .mini-kpis {{ display:grid; grid-template-columns:repeat(2, 1fr); gap:10px; }}
  .mini {{ background:var(--panel-2); border:1px solid var(--border); border-radius:10px; padding:10px 12px; }}
  .mini .k {{ font-size:11px; color:var(--muted); }}
  .mini .v {{ font-size:20px; font-weight:700; margin-top:2px; }}
  .mini .v.good {{ color:var(--green); }}
  .mini .v.warn {{ color:var(--accent); }}
  .mini .v.bad {{ color:var(--red); }}
  .findings {{ margin:0; padding-left:18px; font-size:13px; color:#cbd5e1; }}
  .findings li {{ margin-bottom:5px; }}
  .cta {{ margin-top:auto; display:inline-flex; align-items:center; justify-content:center; padding:10px 16px; border-radius:10px; background:var(--accent); color:#141414; font-weight:700; font-size:14px; text-decoration:none; }}
  .cta:hover {{ filter:brightness(1.06); }}
  footer {{ margin-top:36px; padding-top:16px; border-top:1px solid var(--border); color:var(--muted); font-size:12px; }}
</style>
</head>
<body>
<header>
  <div class="brand"><span class="dot"></span>ContextStroke 实验结果看板</div>
  <nav class="nav">
    <a class="active" href="./index.html">实验总览</a>
    <a href="./pre-stage-a/index.html">Pre-Stage A：遮挡感知</a>
    <a href="./pre-stage-b/index.html">Pre-Stage B：全量候选选优</a>
    <span style="opacity:.45;cursor:not-allowed;">Stage 0–4：生图对照</span>
  </nav>
</header>

<main>
  <h1>ContextStroke · VLM 空间遮挡感知与深度选优实验</h1>
  <p class="lead">
    围绕 <code>living_room</code> 2.5D 分层场景，按逻辑顺序系统评测 SOTA VLM（Web Gemini 自动模式）在
    <strong>① 单笔触像素级遮挡感知（Pre-Stage A）</strong> 与
    <strong>② 全量深度候选合理性选优（Pre-Stage B）</strong> 两项核心任务上的能力边界，为后续 Stage 0–4 图像生成与系统架构提供定量依据。
  </p>

  <div class="stage-grid">
    <article class="stage-card">
      <span class="badge badge-done">已完成 · 72 组评测（12 候选 / 5 独立笔触）</span>
      <h2 class="stage-title">Pre-Stage A：笔触-主体遮挡关系感知诊断</h2>
      <p class="stage-desc">
        测试 VLM 能否从 <code>occlude</code>（真遮挡）、<code>ghost</code>（半透明虚线）、<code>clean+occlude</code>（双图对照）、<code>stroke</code>（无遮挡负对照）以及 <code>3px / 6px / 9px</code> 线宽中准确读出每段笔触的前后遮挡关系。
      </p>
      <div class="mini-kpis">
        <div class="mini"><div class="k">交互主体检测 F1（6px）</div><div class="v good">{pct(occ6.get("intersection_f1"))}</div></div>
        <div class="mini"><div class="k">段级遮挡准确率（3px / 6px）</div><div class="v warn">{pct(occ3.get("segment_accuracy"))} / {pct(occ6.get("segment_accuracy"))}</div></div>
        <div class="mini"><div class="k">反常识准确率（occlude vs ghost）</div><div class="v bad">{pct(occ3.get("counter_intuitive_accuracy"))} vs {pct(ghost3.get("counter_intuitive_accuracy"))}</div></div>
        <div class="mini"><div class="k">无遮挡纯红线脑补率（P0-d）</div><div class="v bad">{pct(stroke3.get("prior_hallucination_rate"))}</div></div>
      </div>
      <ul class="findings">
        <li>能认出“碰到了谁”（F1 ≈ 90%），但细粒度段级前后准确率仅 39%–45%，反事实敏感度 22%–35%。</li>
        <li>同色半透明虚线（<code>ghost</code>）在挂画后穿反常识用例上全部误判为前方（0%）。</li>
        <li><code>6px</code> 线宽综合表现最优，确立为 Pre-Stage B 统一渲染线宽。</li>
      </ul>
      <a class="cta" href="./pre-stage-a/index.html">进入 Pre-Stage A 详细看板 →</a>
    </article>

    <article class="stage-card">
      <span class="badge badge-done">已完成 · 36 项任务 / 72 次对话（3 条笔触全量候选）</span>
      <h2 class="stage-title">Pre-Stage B：全量深度候选合理性选优</h2>
      <p class="stage-desc">
        不人工筛选子集，直接将 <code>solve()</code> 产出的全部候选（16 / 24 / 32 条）交给 VLM，在「无意图物理合理性」与「带绘画意图」两种设定下对比 <code>S-a</code>（独立大图锦标赛）、<code>S-b</code>（2×3 拼图）与 <code>S-c</code>（拼图 + 结构化文字）。
      </p>
      <div class="mini-kpis">
        <div class="mini"><div class="k">纯视觉 S-a / S-b（有意图 Top-1）</div><div class="v bad">{pct(sa_g.get("top1_accuracy"))} / {pct(sb_g.get("top1_accuracy"))}</div></div>
        <div class="mini"><div class="k">图文联合 S-c（无意图 / 有意图 Top-1）</div><div class="v good">{pct(sc_f.get("top1_accuracy"))} / {pct(sc_g.get("top1_accuracy"))}</div></div>
        <div class="mini"><div class="k">图文联合 S-c 有意图 Top-3</div><div class="v good">{pct(sc_g.get("top3_accuracy"))}</div></div>
        <div class="mini"><div class="k">S-c 无意图换序同选率</div><div class="v warn">{pct(sc_f.get("perm_exact_consistency"))}</div></div>
      </div>
      <ul class="findings">
        <li>纯视觉多候选选优（<code>S-a</code> / <code>S-b</code>）严重受位置偏差影响，Top-1 低于随机基线（0%–16.7%）。</li>
        <li>注入 <code>ContextStroke</code> 自动生成的结构化前后文字（<code>S-c</code>）后，Top-1 跃升至 <strong>50.0%</strong>，吊灯线 16 选 1 达到 <strong>4/4 全中</strong>。</li>
        <li>实证结论：应由几何求解器负责精确遮挡翻译，VLM 专注高层语义选优。</li>
      </ul>
      <a class="cta" href="./pre-stage-b/index.html">进入 Pre-Stage B 详细看板 →</a>
    </article>

    <article class="stage-card future">
      <span class="badge badge-todo">后续阶段</span>
      <h2 class="stage-title">Stage 0 → Stage 4：可控图像生成对照</h2>
      <p class="stage-desc">
        基于 Pre-Stage A/B 的定量结论，逐步递进测试执行式 Prompt（Stage 0）、异色虚实线与等宽色带（Stage 1）、多图解耦输入（Stage 2）、局部掩膜重绘（Stage 3）以及 2.5D 按段精确回贴（Stage 4）。
      </p>
    </article>
  </div>

  <footer>
    ContextStroke Experiment Suite · 静态离线包（支持直接双击本地浏览或上传至 Cloudflare Pages / Netlify Drop / GitHub Pages 公网访问）
  </footer>
</main>
</body>
</html>
"""


def main() -> None:
    if PUBLISH_DIR.exists():
        shutil.rmtree(PUBLISH_DIR)
    (PUBLISH_DIR / "pre-stage-a").mkdir(parents=True, exist_ok=True)
    (PUBLISH_DIR / "pre-stage-b").mkdir(parents=True, exist_ok=True)

    # 1. Pre-Stage A
    shutil.copy2(PRE_A_WEB / "data.js", PUBLISH_DIR / "pre-stage-a" / "data.js")
    a_html = patch_pre_stage_a_html((PRE_A_WEB / "index.html").read_text(encoding="utf-8"))
    (PUBLISH_DIR / "pre-stage-a" / "index.html").write_text(a_html, encoding="utf-8")
    cnt_a, src_a, dst_a = convert_pngs_to_jpg(PRE_A_WEB / "assets", PUBLISH_DIR / "pre-stage-a" / "assets")
    print(f"Pre-Stage A: {cnt_a} images | {src_a / 1e6:.1f} MB -> {dst_a / 1e6:.1f} MB")

    # 2. Pre-Stage B
    shutil.copy2(PRE_B_WEB / "data.js", PUBLISH_DIR / "pre-stage-b" / "data.js")
    b_html = patch_pre_stage_b_html((PRE_B_WEB / "index.html").read_text(encoding="utf-8"))
    (PUBLISH_DIR / "pre-stage-b" / "index.html").write_text(b_html, encoding="utf-8")
    cnt_b, src_b, dst_b = convert_pngs_to_jpg(PRE_B_WEB / "assets", PUBLISH_DIR / "pre-stage-b" / "assets")
    print(f"Pre-Stage B: {cnt_b} images | {src_b / 1e6:.1f} MB -> {dst_b / 1e6:.1f} MB")

    # 3. Unified landing index.html
    pre_a_summary = json.loads((EXPERIMENTS_ROOT / "pre_stage" / "evaluation" / "metrics_summary.json").read_text(encoding="utf-8"))
    pre_b_summary = json.loads((EXPERIMENTS_ROOT / "pre_stage_b" / "evaluation" / "metrics_summary.json").read_text(encoding="utf-8"))
    (PUBLISH_DIR / "index.html").write_text(build_landing_index(pre_a_summary, pre_b_summary), encoding="utf-8")

    total_mb = sum(p.stat().st_size for p in PUBLISH_DIR.rglob("*") if p.is_file()) / 1e6
    print(f"\nBuilt unified publish site -> {PUBLISH_DIR / 'index.html'} (total {total_mb:.1f} MB)")


if __name__ == "__main__":
    main()
