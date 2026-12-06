# ContextStroke × Qwen-VL 前后端全栈服务搭建规划书

> **2026-12-06 起，策略下拉不再是主接口。** 选优固定发送无遮挡参考图和全部深度候选拼图，其余材料（笔触顺序图、遮挡序列、场景三元组、深度编号、叠图、纯色 Mask、意图守则）按开关组合。`s_c` 和 `candidate8` 只作为预设按钮。实现以 `backend/contextstroke/vlm/` 和 `POST /api/vlm/select` 的条件字段为准。下文里把 `strategy` 枚举当作必做接口的段落，按这段说明读。
>
> **同一天：不安装、不启动 vLLM。** 推理复用 `Qwen_test` 已跑通的进程内路径：`transformers` 的 `Qwen3VLForConditionalGeneration` + `AutoProcessor`，权重 `/home/ubuntu/workspace/HXY/modelscope/models/Qwen3-VL-8B`，加载参数与 `Qwen_test/stroke_element_detect.py` 一致（bf16、`sdpa`、`local_files_only`、多图后接整段文本、`generate`）。模型常驻 ContextStroke 后端进程。下文里的 `vllm serve`、`VLM_BASE_URL=http://127.0.0.1:8000/v1` 和 OpenAI 兼容客户端都不再执行。

> **文档定位**：本文档为面向执行型开发 Agent（或多人并行协作）的**完整技术规格与实施规划书**，目标是将 ContextStroke 从「纯几何离散深度求解 + 离线 Chrome CDP 实验脚本」升级为「**前端交互 → 后端求解/渲染/编排 → 本机 Qwen3-VL-8B-Instruct（OpenAI 兼容接口）实时选优 → 前端可视化高亮与调试**」的端到端全栈服务。
>
> **阅读前提**：实施前请先通读仓库根目录 [AGENTS.md](../AGENTS.md) 与 [README.md](../README.md)，遵循现有代码风格与约束（中文 UI 文案、英文代码标识符、算法核心不依赖 FastAPI、不擅自 `git commit/push`、改动同步更新 `AGENTS.md`）。下文第 0 节是 2026-12-06 在本机核对过的事实，部署参数以该节为准，不要按「远端已经有 vLLM」来写。

---

## 0. 本机环境（2026-12-06 核对）

开发与推理都在这一台机器上。权重已在磁盘上，推理服务还没启动。

| 项 | 本机事实 |
|---|---|
| 权重目录 | `/home/ubuntu/workspace/HXY/modelscope/models/Qwen3-VL-8B`（约 17GB，4 个 safetensors 分片） |
| 模型身份 | **Qwen3-VL-8B-Instruct**（`README.md` 标题；`architectures: Qwen3VLForConditionalGeneration`；`model_type: qwen3_vl`） |
| 思考模式 | Instruct 检查点。`chat_template.json` 不含 `<think>`，`generation_config.json` 为 `temperature=0.7 / top_p=0.8 / top_k=20`。交互默认关闭思考 |
| 视觉切块 | `patch_size=16`，`spatial_merge_size=2`，**每个视觉 token 覆盖 32×32 像素**（Qwen2.5-VL 才是 28×28）。`preprocessor_config.json` 的 `shortest_edge=65536`、`longest_edge=16777216` |
| GPU | 两张 **RTX 4090（24GB）**，PCI `0000:01:00.0` 与 `0000:05:00.0`。单卡装得下 8B bf16；第二张卡留给以后的生成模型或其他任务 |
| 内存 | 约 124GB |
| 已装软件 | 系统 Python 有 `transformers 5.13.1`。**没有**正在运行的 vLLM / SGLang / Ollama，也没有安装 vLLM。8000 / 8001 端口空闲 |
| ContextStroke | 前端 `5174`，后端 `8001`。`solve()` 默认 `max_tracks=256`。先前 `living_room` 实验笔触实际产出 16 / 24 / 32 条，单轮 36 条上限能盖住这些样本 |
| 历史评测对象 | `experiments/AGENTS.md` 记录的是 **Gemini 网页** 上的 Pre-Stage A/B，不是这个 8B。仓库里没有 `prompt_candidate/` 目录 |

**启动推理服务是 Phase 0，先于任何前端联调。** 需要支持 `Qwen3VLForConditionalGeneration` 的 vLLM（约 0.11 及更新版本）。建议只占一张 4090：

```bash
vllm serve /home/ubuntu/workspace/HXY/modelscope/models/Qwen3-VL-8B \
  --served-model-name Qwen3-VL-8B-Instruct \
  --host 127.0.0.1 --port 8000 \
  --dtype bfloat16 \
  --max-model-len 24576 \
  --limit-mm-per-prompt '{"image": 12}' \
  --gpu-memory-utilization 0.90
```

权重约 17GB，0.90 利用率下 KV 余量大约 4–5GB。`--max-model-len 32768` 在单张 4090 上 profiling 容易失败；若 24576 仍失败，降到 `16384`，同时把 `VLM_GRID_CELL_WIDTH=512`、`VLM_GRID_CELL_HEIGHT=342`、`VLM_REF_MAX_SIDE=960`。服务起来后用 `GET http://127.0.0.1:8000/v1/models` 确认 `id` 为 `Qwen3-VL-8B-Instruct`，ContextStroke 的 `VLM_BASE_URL=http://127.0.0.1:8000/v1`，`VLM_MODEL` 可留空走自动发现。

---

## 1. 背景、目标与范围界定

### 1.1 现状与痛点
1. **前端现状**：`frontend/`（Vue 3 + TypeScript + Vite 8 + three.js，`5174` 端口）目前仅调用 `POST /api/solve` 获取按几何代价 `cost = Σ|Δslot|` 排序的全部离散深度候选，用户只能手动逐条点选或导出 JSON/PNG 做离线实验。
2. **后端现状**：`backend/`（FastAPI + NumPy + Pillow + Pydantic + httpx，`8001` 端口）已具备完整的 2.5D 求解器 `contextstroke/algorithm/solve.py`、3D 场景图构建与导出模块 `contextstroke/algorithm/graph/export.py`（含 `export_relation_triplets`、`export_relation_matrix`、`render_graph_overlay_png` 和纯色 Mask 色板），但尚未接入任何 VLM 推理链路。
3. **实验结论沉淀**（评测对象是 Gemini 网页，见 `experiments/AGENTS.md`；这些策略要迁到本机 Qwen3-VL-8B-Instruct 上重新看数，不能把旧准确率写成这个 8B 的结果）：
   - 精细像素级遮挡判读交给几何求解器；VLM 负责高层三维空间常识与语义意图选优。Pre-Stage A 在 6px 红线上主体相交 F1 约 90%，段级前后准确率约 39%–45%。
   - 渲染约定沿用已验证设定：`6px` 亮红线 `RGB(255, 38, 38)`、`2×3` 分页拼图、编号 `#1..#N`、随机 `option_to_track_id` 打乱。
   - 有意图选优上，图文联合 `S-c`（拼图 + 程序计算的精确遮挡序列）Top-1 到 **50.0%**；纯视觉 `S-a` / `S-b` 有意图 Top-1 只有 0%–16.7%。`M-c`（纯色 Mask + 遮挡文字）是复杂纹理场景的对照策略。
   - `candidate8` / `candidate2` / `candidate3` 来自仓库外的 `prompt_candidate` 消融（文档曾记 Top-3 78.6%、Top-1 42.9% 等）。**该目录不在本仓库**，执行时必须从原脚本拷贝 Prompt 原文，禁止凭本规划书重写。在 Qwen3-VL-8B 上，`s_c` 与 `candidate8` 并列为一期默认可切换策略，`s_c` 是有意图时的优先推荐。

