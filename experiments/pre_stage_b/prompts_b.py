"""Prompt templates for Pre-Stage B (Full-Candidate Depth Selection)."""

from __future__ import annotations

INTENT_FREE_BLOCK = (
    "当前未限定具体生成物体，请纯从三维室内空间结构与日常物理合理性出发，"
    "选出最自然、最符合真实场景纵深层次的深度候选（优先淘汰存在违背物理常识的穿帮遮挡，"
    "例如贴墙挂画后方穿过、或无合理依据的突兀前后跳变）。"
)

PROMPT_FULL_TEMPLATE = """你是一名严谨的三维空间理解与视觉设计评审专家。
我将向你展示同一条二维引导笔触（Stroke）在室内场景中的全部 {n} 种不同三维深度遮挡候选方案（随机编号 {option_range}）。
你的任务是仔细对比这 {n} 个候选方案与场景物体的前后遮挡关系，选出最合理的一条，给出前 3 名排序（若总数不足 3 个则全排），并指出明显违背三维物理常识的候选编号，严格以 JSON 格式输出。

【输入图像说明】
{input_layout_legend}

【任务目标与评选标准】
{intent_block}

【候选方案附加结构化遮挡说明】
{candidate_text_block}

【评审要求】
1. 必须先对照「无遮挡完整笔触参考图」，观察各候选在哪些物体表面可见（位于前方）、在哪些物体边缘中断消失（被该物体遮挡、位于后方）。
2. 不要受候选编号顺序影响，务必基于每个候选实际呈现的空间遮挡合理性独立判断。
3. 编号必须严格写作 "#1"、"#2" 等格式，且不得超出本次候选范围（合法编号：{valid_options}）。
4. **仅输出一个合法的 JSON 对象**，不要输出任何额外说明文字。

【输出 JSON Schema】
{{
  "best_choice": "{example_opt}",
  "top3_ranking": {example_top3},
  "selection_rationale": "用 1~2 句话总结为什么首选该方案以及它相比其他候选的优势",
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
      "reason": "简述其明显违背物理常识或意图的原因"
    }}
  ]
}}"""

PROMPT_TOURNAMENT_PRELIM_TEMPLATE = """你是一名严谨的三维空间理解与视觉设计评审专家。
当前正在进行多候选淘汰赛的【初赛分组】，我将向你展示同一条二维引导笔触的 {n} 个候选方案（编号 {valid_options}）。
请从本组 {n} 个候选中选出最合理的 **前 {advance_k} 名** 晋级决赛，并指出明显物理不合理的编号，严格以 JSON 格式输出。

【输入图像说明】
共提供 {img_count} 张图像：图 1 为未做遮挡裁切的完整二维红线笔触参考图（展示笔触完整形状）；图 2 至图 {img_count} 依次对应本组候选方案 {valid_options} 的真实遮挡渲染图（红线覆盖物体表面表示位于前方，红线在物体边缘中断消失表示被该物体前景遮挡、位于后方）。

【任务目标与评选标准】
{intent_block}

【评审要求】
1. 先对照图 1 的完整笔触轨迹，逐一比对图 2 至图 {img_count} 的遮挡差异。
2. 选出最合理的 {advance_k} 个晋级编号，按合理程度从高到低填入 advancing（编号必须严格选自 {valid_options}）。
3. **仅输出一个合法的 JSON 对象**，不要输出任何额外说明文字。

【输出 JSON Schema】
{{
  "advancing": {example_advancing},
  "eliminated_implausible": ["{example_last}"],
  "group_rationale": "一句话说明为什么选出这 {advance_k} 个候选晋级"
}}"""


def _intent_block(intent_mode: str, user_intent: str = "") -> str:
    if intent_mode == "intent_guided":
        return (
            f"用户的明确绘画意图为：「{user_intent}」。"
            "请严格依据该绘画意图，选出在三维前后遮挡关系上与该意图最精确匹配的最佳候选方案。"
        )
    return INTENT_FREE_BLOCK


def format_color_legend(color_legend: list[dict] | None) -> str:
    if not color_legend:
        return ""
    lines = [
        f"- {item['color_name']} ({item['hex']})：{item['object_name']}"
        for item in color_legend
    ]
    lines.append(
        "（注：深灰暗底 #1c2029 为场景背景墙与地板，不计前景物体；亮红色 6px 线条为引导笔触。"
        "红线覆盖某色块表面=位于该物体前方；红线在色块边缘中断消失=被该物体遮挡、位于后方。）"
    )
    return "【前景物体纯色 Mask 色卡（随机顺序，不代表前后深度）】\n" + "\n".join(lines)


