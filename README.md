# ContextStroke

把二维笔触映射到预分割图层组成的 2.5D 场景里：判断笔触相对各主体的前后关系，并给出多种深度带候选。

灵感来自 Skippy 的 on/off / 深度候选思路，以及 AniGraphic 一类分层平面展示。当前阶段做**离散深度位置判断**，不重建三维曲线。深度候选可以交给本机 Qwen3-VL 选优；模型加载在后端进程里，没有单独的推理服务。

## 功能概览

- **2.5D 视口**：透明 PNG 按整数深度叠放（1 为最前），绘制 / 调整 / 观察三种模式
- **图层管理**：添加、删除、合并本地 PNG；拖拽或「更近 / 更远」调整深度；同深度可共面
- **位置与缩放**：在「调整」模式拖动图层、滚轮缩放，或用左侧 X / Y / 缩放% 精确摆放，便于用分割图还原原场景
- **背景图层**：可把某一层设为背景（始终最远）。背景只负责画面底层显示；**只碰到背景的笔触算 off**，碰到主体才算 on
- **深度带候选**：每一段连续的 on 选择一条深度带（如 `0-1`、`1-2`、`4-5`），枚举前后与交替组合；相邻段深度差超过 1 则断开
- **边界贴合**：加密采样，并在掩膜轮廓上切换 on/off 颜色
- **导入 / 导出**：把当前场景打成 zip 分享；可 **导出 PNG**（正视角）：真遮挡、遮挡可辨、无笔触纯场景、仅笔触（场景底图 + 连续几何线，不分 on/off）；带笔触项需先选深度候选
- **3D 场景图可视化**：自动按前景图层掩膜拆分实例，构建无向反对称空间关系图（方位、距离、深度差、遮挡/共面重叠、度量尺寸估算）；支持 3D 视口叠加、独立 2D 拓扑图（空间坐标 / 深度分层、导出 SVG / PNG / JSON）与右侧检视标注面板三视图联动（概念见 **[docs/scene-graph.md](docs/scene-graph.md)**）

## 目录结构

```
ContextStroke/
├── backend/                 # FastAPI + 求解算法
│   ├── contextstroke/
│   │   ├── algorithm/       # scene/（场景/图层）· graph/（3D 场景图）· solve.py（笔触求解）
│   │   └── server/          # api.py
│   ├── scenes/              # 场景清单与 PNG（如 blocks）
│   ├── tests/
│   └── requirements.txt
└── frontend/                # Vue 3 + Vite + three.js
    └── src/
        ├── components/      # Viewport · LayerPanel · CandidatePanel · SceneGraphCanvas · GraphPanel
        ├── api.ts
        └── ...
```

## 环境要求

- Python 3.11+（开发时用过 3.14）
- Node.js `^22.18.0` 或 `>=24.12.0`
- 推荐端口：后端 `8001`，前端 `5174`（避免与本机其他实验项目冲突）

## 启动

日常只开两个进程。深度候选求解和 Qwen3-VL 都在后端这一个进程里：松笔走 `POST /api/solve`，点「Qwen-VL 选优」走同一个进程里的模型。不要再另起模型服务，也不要激活仓库上一级的 `.venv-vllm`。`backend/.venv` 在这台机器上不存在。

### 1. 后端（求解 + 模型）

在 `backend` 目录执行。`sv` 是已经跑通过 Qwen3-VL-8B 的环境。`CUDA_VISIBLE_DEVICES=1` 只占用空闲的那张 4090，编号以 `nvidia-smi` 为准。

```bash
cd /home/ubuntu/workspace/HXY/ContextStroke/backend
CUDA_VISIBLE_DEVICES=1 /home/ubuntu/miniconda3/envs/sv/bin/python -m uvicorn contextstroke.server.api:app --host 127.0.0.1 --port 8001
```

权重默认是 `/home/ubuntu/workspace/HXY/modelscope/models/Qwen3-VL-8B`，可用 `VLM_MODEL_PATH` 修改，见 `backend/.env.example`。第一次选优才会把权重载入显存，之后留在这个进程里。

确认：

- 求解接口：`http://127.0.0.1:8001/api/health`
- 模型：`http://127.0.0.1:8001/api/vlm/status`（`reachable` 表示权重在磁盘上；`loaded` 表示已经在显存里）

没有 GPU、只想看深度候选时，可以用另一台机器上自己建的虚拟环境跑同一个 uvicorn 命令。那个环境做不了选优。

### 2. 前端