### 1.2 本期建设目标
1. **后端 VLM 编排与 Qwen-VL 对接**：
   - 将原离线实验中的候选渲染、2×3 拼图、精确遮挡序列提取、Prompt 模板与 JSON 解析能力重构沉淀为干净的 `backend/contextstroke/vlm/` 模块（**禁止从 `experiments/` 导入**）；
   - 通过异步 `httpx` 对接 **本机即将用 vLLM 拉起的** Qwen3-VL-8B-Instruct（OpenAI 兼容 `/v1/chat/completions` 与 `/v1/models`）。客户端仍按 OpenAI Vision 协议编写，以便以后换成更大的 Qwen-VL；对本检查点，思考模式默认关闭，`<think>` / `reasoning_content` 解析只作兼容。
2. **前端实时选优 + 策略与调试面板**：
   - **两阶段渐进交互**：松笔先秒级返回几何候选（不阻塞 `/api/solve`），再自动或手动触发 `POST /api/vlm/select` 获取 Qwen-VL 推荐的 Top-1 / Top-3、推断空间意图、推荐理由与淘汰清单，并自动联动 3D 视口高亮与切换；
   - **内置策略与调试面板**：一期可选 `s_c`（有意图优先）与 `candidate8`（无意图对照），中文 Prompt；其余策略与英文模板留注册表空位。支持可选绘画意图、双排列换序（默认关）、模型服务状态与参数覆盖，以及「发送图像 / Prompt 原文 / 原始回复与解析 JSON」调试弹窗。
3. **部署**：日常就在这台 GPU 机器上开发。vLLM 听 `127.0.0.1:8000`，ContextStroke 后端听 `8001`，Vite 开发服务器听 `5174` 并把 `/api` 代理到 `8001`。`CONTEXTSTROKE_SERVE_FRONTEND=1` 的单端口静态托管留给远程演示。另一台电脑要连过来时，再对 `8001`（或 `5174`）做 SSH 隧道；代码侧只改 `VLM_BASE_URL`。

### 1.3 非目标（本阶段不做，仅预留扩展点）
- 不改造离线 Chrome CDP 批跑脚本（`experiments/` 目录保持不动）；
- 不接入下游图像生成模型（Stage 0–4），但 API 与模块边界应保持干净，便于后续新增 `backend/contextstroke/generation/` 串联。

---

## 2. 系统总体架构与数据流

### 2.1 架构拓扑图

```mermaid
flowchart LR
    subgraph Browser["用户浏览器 (Vue 3 + three.js)"]
        VP["Viewport 3D 视口"]
        CP["CandidatePanel<br/>(VLM 选优区 + 候选列表)"]
        DM["VlmDebugModal<br/>(拼图/Prompt/JSON 调试)"]
        SM["VlmSettingsModal<br/>(模型状态与参数)"]
    end

    subgraph Backend["ContextStroke Backend (FastAPI :8001)"]
        API["server/api.py<br/>/api/solve · /api/vlm/*"]
        SOLVE["algorithm/solve.py<br/>几何深度候选求解"]
        GRAPH["algorithm/graph/export.py<br/>场景图三元组 & 叠图"]
        VLM_SVC["vlm/service.py<br/>编排 / 打乱 / 双排列校验"]
        VLM_REN["vlm/render.py<br/>内存渲染 & 2×3 拼图"]
        VLM_PRM["vlm/prompts.py<br/>策略 Prompt 注册表"]
        VLM_CLI["vlm/client.py<br/>OpenAI 兼容异步客户端"]
        VLM_PAR["vlm/parser.py<br/>去 think + 鲁棒 JSON 解析"]
        CACHE["LRU 缓存<br/>图层画布 & 调试图资产"]
    end

    subgraph GPU["本机 GPU (vLLM :8000, 单张 RTX 4090)"]
        QWEN["Qwen3-VL-8B-Instruct<br/>GET /v1/models<br/>POST /v1/chat/completions"]
    end

    VP -->|1. POST /api/solve| API
    API --> SOLVE
    CP -->|2. POST /api/vlm/select| API
    SM -->|GET /api/vlm/status| API
    DM -->|GET /api/vlm/runs/id/images/name| API
    API --> VLM_SVC
    VLM_SVC --> SOLVE
    VLM_SVC --> GRAPH
    VLM_SVC --> VLM_REN
    VLM_SVC --> VLM_PRM
    VLM_SVC --> VLM_CLI
    VLM_SVC --> VLM_PAR
    VLM_SVC --> CACHE
    VLM_CLI -->|HTTP 127.0.0.1:8000<br/>Base64 Multimodal Payload| QWEN
```

### 2.2 核心交互时序（两阶段渐进式选优）

```mermaid
sequenceDiagram
    actor User as 用户
    participant UI as 前端 (App.vue + CandidatePanel)
    participant API as FastAPI 后端 (:8001)
    participant Qwen as Qwen-VL 服务 (/v1/chat/completions)

    User->>UI: 在 3D 视口绘制笔触并松笔
    UI->>UI: 递增 solveToken / abort 旧 VLM 请求 / 清空旧 VLM 结果
    UI->>API: POST /api/solve {scene, depths, stroke}
    API-->>UI: 50~200ms 返回全量几何候选 tracks["1".."N"]
    UI-->>User: 立即渲染默认候选，保持交互零阻塞

    alt 开启「松笔自动选优」或用户点击「Qwen-VL 选优」
        UI->>UI: 递增 vlmToken，创建新 AbortController
        UI->>API: POST /api/vlm/select {scene, depths, stroke, strategy, user_intent, ...}
        API->>API: solve() 获取 deterministic tracks
        API->>API: 线程池渲染参考图 / 场景叠图 / 2×3 拼图 (含随机 #1..#N 映射)
        API->>API: 组装策略 Prompt + 场景图/遮挡文本
        API->>Qwen: POST /v1/chat/completions (多图 Base64 + 文本)
        Qwen-->>API: 返回文本 (可能含 <think> + JSON)
        API->>API: 剥离 <think> → 提取校验 JSON → 反映射 #k 到真实 track_id
        API->>API: 将拼图/参考图写入有界内存 LRU 供调试查看
        API-->>UI: 返回 VLMSelectResponse (best_track_id, top3, rationale, debug_run_id...)
        UI->>UI: 校验 vlmToken 未过期 → 高亮 Top-1/Top-3、自动选中首选候选
    end
```

---

## 3. 后端详细设计（`backend/contextstroke/vlm/`）

### 3.1 目录结构规划

遵循「**算法与业务编排独立于 FastAPI**」原则，在 `backend/contextstroke/` 下新增独立的 `vlm/` 包：

```text
backend/contextstroke/
├── algorithm/                 # 现有模块（基本不改，仅直接复用其公开函数）
│   ├── solve.py
│   ├── sampling.py
│   ├── scene/
│   └── graph/export.py        # 复用 export_relation_triplets / render_graph_overlay_png / 色板
├── vlm/                       # 【新增】VLM 候选选优与模型接入核心包
│   ├── __init__.py
│   ├── config.py              # 环境变量配置、默认值、运行时覆盖与脱敏导出
│   ├── types.py               # 数据结构（Pydantic / Dataclass）
│   ├── render.py              # 内存级 6px 遮挡渲染、纯色 Mask 渲染、2×3 拼图、像素级遮挡序列计算
│   ├── prompts.py             # 策略注册表。一期中文 s_c 与 candidate8，其余策略留空位
│   ├── parser.py              # 剥离 <think>、提取 JSON、编号归一化、反映射与容错恢复
│   ├── client.py              # 异步 OpenAI 兼容多模态客户端（httpx）与健康检查
│   ├── debug_store.py         # 有界 LRU 内存调试资产存储（run_id -> PNG/JPEG 字节）
│   └── service.py             # 选优主流程编排（单排列 / 双排列一致校验 / 锦标赛超限回退）
└── server/
    └── api.py                 # 【修改】挂载 /api/vlm/* 路由、可配置 CORS、可选前端静态托管
```

### 3.2 模块职责与关键实现规格

