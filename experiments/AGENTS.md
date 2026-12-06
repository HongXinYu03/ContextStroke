# ContextStroke Experiments — Agent Memory

`experiments/` 目录的跨机共享记忆。调整实验脚本、评测条件、标注集或产出新结论时，**同步更新本文**；保持短、可扫读。主系统架构与求解规则见根目录 `AGENTS.md`。

## 一句话

评测 SOTA VLM（当前主要为 Web Gemini 自动模式）在 2.5D 分层场景（`living_room`）上的**单笔触遮挡感知（Pre-Stage A）**与**全量深度候选选优（Pre-Stage B）**能力边界，并生成可离线/公网访问的统一结果看板，为后续 Stage 0–4 与几何-意图正则（Regulation）提供定量基线。

## 目录与流水线

```
experiments/
  pre_stage/                    # Pre-Stage A：笔触-主体遮挡关系感知诊断
    prepare_cases.py            # 候选 JSON → 约 1px 加密采样 GT + clean/occlude/ghost/stroke(3/6/9px) + gt_overlay
    prompts.py                  # 闭集 11 物体（打乱防泄露深度）、4 种视觉图例、JSON Schema 与视觉证据优先规则
    run_gemini_web_cdp.py       # 纯标准库 Chrome CDP(WebSocket) 自动跑批，自动读 DevToolsActivePort，支持断点续跑
    save_runs.py                # 批量落盘回复并刷新看板（stroke_* 对照组按 stroke_group 镜像复用）
    evaluate.py                 # 名称归一、方向不变 DP 对齐、编辑距离、反常识准确率、脑补率、错误标签 → report.md
    build_web.py                # 生成零 CDN、支持 file:// 双击的离线看板 web/
  pre_stage_b/                  # Pre-Stage B：全量深度候选合理性选优
    prepare_selection.py        # 增量解析原始笔触跑 solve() → 渲染 6px 原图/纯色候选与拼图 + 动态可编辑 overview.html（保留已有笔触与 Gold）
    prepare_solid_assets.py     # 零破坏增量生成纯色 Mask 候选图（candidates_mask/）、grids_mask/ 与 manifest.color_legend_shuffled
    serve_overview.py           # 本地动态标注服务（默认 127.0.0.1:8765）：支持在 overview.html 实时增改 Gold/意图/参评开关并一键同步刷新 web/ 看板
    apply_annotations.py        # 写入 active 开关、intent_free_gold、intent_guided_prompt 与 intent_guided_gold
    prompts_b.py                # 无意图/有意图提示词；支持 S-a/S-b/S-c 及新增 S-d（拼图+纯色crop）/ S-e（拼图+纯色crop+结构化文字）
    run_selection_cdp.py        # 跨平台 Chrome CDP 跑 S-a..S-e（支持 --output-dir 与 --dry-run），断点续跑与初赛缓存
    evaluate_b.py               # Top-1/Top-3、MRR@3、随机基线、perm_1 vs perm_2 换序一致率（按 S-a..S-e 排序）
    build_web_b.py              # 生成 Pre-Stage B 5 组同屏离线看板 web/（含色卡条、纯色/原图切换检视器与 Overview 跳转）
  pre_stage_b_enhanced/         # Pre-Stage B Enhanced：纯色 Mask 图像信息增强 × 语义笔触深度选优（跨平台）
    config.py                   # 跨 macOS/Windows 路径（CLI + CONTEXTSTROKE_EXP_DIR）、字体与 Chrome CDP 端口发现
    solid_mask.py               # 同 alpha 掩膜高区分度 16 色红线避让纯色渲染（与 frontend/src/maskPalette.ts 同步，按 layer.id 非深度分配）
    prepare_enhanced.py         # 导出每层纯色 cutout PNG（solid_layers/）+ 双视角候选/拼图 + 可切换视图的 overview.html
    apply_annotations.py        # 支持内置默认标注与 --annotations-file 外部 JSON，自动刷新 overview.html
    prompts_enhanced.py         # 双参考图（原图+纯色 Mask）+ 打乱色卡，支持 M-b / M-c / M-a 及原图对照 S-b-orig / S-c-orig
    run_enhanced_cdp.py         # 跨平台 Chrome CDP 跑批，支持 --dry-run 自检（校验 <=10 图上限）、断点续跑与按笔触过滤
    evaluate_enhanced.py        # Top-1/Top-3/MRR@3/换序一致率 + 支持 --baseline-summary 自动计算相对原图基线的 Δ 增益
    build_web_enhanced.py       # 生成支持「纯色 Mask / 原图」一键切换与色卡展示的零 CDN 离线看板 web/
  build_publish_site.py         # 合并 Pre-Stage A/B 看板为 publish/，PNG 转 4:4:4 JPG（max 1600px, q=88, subsampling=0）
```

## 运行与路径约定

