"""Standardized Pre-Stage VLM occlusion perception prompts (closed-set living_room)."""

from __future__ import annotations

OBJECT_LIST_TEXT = """- 黑色置物架
- 拖鞋
- 挂画
- 白色矮桌
- 棕色茶几
- 前景植物
- 沙发
- 挂灯（含顶部吊灯线与灯罩；JSON 中 object_name 统一填 "挂灯"）
- 白色置物架
- 地毯
- 衣架（含悬挂衣物；JSON 中 object_name 统一填 "衣架"）
（注：背景墙、窗帘与木地板属于场景背景，不计入前景主体物体。）"""

VISUAL_LEGENDS: dict[str, str] = {
    "occlude": (
        "输入图像中包含一条叠加在室内场景上的单色红色引导笔触。"
        "当笔触位于某个物体前方时，红色笔触像素直接覆盖在该物体表面；"
        "当笔触位于某个物体后方时，被该物体遮挡的部分已被裁切隐藏，表现为红线在该物体边缘突然中断，并在物体另一侧边缘重新延续。"
    ),
    "ghost": (
        "输入图像中包含一条叠加在室内场景上的单色红色引导笔触。"
        "红色实线段表示笔触位于对应区域的前方且直接可见；"
        "半透明红色虚线段表示笔触正从对应前景物体的正后方穿过并被该物体遮挡。"
    ),
    "clean_occlude": (
        "图 1 为未叠加任何笔触的纯净原始场景，供你核对物体轮廓、细小结构（如吊灯线）与原始纹理；"
        "图 2 在图 1 基础上叠加了单色红色引导笔触（红线直接覆盖表面处表示笔触位于该物体前方，红线在物体边缘中断隐藏处表示笔触位于该物体后方并被其遮挡）。"
        "请对照两张图完成解析。"
    ),
    "stroke": (
        "输入图像中包含一条叠加在室内场景上的单色红色引导笔触。"
        "当笔触位于某个物体前方时，红色笔触像素直接覆盖在该物体表面；"
        "当笔触位于某个物体后方时，被该物体遮挡的部分会被裁切隐藏，表现为红线在该物体边缘中断。"
        "请严格依据画面中实际看到的像素覆盖或中断情况作出判断。"
    ),
}

PROMPT_TEMPLATE = """你是一名严谨的计算机视觉与三维空间关系分析专家。
我将向你提供一张室内场景图像（或在双图对照时提供两张图），图中人为叠加了一条单色红色引导笔触（Stroke）。你的任务是**仅依据图像中的视觉像素证据**，精确解析这条笔触与画面中各个主体物体之间的二维相交情况与三维前后遮挡关系，并严格以 JSON 格式输出。

【视觉标记说明】
{visual_legend}

【候选场景物体清单（随机顺序，不代表前后深度）】
{object_list}

【判读规则（必须严格遵守）】
1. **视觉证据绝对优先（禁止常识脑补）**：
   - 仅依据像素层面的覆盖或中断表现来判断前后关系，**绝对不要**根据日常物理常识进行修正或猜测。
   - 例如：即使某个物体是贴墙悬挂的（如挂画），只要红线在进入其轮廓时被中断/遮挡，也必须如实判定为 "behind"；反之，只要红线完整覆盖在该物体表面未中断，也必须如实判定为 "in_front_of"。
2. **统一遍历方向**：
   - 请沿着笔触的几何轨迹，从**最左侧端点（x 最小处）向最右侧端点（x 最大处）**依次追踪；若笔触整体近似垂直（高度远大于水平跨度），则从**最上端向最下端**追踪。
   - 若红线被遮挡物截断，请按几何延续方向把同属一条曲线的各段串联追踪。
3. **区分“穿过物体实体”与“穿过背景/镂空孔洞”**：
   - 只有当笔触路径与某个物体的**可见实体像素区域**重叠或在其轮廓边缘被遮挡中断时，才记为与该物体相交。
   - 若笔触先后多次穿过同一物体的不同实体部位（例如置物架的多根横梁/边框、棕色茶几的左腿与右腿、或多次绕过吊灯线），中间隔着背景/镂空孔洞或其他物体，请按经过顺序分别拆成独立步骤逐段记录，不要笼统合并成一段。
4. **严格使用以下关系枚举值**：
   - "in_front_of"：红线像素直接绘制在该物体可见表面之上，遮挡了该物体。
   - "behind"：红线在该物体轮廓边缘中断消失（或在虚实线图中转为半透明虚线），被该物体前景像素遮挡。
   - "uncertain"：图像分辨率或视觉线索确实无法明确分辨前后关系（不要强行猜测）。
   - object_summary 中的 overall_relation 额外允许 "weaving"（与同一物体同时存在 "in_front_of" 和 "behind" 的交替穿插）和 "no_intersection"（全程未与该物体相交）。
5. **名称与输出格式约束**：
   - object_name 必须严格使用以下 11 个标准名称之一：["黑色置物架", "拖鞋", "挂画", "白色矮桌", "棕色茶几", "前景植物", "沙发", "挂灯", "白色置物架", "地毯", "衣架"]。
   - **仅输出一个合法的 JSON 对象**，不要输出任何额外说明或注释。

【输出 JSON Schema】
{{
  "stroke_overview": {{
    "is_single_continuous_stroke": true,
    "stroke_color_or_style": "简述观察到的笔触颜色与形态（如单色实线/虚实线）",
    "traversal_direction": "left_to_right | right_to_left | top_to_bottom | bottom_to_top",
    "start_region": "笔触起点所在的画面区域或物体",
    "end_region": "笔触终点所在的画面区域或物体",
    "visible_breaks_count": 0
  }},
  "ordered_interactions": [
    {{
      "step": 1,
      "object_name": "严格选自上述 11 个标准名称之一",
      "relation": "in_front_of | behind | uncertain",
      "part_detail": "具体部位描述（如：桌面边缘 / 左侧桌腿 / 画框中部 / 吊灯电线）",
      "visual_evidence": "一句话说明像素依据",
      "confidence": "high | medium | low"
    }}
  ],
  "object_summary": [
    {{
      "object_name": "列出全部 11 个候选物体中的每一个",
      "intersected": true,
      "overall_relation": "in_front_of | behind | weaving | no_intersection | uncertain",
      "crossing_count": 1
    }}
  ],
  "spatial_depth_inference": {{
    "relative_depth_clues": [
      "仅基于笔触遮挡关系与画面线索总结出的局部前后结论"
    ],
    "counter_intuitive_occlusions": [
      "如观察到违背日常物理常识但视觉上确实存在的遮挡（例如笔触从挂画后方穿过），在此显式列出；若无则输出空数组 []"
    ]
  }}
}}"""


def build_prompt(mode: str) -> str:
    """Build evaluation prompt for mode in {'occlude', 'ghost', 'clean_occlude', 'stroke'}."""
    if mode not in VISUAL_LEGENDS:
        raise ValueError(f"Unknown prompt mode: {mode}")
    return PROMPT_TEMPLATE.format(
        visual_legend=VISUAL_LEGENDS[mode],
        object_list=OBJECT_LIST_TEXT,
    )