#### 3.2.1 `vlm/config.py` — 环境变量与安全配置
使用标准库 `os.environ`（可选支持加载 `backend/.env`，如不引入新依赖则手写 15 行 `.env` 解析器或引入 `python-dotenv`；建议零额外重依赖，手写轻量 `.env` 读取器即可）。

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `VLM_BASE_URL` | `http://127.0.0.1:8000/v1` | 本机 vLLM 的 OpenAI 兼容基地址（自动去除末尾 `/`） |
| `VLM_API_KEY` | `EMPTY` | Bearer Token（本地 vLLM 用 `EMPTY`，不可回传前端） |
| `VLM_MODEL` | `""`（空则请求时自动取 `/v1/models` 第一个） | 与 `--served-model-name` 一致时为 `Qwen3-VL-8B-Instruct` |
| `VLM_TIMEOUT_SEC` | `120` | 单次 VLM 推理读超时（秒）。Instruct 关闭思考后，8B 多图选优预期远小于此值 |
| `VLM_CONNECT_TIMEOUT_SEC` | `10` | TCP 连接超时（秒） |
| `VLM_MAX_RETRIES` | `2` | 对 `429/502/503/504`/连接抖动的重试次数 |
| `VLM_TEMPERATURE` | `0.1` | 选优稳定性用低温。权重自带的 `generation_config` 是 0.7，请求里必须显式覆盖 |
| `VLM_MAX_TOKENS` | `1536` | 默认最大输出 Token。本检查点关闭思考，1536 足够装下选优 JSON |
| `VLM_JSON_MODE` | `auto` | `auto`（先尝试 `json_object`，若服务端 400 拒绝则自动回退纯文本） / `json_object` / `off` |
| `VLM_ENABLE_THINKING` | `false` | 本机是 Instruct。默认 **不传** `enable_thinking`（模板里没有该开关）。仅当以后换成 Thinking 检查点时才设 `true`，并把 `VLM_MAX_TOKENS` 调到 `4096`。若显式传 `chat_template_kwargs` 得到 400，剥掉该字段重试 |
| `VLM_IMAGE_FORMAT` | `png` | `png`（默认，无损 6px 红线最清晰）或 `jpeg`（若选 `jpeg`，**强制 `subsampling=0, quality=92`** 防止红线色度发虚） |
| `VLM_GRID_CELL_WIDTH` | `640` | 2×3 拼图单格宽度（像素，兼顾清晰度与 Qwen-VL 视觉 Token 预算） |
| `VLM_GRID_CELL_HEIGHT` | `426` | 2×3 拼图单格高度（像素，保持场景纵横比自适应 letterbox 或等比缩放） |
| `VLM_REF_MAX_SIDE` | `1280` | 单张参考图/场景叠图最长边上限（防超大图撑爆显存与上下文） |
| `VLM_MAX_IMAGES_PER_REQUEST` | `10` | 单次请求最多发送图片数（与 vLLM `--limit-mm-per-prompt` 对齐） |
| `VLM_MAX_CANDIDATES` | `36` | 单轮拼图最多送审候选数（默认 6 页 × 6 格 = 36，按 `solve()` 顺序截断或触发锦标赛） |
| `VLM_ALLOW_CLIENT_BASE_URL` | `0` | 安全开关：`0` 禁止前端任意修改 `base_url`（防 SSRF）；内网调试可设为 `1` |
| `CONTEXTSTROKE_CORS_ORIGINS` | `http://127.0.0.1:5174,http://localhost:5174` | 逗号分隔允许源，`*` 允许全源 |
| `CONTEXTSTROKE_SERVE_FRONTEND` | `0` | 设为 `1` 时，FastAPI 自动托管 `frontend/dist`（服务器单端口全量部署模式） |

> **安全边界**：`GET /api/vlm/status` 仅返回脱敏状态（`api_key_configured: bool`，绝不返回明文 `VLM_API_KEY`）；生产/公网暴露时务必保持 `VLM_ALLOW_CLIENT_BASE_URL=0`。

#### 3.2.2 `vlm/render.py` — 内存级多图渲染与精确遮挡序列提取
参考现有实现 [experiments/pre_stage_a/prepare_cases.py](../experiments/pre_stage_a/prepare_cases.py)、[experiments/pre_stage_b/prepare_selection.py](../experiments/pre_stage_b/prepare_selection.py) 和 [backend/contextstroke/algorithm/graph/export.py](../backend/contextstroke/algorithm/graph/export.py)，全部在内存中基于 Pillow + NumPy 完成，**不落盘临时文件**：

1. **图层画布 LRU 缓存**：
   - Key：`(scene.id, tuple(sorted((l.id, l.depth, l.x, l.y, l.scale, l.background, l.file) for l in scene.layers)), base_style)`；
   - 缓存 `depth_canvases: dict[int, Image.Image]` 与 `crop_box`（复用 `reference_frame(scene)` 逻辑，优先背景层范围，否则整画布）；
   - 避免连续画笔时反复从磁盘读取和缩放 PNG。
2. **双底图风格支持**：
   - `orig`：读取 `scenes_root() / scene.id / layer.file` 原图 RGBA 按 `scale` 缩放后按深度合成；
   - `mask`：复用 `graph/export.py` 中的 `_assign_mask_colors(scene)` 与 `MASK_BG_RGB (#1c2029)`，保持 16 色红线避让纯色色板与前端 `frontend/src/maskPalette.ts` 完全一致，并返回打乱后的 `color_legend`（`[{"color_name", "hex", "object_name"}]`）。
3. **无遮挡参考图 & 真遮挡候选图渲染**：
   - 统一使用 `6px` 亮红实线 `STROKE_RGB = (255, 38, 38)`（线宽按参考画框分辨率自适应：`max(4, round(min(w, h) * 0.005))`，在约 1200px 宽场景下为 6px，与 Pre-Stage A/B 最优线宽一致）；
   - 候选图渲染逐深度从深到浅叠加：`depth_canvases[d]` → 槽位桶 `bucket = floor(mid_z)`（位于 `d-1` 与 `d` 之间的线段画在 `d` 层之上、`d-1` 层之下）；
   - 参考图若最长边超过 `VLM_REF_MAX_SIDE`，等比 `LANCZOS` 缩放到上限内。
4. **2×3 分页对比拼图（`build_contact_sheets`）**：
   - 每页 `cols=3, rows=2`（最多 6 个候选），深色底 `#12141a`，单格尺寸自适应场景宽高比（不超过 `VLM_GRID_CELL_WIDTH × VLM_GRID_CELL_HEIGHT`）；
   - 左上角绘制高对比圆角徽章 `#1`..`#N`（黑底 + 金边 `#f0a202` + 亮黄粗体字 `#ffdc5a`，字号随单元格自适应，确保缩放后仍清晰可辨）；
   - 复用 `graph/export.py` 的 `_load_cjk_font()` 以兼容 macOS / Linux（GPU 服务器常见 Noto/DejaVu 字体）/ Windows。
5. **通用化像素级遮挡序列计算（`compute_candidate_occlusion_summary`）**：
   - 复用 `prepare_cases.py` 中的 1px 加密采样思路，但**彻底移除对 `living_room` 的硬编码**（不写死 11 个物体列表或固定挂画名）；
   - 沿笔触规范方向（`left_to_right` 或近似垂直时 `top_to_bottom`）逐 1px 采样，取最前命中非背景层 `top`，按 `top.depth < z` 判定 `behind` 否则 `in_front_of`；
   - 合并相邻同 `(layer.id, relation)` 段并过滤 `< 2px` 背景噪点，输出：
     - 中文格式：`沙发(前) → 棕色茶几(后) → 沙发(前)`
     - 英文格式：`sofa(front) → brown coffee table(behind) → sofa(front)`
     - `visible_breaks_count: int` 与结构化 `ordered_interactions` 列表（同时可用于前端候选列表悬浮辅助展示）。

#### 3.2.3 `vlm/prompts.py` — 策略注册表与模板组装
把前期消融实验验证有效的策略全部注册为标准化预设（前端下拉框直接从 `/api/vlm/status` 读取此列表，避免前后端硬编码不一致）：