- **解释器**：统一从仓库根目录用 `backend\.venv\Scripts\python.exe` 运行；CDP 运行器仅用 Python 标准库，不额外 `pip install`。
- **数据落盘位置（本机硬编码）**：当前脚本默认读写 `C:\Users\78324\Desktop\experiments\` 下的：
  - 输入：`stroke_json/`（Pre-Stage A 导出候选 JSON）、`selection_json/`（Pre-Stage B 原始笔触 JSON）
  - 输出：`pre_stage/`、`pre_stage_b/`、`publish/`
  - 场景依赖：仓库内 `backend/scenes/living_room`（通过 `sys.path` 直接调用 `contextstroke.algorithm`）
- **典型执行顺序**：
  - Pre-Stage A：`prepare_cases.py` → `run_gemini_web_cdp.py`（或 `save_runs.py`）→ `evaluate.py` / `build_web.py`
  - Pre-Stage B：`prepare_selection.py` →（人工看 `overview.html` 定 Gold 后）`apply_annotations.py` → `run_selection_cdp.py` → `evaluate_b.py` / `build_web_b.py`
  - Pre-Stage B Enhanced（跨 macOS/Windows，无需改路径）：`prepare_enhanced.py --input-dir <json_dir> --output-dir <out_dir>` → `apply_annotations.py --output-dir <out_dir> [--annotations-file <ann.json>]` → `run_enhanced_cdp.py --output-dir <out_dir> --dry-run` → `run_enhanced_cdp.py --output-dir <out_dir>` → `evaluate_enhanced.py` / `build_web_enhanced.py`
  - 统一发布包：`build_publish_site.py` → `Desktop/experiments/publish/index.html`

## 实验设定与已验证结论

- **统一场景与闭集物体**：`living_room` 11 个前景标准名（`黑色置物架`、`拖鞋`、`挂画`、`白色矮桌`、`棕色茶几`、`前景植物`、`沙发`、`挂灯`、`白色置物架`、`地毯`、`衣架`）；背景墙/窗帘/木地板不计前景。**挂画后穿**作为反常识探针。
- **Pre-Stage A（72 组评测：12 候选 / 5 独立笔触；6 条件 `stroke_3px`、`occlude_3px`、`ghost_3px`、`clean_occlude_3px`、`occlude_6px`、`occlude_9px`）**：
  - 主体相交检测较准（6px F1 ≈ 90%），但细粒度段级前后准确率仅约 39%–45%，反事实敏感度约 22%–35%。
  - 同色半透明虚线（`ghost`）在挂画后穿反常识用例上全部误判为前方（0%）。
  - `6px` 线宽综合表现最优，确立为 Pre-Stage B 统一渲染线宽（红线 `RGB(255,38,38)`）。
- **Pre-Stage B（36 项任务 / 72 次对话：3 条激活笔触全量候选 16 / 24 / 32 条 × 3 条件 × 2 意图 × 2 随机排列 `perm_1/perm_2`）**：
  - 激活笔触（见 `apply_annotations.py`）：`stroke_01`（吊灯线交替缠绕彩带，Gold `C15/C16`）、`stroke_02`（沙发后绕过再绕棕色桌腿丝巾，guided `C20/C18`，free 含 `C14`）、`stroke_03`（衣架围巾，11 个等价 Gold）；`stroke_04` 停用（`active=False`）。
  - 纯视觉多候选选优（`S-a` 独立大图两轮锦标赛，每轮 ≤ 9 图；`S-b` 2×3 拼图）受位置偏差严重影响，有意图 Top-1 仅 0%–16.7%（低于随机基线）。
  - 图文联合（`S-c`，2×3 拼图 + `ContextStroke` 自动生成的结构化前后序列文字）将 Top-1 提升至 **50.0%**，吊灯线 16 选 1 达到 **4/4 全中**。
- **核心架构结论**：不能把精细像素级遮挡判读交给纯视觉 VLM；应由几何求解器完成精确遮挡解析与结构化翻译，VLM 负责高层语义选优（后续结合笔触几何形状-意图 Regulation 进一步压缩与重排候选）。

## 已知坑与注意事项

1. **跨机路径硬编码**：所有脚本顶部的 `INPUT_DIR` / `OUTPUT_ROOT` / `EXPERIMENTS_ROOT` 指向本机 `C:\Users\78324\Desktop\experiments\`，换机运行前需修改或抽环境变量。
2. **`.gitignore` 同步**：根目录 `.gitignore` 目前忽略了整个 `experiments/`；若要把实验代码与本文档提交共享，需调整 `.gitignore`（同时确保忽略 `experiments/**/__pycache__/`）。
3. **发布图压缩细节**：`build_publish_site.py` 转 JPG 时必须保持 `subsampling=0`（4:4:4），否则 3px/6px 细红线会出现色度发虚影响肉眼判读。
4. **CDP 自动化前提**：`run_gemini_web_cdp.py` 与 `run_selection_cdp.py` 依赖本机已登录 Gemini 且开启远程调试端口的 Chrome；`S-a` 单次对话上传上限按 ≤ 9 图分片（1 张参考图 + 最多 8 张候选图）。
5. **后续阶段（未开始）**：Stage 0–4 可控生图对照（执行式 Prompt → 异色虚实线/等宽色带 → 多图解耦 → 局部掩膜重绘 → 2.5D 按段精确回贴）；以及面向论文的笔触几何-意图 Regulation 消融实验。

## 维护约定

- 仅提交轻量脚本与 `AGENTS.md`，**不要**把桌面生成的大量 PNG 资产、`runs/` 缓存或 `publish/` 静态包提交进 git。
- 新增实验阶段、改 Prompt/指标口径或更新 Gold 标注后，同步刷新本文对应小节。
