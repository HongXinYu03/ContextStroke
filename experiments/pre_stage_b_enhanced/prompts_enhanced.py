"""Prompt templates for Pre-Stage B Enhanced (Solid-Color Mask Semantic Stroke Selection)."""

from __future__ import annotations

INTENT_FREE_BLOCK = (
    "当前未限定具体生成物体，请纯从三维室内空间结构与日常物理合理性出发，"
    "选出最自然、最符合真实场景纵深层次的深度候选（优先淘汰存在违背物理常识的穿帮遮挡，"
    "例如贴墙挂画后方穿过、或无合理依据的突兀前后跳变）。"
)

PROMPT_ENHANCED_TEMPLATE = """你是一名严谨的三维空间理解与视觉设计评审专家。
我将向你展示同一条二维语义引导笔触（Stroke）在室内场景中的全部 {n} 种不同三维深度遮挡候选方案（随机编号 {option_range}）。
为了消除复杂表面纹理对遮挡判断的干扰，我们将每个前景物体分割图层转换为**保持精确原始轮廓掩膜的纯色色块图**，便于你清楚观察亮红色笔触在每个物体表面覆盖（前方）还是被物体色块截断（后方）。
请你结合「原始场景语义」与「纯色 Mask 精确遮挡线索」，选出最符合要求的一条候选，给出前 3 名排序（若总数不足 3 个则全排），并指出明显违背语义意图或三维物理常识的候选编号，严格以 JSON 格式输出。

【输入图像说明】
{input_layout_legend}

【前景物体纯色 Mask 色卡（随机顺序，不代表前后深度）】
{color_legend_block}

【任务目标与语义笔触意图】
{intent_block}

【候选方案附加结构化遮挡说明】
{candidate_text_block}

【评审要求】
1. 先看原始场景参考图理解每个物体的真实三维结构与用户笔触语义，再对照纯色 Mask 参考图与各候选中的红色线条：红线覆盖在某色块上方 = 笔触位于该物体**前方**；红线进入某色块轮廓边缘后中断消失 = 笔触被该物体遮挡、位于该物体**后方**。
2. 不要受候选编号顺序影响，务必基于每个候选实际呈现的空间遮挡与语义匹配度独立判断。
3. 编号必须严格写作 "#1"、"#2" 等格式，且不得超出本次候选范围（合法编号：{valid_options}）。
4. **仅输出一个合法的 JSON 对象**，不要输出任何额外说明文字。

【输出 JSON Schema】
{{
  "best_choice": "{example_opt}",
  "top3_ranking": {example_top3},
  "selection_rationale": "用 1~2 句话总结为什么首选该方案以及它如何准确匹配语义笔触意图",
  "top3_eval": [
    {{
      "option": "{example_opt}",
      "plausibility_score": 5,
      "is_physically_plausible": true,
      "perceived_behavior": "一句话概括你观察到的该候选与主要物体的前后遮挡关系",
      "reason": "简述推荐该候选的理由"
    }}
  ],
  "eliminated_implausible": [
    {{
      "option": "{example_last}",
      "reason": "简述其明显违背物理常识或语义意图的原因"
    }}
  ]
}}"""