| `strategy_id` | 中文名称 | 视觉输入构成 | 文本注入内容 | 实验依据 / 推荐场景 |
|---|---|---|---|---|
| `s_c`（**有意图时优先**） | 拼图 + 遮挡序列文字 | 图1: 无遮挡参考图<br>图2..K: 2×3 原图拼图 | 全部候选精确像素级前后交互序列文字 | Gemini Pre-Stage B 有意图 Top-1 **50.0%**。迁到本机 8B 后仍作为有意图默认推荐，需重测 |
| `candidate8`（**无意图时优先**） | 复杂守则 + 遮挡三元组 | 图1: 无遮挡参考图<br>图2..K: 2×3 原图拼图 | 8类空间意图详细软守则 + 仅直接遮挡三元组（`export_relation_triplets` 仅保留 `occluded / coplanar_overlap`） | 仓库外 `prompt_candidate` 消融里 Top-3 / MRR 综合最高。Prompt 原文必须外置拷贝；在本机 8B 上与 `s_c` 对照，不预设胜负 |
| `candidate2` | 精简守则（纯视觉） | 图1: 无遮挡参考图<br>图2..K: 2×3 原图拼图 | 8类空间意图精简版软守则（无场景图文字） | 同上消融中 Prompt 最短。一期可后补 |
| `candidate3` | 精简守则 + 场景叠图 | 图1: 无遮挡参考图<br>图2: 场景遮挡叠图 (`render_graph_overlay_png`)<br>图3..K: 2×3 原图拼图 | 8类空间意图精简版软守则 | 同上消融中开放笔触与换序一致性较好。一期可后补 |
| `m_c` | 纯色 Mask + 遮挡序列文字 | 图1: 原图参考图<br>图2: 纯色 Mask 参考图<br>图3..K: 2×3 纯色 Mask 拼图 | 打乱色卡 + 全部候选精确前后交互序列文字 | 背景纹理极其复杂、前景与背景低对比度场景 |
| `m_b` | 纯色 Mask（纯视觉） | 图1: 原图参考图<br>图2: 纯色 Mask 参考图<br>图3..K: 2×3 纯色 Mask 拼图 | 打乱色卡（无候选文字序列） | 对比纯色 Mask 视觉增强效果 |
| `s_b` | 纯视觉拼图基准 | 图1: 无遮挡参考图<br>图2..K: 2×3 原图拼图 | 无软守则、无场景图、无遮挡序列 | 消融对比基线 |

**关键模板设计细节**：
- **双语支持（`lang: "zh" | "en"`）**：一期只要求中文（图层名与用户意图都是中文）。英文模板留接口，对应材料在仓库外的 `prompt_candidate/runs_en`，有原文再补。
- **意图自适应切换**：
  - 当 `user_intent` 为空时，自动填充 `intent_free` 任务目标块（通用三维物理常识与自然纵深层次）；
  - 当 `user_intent` 非空时，自动填充 `intent_guided` 任务目标块（严格以用户指定意图为主导，同时辅以 3D 物理常识）。
- **统一输出 JSON Schema**（兼容全部策略）：
  ```json
  {
    "best_choice": "#1",
    "top3_ranking": ["#1", "#2", "#3"],
    "inferred_intent": "简述从笔触形态与物体结构推断出的空间意图类别（如：单物体缠绕、后方绕过+搭挂）",
    "selection_rationale": "用 1~2 句话总结为什么首选该方案以及它相比其他候选的优势",
    "top3_eval": [
      {
        "option": "#1",
        "plausibility_score": 5,
        "is_physically_plausible": true,
        "perceived_behavior": "一句话概括该候选与主要物体的前后遮挡关系",
        "reason": "简述推荐该候选的理由"
      }
    ],
    "eliminated_implausible": [
      {
        "option": "#8",
        "reason": "简述其明显违背物理常识或意图的原因"
      }
    ]
  }
  ```
- **场景图范围参数（`scene_graph_scope: "local" | "global"`）**：`candidate3` 与 `candidate8` 默认可用 `local`（仅当前笔触命中物体 + 1 跳重叠邻近物体，显著减少复杂场景噪音与 Token 数）或 `global`（全场景），并支持 `include_depth_levels: bool`（默认 `true` 用于三元组、`false` 用于叠图，前端均可调）。

#### 3.2.4 `vlm/client.py` — 面向 Qwen-VL（OpenAI 兼容）的异步客户端
基于已安装依赖 `httpx.AsyncClient` 实现（无需强制新增 `openai` SDK）：

1. **请求构造**：
   - Endpoint：`POST {base_url}/chat/completions`
   - Headers：`Authorization: Bearer {api_key}`，`Content-Type: application/json`
   - Messages：
     - `system`（简短角色锚定，确保严格输出 JSON）
     - `user`：`content` 为标准 OpenAI Vision 数组，按序放入 `[{"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}, ..., {"type": "text", "text": prompt_text}]`
     > **注意 Qwen-VL 图片顺序规范**：先放全部图像（与 Prompt 中的「图 1…图 K」严格一一对应），最后放完整文本指令（或在每张图前插入极短标签如 `{"type": "text", "text": "[图 1：无遮挡参考图]"}` — 建议通过实验一致的「图1..图K 在前 + 完整 Prompt 在后」作为默认，确保与已验证 Prompt 完全一致）。
2. **Qwen-VL / vLLM 专项兼容处理**：
   - **动态模型发现**：若 `VLM_MODEL` 为空，首次调用或 `/api/vlm/status` 自动请求 `GET {base_url}/models` 取 `data[0].id` 并缓存；
   - **`response_format` 自适应回退**：当 `VLM_JSON_MODE=auto` 且 `enable_thinking != true` 时，优先附带 `"response_format": {"type": "json_object"}`；若上游返回 HTTP 400 且报错提及 `response_format` / `guided_json` / `thinking`，自动去掉该字段重试一次；
   - **思考开关**：本机 Qwen3-VL-8B-Instruct 的 chat template 没有思考块。`VLM_ENABLE_THINKING=false`（默认）时 **不要** 往请求里塞 `chat_template_kwargs`。只有 `enable_thinking=true`（以后换 Thinking 权重）才附加 `"chat_template_kwargs": {"enable_thinking": true}`；若上游 400 且报未知字段，剥掉重试并记 warning。解析器仍要能剥离 `<think>` 和 `message.reasoning_content`，避免换模型时崩。
   - **多图上限诊断**：若上游返回 400 且错误文本包含 `limit-mm-per-prompt`、`At most`、`image` count 超限等关键词，包装为可读的中文错误提示：
     > `上游 Qwen-VL 服务限制了单次请求图片数量（当前需发送 X 张）。请在 GPU 服务器启动 vLLM 时增加参数：--limit-mm-per-prompt '{"image": 12}'，或在前端调试面板减小「最大候选数」。`
   - **上下文超长诊断**：若上游报错 `maximum context length` / `max_model_len`，提示减小拼图分辨率（`VLM_GRID_CELL_WIDTH/HEIGHT`）或调大服务端 `--max-model-len`。
   - **连接与重试**：仅对网络超时、`429`、`502`、`503`、`504` 做指数退避重试（`1s → 2s`），对 `400/401/404` 立即失败；当客户端取消请求（FastAPI 检测到断开或前端 Abort）时立刻中止上游请求。

#### 3.2.5 `vlm/parser.py` — 鲁棒解析与 ID 反映射
Qwen-VL 在实际部署中常见输出变体：前后带 `<think>...</think>`、带 Markdown 代码块、选项编号写成 `"3"` / `"#03"` / `"方案3"` / `"C03"`、或 `best_choice` 与 `top3_ranking[0]` 不一致。解析器必须全覆盖处理：

1. **提取并剥离 `<think>`**：正则提取所有 `<think>([\s\S]*?)</think>` 拼入 `thinking_text`，剩余正文用于 JSON 提取（同时也兼容 OpenAI 响应中部分 vLLM 版本返回的 `message.reasoning_content` 字段！）。
2. **多层 JSON 提取**：
   - 优先匹配 ```` ```json ... ``` ```` 代码块；
   - 其次直接 `json.loads(text)`；
   - 再其次定位最外层平衡 `{ ... }` 子串；
   - 若因尾随逗号（`, }` / `, ]`）失败，做轻量正则清洗后重试解析。