def build_selection_prompt(
    condition: str,
    intent_mode: str,
    options: list[str],
    img_count: int,
    *,
    user_intent: str = "",
    option_descriptions: dict[str, str] | None = None,
    color_legend: list[dict] | None = None,
) -> str:
    n = len(options)
    valid_str = ", ".join(options)
    opt_range = f"{options[0]} 至 {options[-1]}" if n > 1 else options[0]

    if condition == "S-a":
        layout = (
            f"共提供 {img_count} 张图像：图 1 为未做遮挡裁切的完整二维红线笔触参考图（展示笔触完整形状）；"
            f"图 2 至图 {img_count} 依次对应候选方案 {valid_str} 的真实遮挡渲染图"
            "（红线覆盖物体表面表示位于前方，红线在物体边缘中断消失表示被该物体前景遮挡、位于后方）。"
        )
        cand_text = "无附加文字描述，请完全依据图像视觉证据判断。"
    elif condition == "S-b":
        layout = (
            f"共提供 {img_count} 张图像：图 1 为未做遮挡裁切的完整二维红线笔触参考图；"
            f"图 2 至图 {img_count} 为 2×3 对比网格拼图，每格左上角印有大号编号（{opt_range}），"
            f"展示全部 {n} 个候选方案的真实遮挡渲染效果（红线覆盖物体表面表示位于前方，红线在物体边缘中断消失表示位于后方）。"
        )
        cand_text = "无附加文字描述，请完全依据图像视觉证据判断。"
    elif condition == "S-c":
        layout = (
            f"共提供 {img_count} 张图像：图 1 为未做遮挡裁切的完整二维红线笔触参考图；"
            f"图 2 至图 {img_count} 为 2×3 对比网格拼图，每格左上角印有大号编号（{opt_range}），"
            f"展示全部 {n} 个候选方案的真实遮挡渲染效果。"
        )
        lines = [
            f"- {opt}：{(option_descriptions or {}).get(opt, '')}"
            for opt in options
        ]
        cand_text = "以下为程序根据场景图层掩膜精确计算的各候选沿笔触方向前后交互序列（“前”=笔触在物体前方可见，“后”=笔触在物体后方被遮挡）：\n" + "\n".join(lines)
    elif condition == "S-d":
        layout = (
            f"共提供 {img_count} 张图像：图 1 为原始真实场景 + 未做遮挡裁切的完整二维 6px 红线笔触参考图（用于理解各物体真实语义与三维结构）；"
            f"图 2 为前景纯色 Mask 场景 + 完整 6px 红线笔触参考图（用于建立原图物体与纯色色块的一一对应）；"
            f"图 3 至图 {img_count} 为 2×3 对比网格拼图，每格左上角印有大号编号（{opt_range}），"
            f"展示全部 {n} 个候选方案在纯色 Mask 场景中的真实遮挡渲染效果（红线覆盖色块表面表示位于前方，在色块边缘中断消失表示被该物体遮挡、位于后方）。"
        )
        legend_text = format_color_legend(color_legend)
        cand_text = (
            (legend_text + "\n\n") if legend_text else ""
        ) + "无附加候选文字遮挡序列，请结合图 1 原图语义、图 2 与色卡对应关系及各候选纯色 Mask 视觉证据独立判断。"
    elif condition == "S-e":
        layout = (
            f"共提供 {img_count} 张图像：图 1 为原始真实场景 + 未做遮挡裁切的完整二维 6px 红线笔触参考图（用于理解各物体真实语义与三维结构）；"
            f"图 2 为前景纯色 Mask 场景 + 完整 6px 红线笔触参考图（用于建立原图物体与纯色色块的一一对应）；"
            f"图 3 至图 {img_count} 为 2×3 对比网格拼图，每格左上角印有大号编号（{opt_range}），"
            f"展示全部 {n} 个候选方案在纯色 Mask 场景中的真实遮挡渲染效果。"
        )
        legend_text = format_color_legend(color_legend)
        lines = [
            f"- {opt}：{(option_descriptions or {}).get(opt, '')}"
            for opt in options
        ]
        seq_text = (
            "以下为程序根据场景图层掩膜精确计算的各候选沿笔触方向前后交互序列"
            "（“前”=笔触在物体前方可见，“后”=笔触在物体后方被遮挡）：\n"
            + "\n".join(lines)
        )
        cand_text = f"{legend_text}\n\n{seq_text}" if legend_text else seq_text
    else:
        raise ValueError(f"Unknown condition: {condition}")

    top3 = options[: min(3, n)]
    return PROMPT_FULL_TEMPLATE.format(
        n=n,
        option_range=opt_range,
        input_layout_legend=layout,
        intent_block=_intent_block(intent_mode, user_intent),
        candidate_text_block=cand_text,
        valid_options=valid_str,
        example_opt=options[0],
        example_top3=str(top3).replace("'", '"'),
        example_last=options[-1],
    )


def build_tournament_prelim_prompt(
    intent_mode: str,
    options: list[str],
    advance_k: int,
    *,
    user_intent: str = "",
) -> str:
    n = len(options)
    valid_str = ", ".join(options)
    adv = options[: min(advance_k, n)]
    return PROMPT_TOURNAMENT_PRELIM_TEMPLATE.format(
        n=n,
        valid_options=valid_str,
        advance_k=advance_k,
        img_count=n + 1,
        intent_block=_intent_block(intent_mode, user_intent),
        example_advancing=str(adv).replace("'", '"'),
        example_last=options[-1],
    )