PROMPT_TOURNAMENT_PRELIM_ENHANCED_TEMPLATE = """你是一名严谨的三维空间理解与视觉设计评审专家。
当前正在进行多候选淘汰赛的【初赛分组】，我将向你展示同一条二维语义引导笔触的 {n} 个纯色 Mask 候选方案（编号 {valid_options}）。
请从本组 {n} 个候选中选出最合理的 **前 {advance_k} 名** 晋级决赛，并指出明显物理不合理或不符合语义意图的编号，严格以 JSON 格式输出。

【输入图像说明】
共提供 {img_count} 张图像：图 1 为原始真实场景 + 完整无遮挡红线笔触参考图（用于理解物体三维语义）；图 2 为纯色 Mask 场景 + 完整无遮挡红线笔触参考图（用于建立物体与色块的一一对应）；图 3 至图 {img_count} 依次对应本组候选方案 {valid_options} 的纯色 Mask 真遮挡渲染图（红线覆盖色块表示位于该物体前方，红线在色块边缘中断消失表示被该物体遮挡、位于后方）。

【前景物体纯色 Mask 色卡（随机顺序，不代表前后深度）】
{color_legend_block}

【任务目标与语义笔触意图】
{intent_block}

【评审要求】
1. 结合图 1 的真实物体语义与图 2 的色块对应关系，逐一比对图 3 至图 {img_count} 中红线的遮挡差异。
2. 选出最合理的 {advance_k} 个晋级编号，按合理程度从高到低填入 advancing（编号必须严格选自 {valid_options}）。
3. **仅输出一个合法的 JSON 对象**，不要输出任何额外说明文字。

【输出 JSON Schema】
{{
  "advancing": {example_advancing},
  "eliminated_implausible": ["{example_last}"],
  "group_rationale": "一句话说明为什么选出这 {advance_k} 个候选晋级"
}}"""

MASK_CONDITIONS = {"M-a", "M-b", "M-c"}
ORIG_CONDITIONS = {"S-b-orig", "S-c-orig"}
ALL_CONDITIONS = MASK_CONDITIONS | ORIG_CONDITIONS


def _intent_block(intent_mode: str, user_intent: str = "") -> str:
    if intent_mode == "intent_guided":
        return (
            f"用户的明确绘画意图为：「{user_intent}」。"
            "请严格依据该语义绘画意图与三维物理常识，选出在空间前后遮挡关系上与该意图最精确匹配的最佳候选方案。"
        )
    return INTENT_FREE_BLOCK


def format_color_legend(color_legend: list[dict] | None) -> str:
    if not color_legend:
        return "（本对照组使用原始场景图像，无纯色 Mask 色卡。）"
    lines = [
        f"- {item['color_name']} ({item['hex']})：{item['object_name']}"
        for item in color_legend
    ]
    lines.append("（注：深灰暗底 #1c2029 为场景背景墙与地板，不计前景物体；亮红色 6px 线条为引导笔触。）")
    return "\n".join(lines)