3. **编号归一化与边界校验**：
   - `normalize_option(raw)`：匹配数字并格式化为 `f"#{int(num)}"`；
   - 严格检查归一化后的 `#k` 是否在 `option_to_track_id` 合法集合内，丢弃幻觉编号并写入 `parse_warnings`；
   - 若 `best_choice` 合法但未排在 `top3_ranking[0]`，自动将其前置并去重截断至最多 3 项；若 `best_choice` 缺失但 `top3_ranking` 非空，自动取 `top3_ranking[0]` 兜底；
   - 若 JSON 完全解析失败，**不抛 500 崩溃**，返回 `status: "parse_error"`（含 `raw_response`、`thinking`、与回退默认候选），让前端仍可打开调试面板排查问题！

#### 3.2.6 `vlm/service.py` — 编排核心与边界处理
1. **输入与确定性对齐**：
   - 接收 `(scene_id, depths, stroke, options)`，后端调用 `apply_depths(load_scene(scene_id), depths)` 与 `solve(scene, stroke)` 得到确定性 `tracks`（`id = "1", "2", ..., str(N)`）；
   - 同时计算每条 track 的紧凑签名（与前端 `trackSignature` 一致或直接返回 `track_id` 列表校验），保证映射绝对不会错位。
2. **边界短路**：
   - `N == 0`：返回 `status="no_candidates"`，不调用 Qwen-VL；
   - `N == 1`（且未勾选 `force_single`）：直接返回 `status="single_candidate"`，`best_track_id="1"`，耗时 < 50ms，零模型开销。
3. **候选数量超限处理（`N > max_candidates` 或页数导致总图数 `> max_images_per_request`）**：
   - 先根据 `max_images_per_request` 反推单轮最大可用拼图页数 `max_pages = max_images_per_request - num_ref_images`，最大单轮候选数 `single_pass_cap = min(max_candidates, max_pages * 6)`；
   - 若 `N <= single_pass_cap`：直接单轮全量选优；
   - 若 `N > single_pass_cap`：支持两种策略（默认 `tournament`，可选 `truncate`）：
     - `truncate`：保留几何排序前 `single_pass_cap` 条送审并在结果中标注 `truncated_from: N`；
     - `tournament`（推荐默认，仅在 `N > 36` 罕见超复杂笔触时触发）：分批做初赛选出每组 Top-3 晋级，再进决赛单轮输出最终 JSON。
4. **随机打乱与可选「双排列一致性校验（`dual_perm`）」**：
   - 默认 `shuffle=True`，生成随机 `seed`（或使用请求传入的 `seed` 便于复现），打乱候选并分配 `#1..#N`；
   - 若用户勾选 `dual_perm=True`（防位置偏差模式，默认关）：生成两个保证顺序不同的排列 `perm_1`、`perm_2`，通过 `asyncio.gather` 提交两次请求。单张 4090 上两条上万 token 的多图请求会在 vLLM 里排队，墙钟时间接近两次推理之和，前端要按这个预期显示耗时：
     - 若两次 `best_track_id` 相同 → `consistency.agreed = True`，直接采用；
     - 若不同 → 计算两轮 Top-3 的倒数排名融合分（RRF：`Σ 1/(rank)`，并列优先 `perm_1`），标明 `consistency.agreed = False` 并返回两轮各自的选择供前端展示！
5. **CPU/IO 隔离**：
   - `solve()`、Pillow 渲染与拼图制作全部通过 `await asyncio.to_thread(...)` 执行，绝不阻塞 FastAPI 事件循环。
6. **调试资产存储（`vlm/debug_store.py`）**：
   - 每次调用生成 `run_id = uuid4().hex[:12]`，将本次发送给 Qwen-VL 的每张图片字节存入有界内存 LRU（默认最多保留最近 `20` 次 run 或总计 `128 MB`，避免内存泄漏）；
   - 响应中仅返回图片元信息与 URL：`/api/vlm/runs/{run_id}/images/{index}`（按需加载，不撑大 JSON 响应）。

---

## 4. 后端 HTTP API 契约（`backend/contextstroke/server/api.py`）

新增 4 个端点，全部挂载在 `/api/vlm/*` 命名空间下，不破坏任何现有 `/api/*` 接口。

### 4.1 `GET /api/vlm/status` — 获取服务状态、模型信息与可用策略
用于前端初始化展示顶栏连接指示灯、填充策略下拉框与设置弹窗默认值。

**Response `200 OK`**:
```json
{
  "configured": true,
  "reachable": true,
  "error": null,
  "provider": "openai_compatible",
  "base_url": "http://127.0.0.1:8000/v1",
  "model": "Qwen3-VL-8B-Instruct",
  "available_models": ["Qwen3-VL-8B-Instruct"],
  "api_key_configured": true,
  "allow_client_base_url": false,
  "defaults": {
    "strategy": "s_c",
    "lang": "zh",
    "scene_graph_scope": "local",
    "include_depth_levels": true,
    "shuffle": true,
    "dual_perm": false,
    "temperature": 0.1,
    "max_tokens": 1536,
    "max_candidates": 36,
    "max_images_per_request": 10,
    "enable_thinking": "false"
  },
  "strategies": [
    {
      "id": "s_c",
      "name": "拼图 + 遮挡序列（有意图优先）",
      "description": "2×3 拼图加上求解器算出的精确前后序列。Gemini 上有意图选优最好，本机 8B 需重测",
      "uses_solid_mask": false,
      "uses_overlay_image": false,
      "uses_triplets": false,
      "uses_occlusion_text": true
    }
    // ... candidate8, candidate2, candidate3, m_c, m_b, s_b
  ]
}
```
> **注意**：`GET /api/vlm/status` 探测上游 `/v1/models` 时应使用短超时（如 `3s`），即使 Qwen-VL 尚未启动也必须快速返回 `200 OK`（`reachable: false` + 明确 `error` 原因），绝不能让前端主页加载卡死。

### 4.2 `POST /api/vlm/test` — 主动连通性与配置测试
前端在设置弹窗点击「测试连接」时调用。

**Request**:
```json
{
  "base_url": "http://127.0.0.1:8000/v1",   // 仅当 VLM_ALLOW_CLIENT_BASE_URL=1 时生效，否则忽略或返回 400
  "model": "Qwen3-VL-8B-Instruct",
  "probe_vision": false                    // 可选：true 时发送一张 32x32 纯色测试图验证多模态通路
}
```

**Response `200 OK`**:
```json
{
  "ok": true,
  "latency_ms": 142,
  "resolved_model": "Qwen3-VL-8B-Instruct",
  "available_models": ["Qwen3-VL-8B-Instruct"],
  "vision_probe_ok": null,
  "message": "连接成功，已检测到模型 Qwen3-VL-8B-Instruct"
}
```

### 4.3 `POST /api/vlm/select` — 执行 Qwen-VL 深度候选选优
核心业务接口。

**Request**:
```json
{
  "scene": "living_room",
  "depths": { "plant": 1, "sofa": 7, "painting": 11 },
  "stroke": [[120.5, 310.0], [280.0, 295.2], [450.1, 340.8]],

  "user_intent": "丝巾从沙发后方绕过并搭在棕色茶几边缘",
  "strategy": "s_c",
  "lang": "zh",
  "scene_graph_scope": "local",
  "include_depth_levels": true,
  "shuffle": true,
  "seed": null,
  "dual_perm": false,

  "model": null,
  "temperature": null,
  "max_tokens": null,
  "enable_thinking": null,
  "max_candidates": 36
}
```