另开一个终端：

```bash
cd /home/ubuntu/workspace/HXY/ContextStroke/frontend
npm install
npm run dev
```

浏览器打开：`http://127.0.0.1:5174/`。Vite 会把 `/api` 代理到 `8001`，求解和选优都走这里。

### 3. 测试（可选）

```powershell
cd backend
.\.venv\Scripts\python -m pytest -q
```

```powershell
cd frontend
npm run type-check
```

## 使用说明

| 模式 | 作用 |
|------|------|
| **绘制** | 在正视图拖动画笔。松笔后右侧给出深度带候选，默认选深度变化最小的一条 |
| **调整** | 拖动选中图层改位置，滚轮改缩放；左侧也可改数值。写回场景清单 |
| **观察** | 斜视查看遮挡；on 段落在对应深度带，更近平面可挡住笔触 |

**图层面板**

- 添加 / 删除 / 合并（勾选两个非背景图层）
- 「设为背景」：该层固定为最远，并参与画面显示，但不参与 on 判定
- 深度组之间拖拽：拖到一组上并入该深度，拖到间隙则单独成层

**候选含义**

- `0-1`：深度 1 之前（最前）
- `1-2`：深度 1 与 2 之间
- 最后一层为 `n` 时，其后为 `n-(n+1)`
- **空白（off）**：未碰到任何主体（可只碰到背景）；可跨层连接不同深度带的 on 段

## 求解规则（简要）

更完整、带例子的说明见 **[docs/algorithm.md](docs/algorithm.md)**。

1. 保留手绘拐点，并加密到相邻采样约 ≤ 2 像素
2. 采样点命中非背景图层的不透明像素 → on；否则 → off
3. 相邻 on/off 在掩膜边界上二分，使颜色贴住轮廓
4. on 区域内若命中的主体集合变化（如地毯 → 拖鞋+地毯），会切成新的原子段；Fine 按「参与者」选前/后带，Coarse 按最深命中另出一套
5. 候选是这些原子段的组合（Fine ∪ Coarse，上限约 32），按代价排序去重
6. 无 off 的相邻段深度带差 ≤ 1；真实 off 可跨任意深度，只计入代价
7. 绘制模式：整条笔触画在所有平面之前，颜色表示深度带；观察模式：按槽位 z 放置

## 主要 API

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/api/health` | 健康检查 |
| `GET` | `/api/scenes` | 场景列表 |
| `GET` | `/api/scenes/{id}` | 场景清单（含图层） |
| `GET` | `/api/scenes/{id}/files/{file}` | 图层 PNG |
| `POST` | `/api/scenes/{id}/layers` | 添加图层（JSON：`name`、`image_base64`、可选 `depth`） |
| `PATCH` | `/api/scenes/{id}/layers/{layer_id}` | 更新 `x` / `y` / `scale` / `background` |
| `DELETE` | `/api/scenes/{id}/layers/{layer_id}` | 删除图层 |
| `POST` | `/api/scenes/{id}/layers/merge` | 合并两个图层（`ids`、可选 `depth`） |
| `PUT` | `/api/scenes/{id}/depths` | 把前端深度顺序写回清单 |
| `POST` | `/api/scenes/{id}/export` | 导出 zip（可带当前 `depths`） |
| `POST` | `/api/scenes/import` | 导入 zip，创建新场景 |
| `POST` | `/api/solve` | 求解笔触（`scene`、`depths`、`stroke`） |
| `POST` | `/api/scenes/{id}/graph` | 构建当前场景的 3D 场景图（可传 `depths`） |
| `PATCH` | `/api/scenes/{id}/instances/{instance_id}` | 标注实例 `category` / `metric_width` / `metric_height` 并返回最新场景图 |
| `PATCH` | `/api/scenes/{id}` | 更新场景级元数据（如 `meters_per_pixel`） |

场景数据在 `backend/scenes/<scene_id>/`：`manifest.json` + PNG。清单一旦存在，启动时不会用内置色块场景覆盖你的编辑。

## 技术栈

- **前端**：Vue 3、TypeScript、Vite 8、three.js（`Line2` 画笔触）
- **后端**：FastAPI、NumPy、Pillow、Pydantic、pytest

## 现状与后续

已完成：分层展示、深度编辑、图层增删合并与变换、背景层、按 on 段的深度带候选、on/off 边界贴合，以及在后端进程内用 Qwen3-VL 对深度候选选优。

计划中：更完整的笔触三维形态（而不只是前后槽位）。