def build_enhanced_selection_prompt(
    condition: str,
    intent_mode: str,
    options: list[str],
    img_count: int,
    *,
    user_intent: str = "",
    color_legend: list[dict] | None = None,
    option_descriptions: dict[str, str] | None = None,
) -> str:
    n = len(options)
    valid_str = ", ".join(options)
    opt_range = f"{options[0]} 至 {options[-1]}" if n > 1 else options[0]

    if condition == "M-a":
        layout = (
            f"共提供 {img_count} 张图像：图 1 为原始真实场景 + 完整无遮挡 6px 红线笔触参考图（理解真实物体语义）；"
            f"图 2 为纯色 Mask 场景 + 完整无遮挡 6px 红线笔触参考图（建立真实物体与纯色色块的一一对应）；"
            f"图 3 至图 {img_count} 依次对应候选方案 {valid_str} 的独立高清纯色 Mask 真遮挡渲染图"
            "（红线覆盖色块表面表示位于前方，红线在色块边缘中断消失表示被该物体遮挡、位于后方）。"
        )
        legend_block = format_color_legend(color_legend)
        cand_text = "无附加候选文字序列，请结合原图语义、纯色色卡与各候选纯色 Mask 图像视觉证据判断。"
    elif condition == "M-b":
        layout = (
            f"共提供 {img_count} 张图像：图 1 为原始真实场景 + 完整无遮挡 6px 红线笔触参考图（理解真实物体语义）；"
            f"图 2 为纯色 Mask 场景 + 完整无遮挡 6px 红线笔触参考图（建立真实物体与纯色色块的一一对应）；"
            f"图 3 至图 {img_count} 为 2×3 对比网格拼图，每格左上角印有大号编号（{opt_range}），"
            f"展示全部 {n} 个候选方案的纯色 Mask 真遮挡渲染效果（红线覆盖色块表面表示位于前方，在色块边缘中断消失表示位于后方）。"
        )
        legend_block = format_color_legend(color_legend)
        cand_text = "无附加候选文字序列，请结合原图语义、纯色色卡与各候选纯色 Mask 图像视觉证据判断。"
    elif condition == "M-c":
        layout = (
            f"共提供 {img_count} 张图像：图 1 为原始真实场景 + 完整无遮挡 6px 红线笔触参考图；"
            f"图 2 为纯色 Mask 场景 + 完整无遮挡 6px 红线笔触参考图；"
            f"图 3 至图 {img_count} 为 2×3 对比网格拼图，每格左上角印有大号编号（{opt_range}），"
            f"展示全部 {n} 个候选方案的纯色 Mask 真遮挡渲染效果。"
        )
        legend_block = format_color_legend(color_legend)
        lines = [f"- {opt}：{(option_descriptions or {}).get(opt, '')}" for opt in options]
        cand_text = (
            "以下为程序根据场景图层掩膜精确计算的各候选沿笔触方向前后交互序列"
            "（“前”=笔触在物体前方可见，“后”=笔触在物体后方被遮挡）：\n"
            + "\n".join(lines)
        )
    elif condition == "S-b-orig":
        layout = (
            f"共提供 {img_count} 张图像：图 1 为原始场景未做遮挡裁切的完整二维红线笔触参考图；"
            f"图 2 至图 {img_count} 为 2×3 对比网格拼图，每格左上角印有大号编号（{opt_range}），"
            f"展示全部 {n} 个候选方案在原始场景中的真实遮挡渲染效果。"
        )
        legend_block = format_color_legend(None)
        cand_text = "无附加文字描述，请完全依据图像视觉证据判断。"
    elif condition == "S-c-orig":
        layout = (
            f"共提供 {img_count} 张图像：图 1 为原始场景未做遮挡裁切的完整二维红线笔触参考图；"
            f"图 2 至图 {img_count} 为 2×3 对比网格拼图，每格左上角印有大号编号（{opt_range}），"
            f"展示全部 {n} 个候选方案在原始场景中的真实遮挡渲染效果。"
        )
        legend_block = format_color_legend(None)
        lines = [f"- {opt}：{(option_descriptions or {}).get(opt, '')}" for opt in options]
        cand_text = (
            "以下为程序根据场景图层掩膜精确计算的各候选沿笔触方向前后交互序列"
            "（“前”=笔触在物体前方可见，“后”=笔触在物体后方被遮挡）：\n"
            + "\n".join(lines)
        )
    else:
        raise ValueError(f"Unknown condition: {condition}")

    top3 = options[: min(3, n)]
    return PROMPT_ENHANCED_TEMPLATE.format(
        n=n,
        option_range=opt_range,
        input_layout_legend=layout,
        color_legend_block=legend_block,
        intent_block=_intent_block(intent_mode, user_intent),
        candidate_text_block=cand_text,
        valid_options=valid_str,
        example_opt=options[0],
        example_top3=str(top3).replace("'", '"'),
        example_last=options[-1],
    )


def build_tournament_prelim_prompt_enhanced(
    intent_mode: str,
    options: list[str],
    advance_k: int,
    *,
    user_intent: str = "",
    color_legend: list[dict] | None = None,
) -> str:
    n = len(options)
    valid_str = ", ".join(options)
    adv = options[: min(advance_k, n)]
    return PROMPT_TOURNAMENT_PRELIM_ENHANCED_TEMPLATE.format(
        n=n,
        valid_options=valid_str,
        advance_k=advance_k,
        img_count=n + 2,  # 2 reference images (orig + solid mask) + n candidates
        color_legend_block=format_color_legend(color_legend),
        intent_block=_intent_block(intent_mode, user_intent),
        example_advancing=str(adv).replace("'", '"'),
        example_last=options[-1],
    )