**Response `200 OK`**:
```json
{
  "status": "ok",                          // "ok" | "single_candidate" | "no_candidates" | "parse_error"
  "run_id": "a7f9c12e8b04",
  "strategy": "s_c",
  "lang": "zh",
  "intent_mode": "intent_guided",          // "intent_free" | "intent_guided"
  "model": "Qwen3-VL-8B-Instruct",
  "total_candidates": 16,
  "evaluated_candidates": 16,

  "best_track_id": "15",
  "best_option": "#5",
  "top3": [
    {
      "rank": 1,
      "track_id": "15",
      "option": "#5",
      "summary": "3-4 → 4-5 → 3-4",
      "occlusion_text": "挂灯(前) → 挂灯(后) → 挂灯(前)",
      "plausibility_score": 5,
      "is_physically_plausible": true,
      "perceived_behavior": "红线在吊灯线处呈规律前后交替缠绕",
      "reason": "最符合绕细长吊线缠绕的空间规律"
    }
  ],
  "inferred_intent": "单物体缠绕（围绕吊灯悬吊线交替缠绕）",
  "selection_rationale": "方案 #5 在吊灯线两侧急折返处呈现规律的前后交替遮挡，相比平面覆盖方案更符合三维空间缠绕直觉。",
  "eliminated": [
    {
      "track_id": "2",
      "option": "#11",
      "reason": "从贴墙挂画后方穿过，违背物理常识"
    }
  ],

  "consistency": null,                     // dual_perm=true 时返回: { "agreed": true, "perm1_best_track_id": "15", "perm2_best_track_id": "15", "note": "..." }
  "parse_warnings": [],
  "timing_ms": {
    "solve": 48,
    "render": 310,
    "vlm": 4820,
    "total": 5178
  },
  "usage": {
    "prompt_tokens": 9420,
    "completion_tokens": 312,
    "total_tokens": 9732
  },

  "debug": {
    "seed": 8392014,
    "option_to_track_id": { "#1": "7", "#2": "1", "#5": "15" },
    "images": [
      { "index": 0, "label": "图 1：无遮挡完整笔触参考图", "url": "/api/vlm/runs/a7f9c12e8b04/images/0", "width": 1280, "height": 853 },
      { "index": 1, "label": "图 2：候选拼图 第 1 页 (#1–#6)", "url": "/api/vlm/runs/a7f9c12e8b04/images/1", "width": 1968, "height": 888 }
    ],
    "prompt": "你是一名严谨的三维空间理解与视觉设计评审专家...",
    "thinking": null,
    "raw_response": "{...}",
    "parsed_json": { "...": "..." }
  }
}
```

**错误码约定**：
- `400`：参数不合法（无效策略名、非法笔触坐标、上游明确报错如多图超限/上下文超长，返回清晰中文 `detail`）；
- `404`：场景不存在；
- `502` / `503`：无法连接 Qwen-VL 服务器或上游服务异常；
- `504`：Qwen-VL 推理超时。

### 4.4 `GET /api/vlm/runs/{run_id}/images/{index}` — 获取调试输入图
从 `vlm/debug_store.py` 内存 LRU 返回对应的 PNG/JPEG 二进制图像（`Cache-Control: private, max-age=600`），超期或被淘汰则返回 `404`。

---

## 5. 前端详细设计（`frontend/src/`）

### 5.1 新增与修改文件清单

| 文件路径 | 操作 | 职责 |
|---|---|---|
| `frontend/src/types.ts` | 修改 | 新增 `VlmStatus`、`VlmStrategyMeta`、`VlmSelectOptions`、`VlmSelectResult`、`VlmTopItem`、`VlmEliminatedItem`、`VlmDebugInfo` 等类型 |
| `frontend/src/api.ts` | 修改 | 新增 `fetchVlmStatus()`、`testVlmConnection()`、`selectCandidateWithVlm(payload, signal)`；`request()` 支持传入 `AbortSignal` 与长超时提示 |
| `frontend/src/vlmSettings.ts` | 新增 | `localStorage` 持久化前端偏好（`strategy`、`lang`、`autoRun`、`autoApplyChoice`、`sceneGraphScope`、`shuffle`、`dualPerm`、`enableThinking`、`maxCandidates`、`modelOverride`） |
| `frontend/src/components/CandidatePanel.vue` | 修改 | 在候选列表上方嵌入「Qwen-VL 智能选优」控制卡与结果摘要卡；候选行增加 `VLM 首选 / #2 / #3 / 淘汰` 徽章与排序切换（几何默认 vs VLM 优先） |
| `frontend/src/components/VlmDebugModal.vue` | 新增 | 调试抽屉/弹窗：3 页签展示「发送图像（带灯箱与 `#k ↔ 候选ID` 对照表）」「Prompt 原文（一键复制）」「原始响应 / Thinking / 解析 JSON / 耗时与 Token」 |
| `frontend/src/components/VlmSettingsModal.vue` | 新增 | Qwen-VL 服务状态与参数设置弹窗：查看连接状态、切换服务器可用模型、设置温度/思考开关/最大候选数、一键「测试连接」 |
| `frontend/src/App.vue` | 修改 | 顶栏新增紧凑 `VLM 状态指示按钮`；维护 `vlmStatus`、`vlmRunning`、`vlmResult`、`vlmError`、`vlmAbortController`、`vlmToken`；编排松笔后自动/手动触发、状态重置与取消逻辑 |
| `frontend/vite.config.ts` | 修改 | 支持 `VITE_API_TARGET` 环境变量；为 `/api` 代理增加 `timeout: 180000`、`proxyTimeout: 180000` 防止长推理被 Vite 开发代理提前断开 |

### 5.2 前端交互细节与防竞态设计

1. **顶栏集成（保持简洁不拥挤）**：
   - 在顶栏右侧 `scene-tools` 旁增加一个状态胶囊按钮，例如：`● Qwen-VL`（绿点=已连通、琥珀脉动=推理中、灰/红点=未连接）；
   - 点击弹出 `VlmSettingsModal.vue`，查看/刷新 `/api/vlm/status` 并执行连接测试。
2. **`CandidatePanel.vue` 中的 VLM 选优区设计**：
   - **意图输入框**：单行文本框，支持回车直接触发选优，留空即 `intent_free` 模式；
   - **操作栏**：
     - 主按钮 **`Qwen-VL 选优`**（无笔触或仅 0 条候选时禁用；推理中切换为显示已耗时如 `选优中 4.2s…` + **`取消`** 按钮）；
     - 开关 **`松笔自动`**（默认关闭，用户可一键开启，开启后每次新画笔触且候选数 `> 1` 时自动在 `/api/solve` 后触发选优）；
   - **策略快捷栏**：
     - 策略下拉框（动态来自 `/api/vlm/status` 的 `strategies`）；
     - 语言切换 `中 / EN`；
     - 折叠高级选项（场景图范围 `局部 / 全局`、随机打乱、双排列一致性验证、思考模式开关）；
   - **结果摘要卡**（有 `vlmResult` 时展示）：
     - 推断意图（chip 标签）+ 推荐理由（2~3 行文本）；
     - **Top-3 快捷切换药丸**：点击任意一条直接 `emit('select', item.trackId)`，视口瞬间切换到该深度候选并显示该条的 `perceived_behavior` 和 `reason`；
     - 双排列模式显示一致性标识（`换序一致 ✓` / `换序漂移 ⚠`）；
     - 若返回 `parse_error`，显示琥珀色降级提示「模型回复未通过严格 JSON 校验，点击查看原始输出」；
     - 底部操作：`查看调试详情`（打开 `VlmDebugModal`）与 `重新选优`（换新随机 seed 再跑一次）。
   - **候选列表联动**：
     - 列表顶部增加小切换：`排序：几何默认 | VLM 推荐`；
     - VLM 选出的 Top-1 在行内展示金色 **`VLM 首选`** 标签，Top-2/3 展示 **`VLM #2` / `VLM #3`**，被淘汰项展示低调红色 **`不合理`** 标签（hover `title` 显示淘汰理由）。
3. **竞态与生命周期管理（与现有 `token` / `graphToken` 风格完全一致）**：
   - 维护递增 `vlmToken` 与 `vlmAbortController: AbortController | null`；
   - 定义统一 `cancelVlm(clearResult = true)`，在以下任意事件触发时立刻调用：
     - `onStroke()`（新画一笔）
     - `clearStroke()`（清除笔触）
     - `loadScene()`（切换场景）
     - `watch(depthSignature)`（调整图层深度导致重新求解）
     - `persistTransform()` / `onBackground()`（图层位置/背景变化导致重新求解）
     - `onImportCandidate()`（导入外部候选 JSON 时**不自动覆盖**用户导入的候选，仅清除旧 VLM 结果，等待用户按需点击选优）
   - 若用户正在等待 VLM 返回期间**手动点击了某条候选**（记录 `userManuallyPickedDuringVlm = true`），VLM 返回后仍展示推荐结果与徽章，但**不强行抢夺用户刚手动点选的视角**（可在摘要卡提供一键「应用 VLM 首选」按钮）。

---

## 6. 本机 Qwen3-VL-8B-Instruct 对接

启动命令与显存约束见第 0 节。本节是接入多图选优时要对齐的参数。vLLM 只绑 `127.0.0.1:8000`，不要对公网开 `--host 0.0.0.0`，除非另外做了鉴权。

### 6.1 启动后必查的 4 项

1. **多图数量上限**：
   - `s_c` / `candidate8` / `candidate2` 在 32 条候选时 = 1 张参考图 + 6 张 2×3 拼图 = **7 张图**；`candidate3` / `m_c` 最多 **8 张图**。
   - `solve()` 默认上限是 256 条。先前客厅实验是 16–32 条，落在单轮 36 条以内；更复杂的笔触仍可能超过 `VLM_MAX_IMAGES_PER_REQUEST`，保留截断 / 锦标赛。
   - 第 0 节的启动命令已经带 `--limit-mm-per-prompt '{"image": 12}'`。漏掉这个参数时，vLLM 常把单条 prompt 限制成 1 张图。
2. **视觉 Token 按 32×32 估算**（本检查点 `patch_size=16`、`merge_size=2`，token 数 ≈ 像素 / 1024，再对齐到 32 的倍数）：

   | 拼图单格 (`W×H`) | 2×3 整页像素 | 单页视觉 Token（量级） | 32 候选（1 参考 + 6 拼图）量级 | 服务端 `--max-model-len` |
   |---|---|---|---|---|
   | `640 × 426`（**默认**） | `1968 × 888` | ~1,700 | ~12k–15k（含参考图与文本） | **24576**（本机默认） |
   | `512 × 342`（24576 起不来时） | `1584 × 720` | ~1,100 | ~9k–12k | **16384** |
   | `720 × 480` | `2208 × 996` | ~2,100 | ~16k–19k | 单张 4090 上不作为默认 |

   上表是量级，实际以 vLLM 返回的 `prompt_tokens` 为准。参考图另计，并受 `VLM_REF_MAX_SIDE` 限制。
3. **思考模式**：本权重是 Instruct，默认不传 `enable_thinking`。调试弹窗仍展示 `thinking` 字段，本模型上预期为 `null`。
4. **图像编码**：保持 `VLM_IMAGE_FORMAT=png`。改 jpeg 时强制 `subsampling=0, quality=92`（4:4:4），避免 6px 红线色度发虚。本机回环传输 PNG，没有带宽理由改 jpeg。

### 6.2 本机日常开发（默认）

`backend/.env`（并提交不含密钥的 `.env.example`）：

```ini
VLM_BASE_URL=http://127.0.0.1:8000/v1
VLM_API_KEY=EMPTY
VLM_MODEL=
VLM_ENABLE_THINKING=false
VLM_TEMPERATURE=0.1
VLM_MAX_TOKENS=1536
CONTEXTSTROKE_SERVE_FRONTEND=0
```

三个进程：

```bash
# 终端 1：vLLM，命令见第 0 节，确认 GET /v1/models 返回 Qwen3-VL-8B-Instruct
# 终端 2：后端
cd backend && ./.venv/bin/python -m uvicorn contextstroke.server.api:app --host 127.0.0.1 --port 8001
# 终端 3：前端
cd frontend && npm run dev
```

浏览器打开 `http://127.0.0.1:5174/`。

### 6.3 远程演示（可选，单端口）

需要给另一台电脑看时再构建静态包，并让 FastAPI 托管 `frontend/dist`：

```ini
CONTEXTSTROKE_SERVE_FRONTEND=1
CONTEXTSTROKE_CORS_ORIGINS=http://127.0.0.1:8001,http://localhost:8001
```

```bash
cd frontend && npm ci && npm run build
cd backend && ./.venv/bin/python -m uvicorn contextstroke.server.api:app --host 127.0.0.1 --port 8001
```

对方用 `ssh -N -L 8001:127.0.0.1:8001 <user>@<this-server>` 打开 `http://127.0.0.1:8001/`。vLLM 继续只听本机 8000，由 ContextStroke 后端转发，不单独暴露。

> **FastAPI 静态托管实现要点**（`server/api.py`）：
> 当 `CONTEXTSTROKE_SERVE_FRONTEND=1` 且 `frontend/dist/index.html` 存在时，在**所有 `/api/*` 路由注册之后**挂载 `/assets` 静态目录并添加 SPA catch-all 路由返回 `index.html`（确保不拦截 `/api/*` 404）。

---

## 7. 给执行 Agent 的分阶段实施路线图

> **执行顺序要求**：严格按 Phase 0 → Phase 1 → Phase 2 → Phase 3 → Phase 4 推进。Phase 0 只拉起 vLLM。每个后续 Phase 结束时必须跑通对应自动化测试后再进入下一 Phase。

### Phase 0：拉起本机 vLLM
按第 0 节安装支持 `Qwen3VLForConditionalGeneration` 的 vLLM，用给定命令启动，`GET /v1/models` 与一次带 1 张小图的 `/v1/chat/completions` 都返回 200 后再进 Phase 1。这一步不改 ContextStroke 代码。

### Phase 1：后端 VLM 核心引擎（纯 Python，不触碰 HTTP 层）
1. 创建 `backend/contextstroke/vlm/config.py` 与 `types.py`：
   - 实现环境变量加载（支持读取 `backend/.env`，环境变量优先于 `.env`）；
   - 定义完整请求/响应/配置数据结构。
2. 创建 `backend/contextstroke/vlm/render.py`：
   - 实现带 LRU 缓存的 `orig` / `mask` 图层画布合成（复用 `graph/export.py` 色板与字体加载）；
   - 实现 `render_reference_stroke`、`render_candidate_occlusion`、`build_contact_sheets`（支持 `png` 与 `4:4:4 jpeg`）；
   - 实现场景无关的 `compute_candidate_occlusion_summary`（1px 加密采样、中英双语序列文本）。
3. 创建 `backend/contextstroke/vlm/prompts.py`：
   - 一期先实现中文 `s_c` 与 `candidate8`（Prompt 原文从既有实验脚本拷贝，仓库内没有 `prompt_candidate/` 时向用户要原文，禁止凭规划书编造守则正文）。`candidate2`、`candidate3`、`m_c`、`m_b`、`s_b` 与英文模板留注册表空位，有原文再补；
   - 实现 `intent_free` / `intent_guided` 动态注入；
   - `candidate8` 的「仅遮挡三元组」直接复用 `graph/export.py` 的 `export_relation_triplets` 过滤 `occluded or coplanar_overlap` 条目（英文模式下将谓词映射为英文 `occludes in front` / `coplanar overlap`）；
   - `candidate3` 的场景叠图直接复用 `graph/export.py` 的 `render_graph_overlay_png`。
4. 创建 `backend/contextstroke/vlm/parser.py`：
   - 实现 `<think>` / `reasoning_content` 提取、多策略 JSON 抽取、编号归一化（`#1`..`#N`）、合法性校验与 `option → track_id` 反映射。
5. 创建 `backend/contextstroke/vlm/client.py`、`debug_store.py`、`service.py`：
   - 实现 `httpx.AsyncClient` OpenAI 兼容调用（含自动模型发现、`json_object` 自动回退、默认不传 `enable_thinking`、多图/上下文错误中文诊断、指数退避重试）；
   - 实现有界 LRU 内存调试图存储；
   - 实现 `select_best_candidate` 编排（含 `N=0/1` 短路、超限截断/锦标赛、`dual_perm` 并发换序一致校验、`asyncio.to_thread` 卸载 CPU 渲染）。
6. **Phase 1 验收**：编写 `backend/tests/test_vlm_core.py`，跑通 `pytest -q`。

### Phase 2：后端 FastAPI 接入与双模式部署支持
1. 修改 `backend/contextstroke/server/api.py`：
   - 读取 `CONTEXTSTROKE_CORS_ORIGINS` 配置 `CORSMiddleware`；
   - 新增 `GET /api/vlm/status`、`POST /api/vlm/test`、`POST /api/vlm/select`、`GET /api/vlm/runs/{run_id}/images/{index}`；
   - 按 `CONTEXTSTROKE_SERVE_FRONTEND=1` 条件挂载 `frontend/dist`（置于 `/api/*` 路由之后）；
   - 保持 FastAPI `async def` 端点支持客户端断连取消。
2. 新增 `backend/.env.example`，核对 `backend/requirements.txt`（现有 `httpx>=0.27`、`pillow>=10.0`、`numpy>=2.0`、`pydantic>=2.0` 已完全满足需求，**无需引入重量级 SDK**）。
3. **Phase 2 验收**：编写 `backend/tests/test_vlm_api.py`（使用 `httpx.MockTransport` 或 `monkeypatch` 模拟 Qwen-VL 正常返回、`<think>` 返回、畸形 JSON 降级、多图超限 400、上游 503/超时等场景），确保全部 `backend/tests/` 零外网依赖通过 `pytest -q`。

### Phase 3：前端接入、策略配置与调试面板
1. 更新 `frontend/vite.config.ts`（环境变量 `VITE_API_TARGET` + `/api` 代理超时调至 `180000ms`）。
2. 更新 `frontend/src/types.ts`、`frontend/src/api.ts`，新增 `frontend/src/vlmSettings.ts`。
3. 新增 `frontend/src/components/VlmSettingsModal.vue` 与 `frontend/src/components/VlmDebugModal.vue`（保持与现有深色系 `#1b1b1b` / `#2a2a2a` / `#f0a202` 视觉风格一致）。
4. 更新 `frontend/src/components/CandidatePanel.vue` 与 `frontend/src/App.vue`：
   - 顶栏增加 `VLM 状态胶囊`；
   - 右侧候选面板集成意图输入、策略选择、一键/自动选优、Top-3 快捷切换与候选行徽章；
   - 完整接好 `AbortController` + `vlmToken` 竞态保护与手动点选不抢焦逻辑。
5. **Phase 3 验收**：在 `frontend/` 执行 `npm run type-check` 与 `npm run build`，均零报错通过。

### Phase 4：文档同步与端到端联调验收
1. 同步更新仓库根目录 [AGENTS.md](../AGENTS.md)（补充 `vlm/` 目录说明、VLM API、环境变量与前端交互备忘）与 [README.md](../README.md)（补充 Qwen-VL 配置与双模式启动章节）。
2. 在本机已启动的 vLLM（第 0 节）上执行第 8 节端到端冒烟清单。

---

## 8. 测试与验收标准

### 8.1 自动化测试要求（离线 CI 必过）

| 测试文件 | 覆盖要点 |
|---|---|
| `backend/tests/test_vlm_core.py` | 1. 渲染器在 `blocks` 场景上正确产出 `orig`/`mask` 参考图、候选遮挡图与 2×3 拼图尺寸及非空像素；<br>2. `compute_candidate_occlusion_summary` 正确识别前后顺序与打断次数（场景无关，不依赖 `living_room`）；<br>3. 已落地的策略（至少中文 `s_c`、`candidate8` × `intent_free`/`intent_guided`）成功组装且无未替换占位符；<br>4. `parser.py` 覆盖标准 JSON、Markdown fenced JSON、`<think>...</think>` 前缀、尾随逗号、`"3"`/`"方案3"` 编号归一、越界编号剔除、完全非法输出降级为 `parse_error`；<br>5. `option_to_track_id` 双向映射及 `dual_perm` 一致/分歧融合逻辑；<br>6. `debug_store.py` LRU 淘汰策略生效。 |
| `backend/tests/test_vlm_api.py` | 1. `GET /api/vlm/status` 在上游可达与不可达两种状态下均快速返回 `200` 且绝不泄露 `VLM_API_KEY`；<br>2. `POST /api/vlm/select` 在 `blocks` 场景走完整求解 → 渲染 → Mock Qwen-VL → 反映射，并返回可访问的 `GET /api/vlm/runs/{run_id}/images/0`；<br>3. 上游返回多图超限 400 / 超时 / 503 时映射为可读中文错误；<br>4. `N=0`（全 off 笔触）与 `N=1` 正确短路；<br>5. `VLM_ALLOW_CLIENT_BASE_URL=0` 时拒绝前端传入任意 `base_url`。 |
| `frontend` 检查 | `npm run type-check` 与 `npm run build` 均退出码 `0`。 |

### 8.2 真实 Qwen-VL 服务联调验收清单（手工/浏览器冒烟）
1. **本机三进程验证**：vLLM 在 `127.0.0.1:8000`，后端 `8001`，前端 `5174`。顶栏显示绿点与 `Qwen3-VL-8B-Instruct`；「测试连接」返回延迟与模型列表。
2. **无意图选优验证**：在 `living_room` 画一条缠绕吊灯线或穿过沙发/茶几的笔触：
   - 松笔后 < 300ms 立即展示全部几何候选；
   - 点击「Qwen-VL 选优」（无意图用 `candidate8`），返回 Top-1/Top-3、推断意图与推荐理由，3D 视口切换至首选候选，列表高亮对应徽章。记下 `usage.prompt_tokens`，对照第 6.1 节的量级。
3. **有意图选优验证**：输入意图（如「丝巾从棕色茶几后方绕过」）使用 `s_c`，再切一次 `candidate8` 做对照。本机 8B 的结果单独记录。
4. **调试面板验证**：点击「查看调试详情」，能清晰放大查看发给 Qwen-VL 的参考图与 2×3 拼图、核对 `#k ↔ 候选ID` 映射、查看完整 Prompt、Thinking（如有）与原始 JSON。
5. **竞态与取消验证**：点击选优后立刻点击「取消」或画新笔触，旧请求中止且不会覆盖新笔触的选中状态。
6. **单端口演示（可选）**：`npm run build` 后设置 `CONTEXTSTROKE_SERVE_FRONTEND=1`，后端仍听 `127.0.0.1:8001`，本机打开 `http://127.0.0.1:8001/` 走通上述流程。远程访问走 SSH 隧道，不把 vLLM 的 8000 暴露到公网。

---

## 9. 已知风险与缓解措施

| 风险 | 影响 | 缓解设计 |
|---|---|---|
| 本机是 8B Instruct，历史高分来自 Gemini 网页 | 纯视觉策略在这张卡上的 Top-1 可能明显低于文档里的旧数字 | 有意图默认 `s_c`（精确遮挡文字），无意图用 `candidate8` 对照。前端可切换。`dual_perm` 默认关，打开时期望延迟约等于两次推理 |
| 单张 4090 装 17GB 权重后上下文余量有限；漏配 `--limit-mm-per-prompt` | 服务起不来，或上游 400（多图 / 上下文超长） | 默认 `--max-model-len 24576`、图片上限 12、单格 `640×426`。起不来就降到 16384 并缩小拼图。报错返回中文修复提示 |
| 以后若换成 Qwen3-VL-Thinking，思考文本会占满 `max_tokens` | 响应变慢或 JSON 被截断 | 当前检查点不传 `enable_thinking`。解析器仍兼容 `<think>` 与 `reasoning_content`。Vite 代理超时 180s |
| CPU 密集型 Pillow 渲染阻塞异步服务 | 并发请求或其他接口卡顿 | 图层画布 LRU 缓存 + `asyncio.to_thread` 卸载渲染与求解 |
| 客户端传入 `base_url` 引发 SSRF 风险 | 内网探测安全隐患 | 默认 `VLM_ALLOW_CLIENT_BASE_URL=0` 仅允许修改模型名/采样参数，禁止覆盖服务端 `VLM_BASE_URL` |
