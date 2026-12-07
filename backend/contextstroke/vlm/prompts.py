"""Compose a selection prompt from independently toggled context blocks."""

from __future__ import annotations

from .types import SelectConditions

# Verbatim spatial-intent rules from the candidate8 Chinese prompt.
# The living-room triplet block in that file is an example and is not copied.
INTENT_RULES = """【二维笔触空间意图软守则（辅助推断，非绝对硬规则）】
请先结合图 1 中完整红线的几何形态（直/弧走势、贴边急折返、倒 U 拱弧、S 拐点位置等）、上方场景物体遮挡三元组与所经物体的三维结构，推断该笔触最可能符合以下哪类（或组合）空间意图，再挑选遮挡规律最匹配的候选。以下为常见概率倾向，若画面视觉证据明确指向特殊情况，以视觉物理合理性为准：

1. 表面贴附 / 平面涂鸦
   - 含义：直接画在物体表面上，或贴在最前排镜头前。
   - 几何与物体特征：笔触落在宽大平整的物体内部，没有去卡物体外边缘来回折返；或经过贴墙挂画这类背面无空间的扁平物体。
   - 候选遮挡规律：全程同层不变。
2. 单物体缠绕
   - 含义：像弹簧一样一圈圈绕在细长物体上。
   - 几何与物体特征：物体为悬空细线、杆子、桌腿等；笔触来回呈 S 形或之字形，每次急转弯折返处刚好卡在物体两侧边缘。
   - 候选遮挡规律：围绕同一物体规律交替。
3. 搭挂 / 垂落
   - 含义：把柔性物体搭在横杆或边缘上自然垂落。
   - 几何与物体特征：物体具有顶部横杆、椅背或桌沿；笔触呈倒 U 形拱弧或跨顶下垂线，最高点跨过支撑边缘后向下垂落。
   - 候选遮挡规律：在跨过顶缘处切换一次或对称进出。
4. 穿孔 / 穿框
   - 含义：从带孔洞物体的镂空处穿过去。
   - 几何与物体特征：物体内部有封闭镂空洞；笔触从一侧边框外进入、穿过中间孔洞、再从另一侧边框穿出。
   - 候选遮挡规律：两端边框一前一后。
5. 后方绕过 / 探出
   - 含义：从前方大物体背后路过，或从其后方探出。
   - 几何与物体特征：笔触平滑穿过前景大物体（不在其边缘来回急折返），一端或两端露在物体外侧。
   - 候选遮挡规律：在该前景遮挡物处稳定居后。
6. 多物体穿插穿梭
   - 含义：在多个错落摆放的物体之间“穿针引线”
   - 几何与物体特征：大尺度波浪线，弧肚分别架在不同物体上，弯曲变向处（S 形拐点）刚好落在两物体的交界或空隙处。
   - 候选遮挡规律：卡在不同物体的夹层深度带之间切换。
7. 两端桥接悬挂
   - 含义：把两个分离的物体连接起来。
   - 几何与物体特征：起点与终点分别落在两个不同物体上，中间为微下垂弧线或直线，横跨空白区域或更深处背景物。
   - 候选遮挡规律：首尾锚定在两端物体的深度附近，中间自然跨层过渡。
8. 纵深远近延伸
   - 含义：从近处向房间深处延伸的路径或轨迹。
   - 几何与物体特征：顺着地面或房间透视方向延伸，或波浪幅度呈“近大远小”透视收窄，依次经过近景、中景、远景。
   - 候选遮挡规律：深度沿笔触方向单调变深或变浅。"""


PRESETS: dict[str, dict] = {
    "baseline": {
        "name": "基线",
        "description": "只发送无遮挡参考图和全部深度候选拼图。",
        "flags": {},
    },
    "s_c": {
        "name": "S-c 遮挡序列",
        "description": "在基线上增加每条候选的精确前后序列。",
        "flags": {"occlusion_text": True},
    },
    "candidate8": {
        "name": "candidate8 守则 + 三元组",
        "description": "打开 8 类空间意图守则，以及全场景、带深度编号的直接遮挡三元组。",
        "flags": {
            "intent_rules": True,
            "scene_triplets": True,
            "triplet_depth": True,
            "scene_scope": "global",
        },
    },
}

CONDITION_FIELDS = (
    {
        "id": "stroke_order",
        "name": "笔触顺序图",
        "description": "一张无遮挡图，按落笔到抬笔从蓝到红。不画在某一条候选上。",
    },
    {
        "id": "occlusion_text",
        "name": "候选遮挡序列",
        "description": "每条候选沿规范方向的前后交互文字。调试信息会标明方向。",
    },
    {
        "id": "scene_triplets",
        "name": "场景三元组",
        "description": "只保留直接遮挡和共面重叠。",
    },
    {
        "id": "triplet_depth",
        "name": "三元组带深度编号",
        "description": "在三元组里附上 d=。需要同时打开场景三元组。叠图也会带上深度。",
    },
    {
        "id": "scene_overlay",
        "name": "场景叠图",
        "description": "一张关系叠图。范围跟场景范围开关走。",
    },
    {
        "id": "solid_mask",
        "name": "纯色 Mask 候选",
        "description": "候选拼图改为纯色底，并附打乱色卡。参考图仍是原图。",
    },
    {
        "id": "intent_rules",
        "name": "空间意图守则",
        "description": "candidate8 的 8 类软守则。",
    },
    {
        "id": "segment_annotation",
        "name": "分段标注",
        "description": "当前选中候选的绿红分段图，以及与圆点对应的前后文字。",
    },
)


def compose_prompt(
    conditions: SelectConditions,
    *,
    image_labels: list[str],
    options: list[str],
    occlusion_by_option: dict[str, str],
    occlusion_direction: str | None,
    triplet_text: str,
    legend_text: str,
    segment_text: str = "",
) -> tuple[str, list[dict]]:
    """Return the full prompt and the condition each section belongs to."""
    count = len(options)
    option_range = f"{options[0]} 至 {options[-1]}" if count else ""
    blocks: list[dict] = []

    def add(condition: str, title: str, text: str) -> None:
        body = text.strip("\n")
        if body:
            blocks.append({"condition": condition, "title": title, "text": body})

    image_lines = [f"- {label}" for label in image_labels]
    add(
        "base",
        "任务说明",
        "\n".join(
            [
                "你是一名严谨的三维空间理解与视觉设计评审专家。",
                f"同一条二维笔触有 {count} 个离散深度候选，编号 {option_range}。编号是随机打乱的，不代表几何代价排序。",
                "请选出最合理的一条，给出前 3 名（不足 3 个则全排），并最多指出 5 个明显不合理的候选。只输出一个 JSON 对象。",
                "",
                "【输入图像】",
                f"共 {len(image_labels)} 张图，顺序与下面的列表一致：",
                *image_lines,
                "候选拼图里，红线覆盖物体表面表示笔触在该物体前方；红线在物体边缘中断消失表示被该物体遮挡、位于后方。",
            ]
        ),
    )
    if conditions.stroke_order:
        add(
            "stroke_order",
            "笔触顺序",
            "笔触顺序图用蓝色表示落笔起点、红色表示抬笔终点，画在无遮挡参考上，不对应某一条深度候选。",
        )
    if conditions.user_intent.strip():
        add(
            "user_intent",
            "绘画意图",
            "\n".join(
                [
                    "【绘画意图】",
                    f"用户指定的意图是：{conditions.user_intent.strip()}",
                    "请优先满足这句意图，同时保持三维遮挡在物理上说得通。",
                ]
            ),
        )
    else:
        add(
            "base",
            "绘画意图",
            "【绘画意图】\n未指定具体绘制物体。请按室内场景的三维物理常识，选出最自然的深度候选。",
        )
    if conditions.intent_rules:
        add("intent_rules", "空间意图守则", INTENT_RULES)
    if conditions.scene_triplets and triplet_text.strip():
        title = "场景三元组" + (" · 含深度编号" if conditions.triplet_depth else "")
        add("scene_triplets", title, "【场景中的直接遮挡三元组】\n" + triplet_text.strip())
    if conditions.solid_mask:
        mask_lines = ["候选拼图使用纯色 Mask 底图。参考图仍是原始场景，请用色卡把色块对应回物体。"]
        if legend_text.strip():
            mask_lines.extend(["", legend_text.strip()])
        add("solid_mask", "纯色 Mask", "\n".join(mask_lines))
    if conditions.segment_annotation and segment_text.strip():
        add(
            "segment_annotation",
            "分段标注",
            "\n".join(
                [
                    "【当前选中读法的分段标注】",
                    "分段图用绿色实线表示笔触在该主体前方，红色虚线表示在该主体后方。",
                    "这只说明当前选中的一条读法，不是哪条候选才正确。请仍比较全部候选拼图。圆点序号与下列分段一致。",
                    segment_text.strip(),
                ]
            ),
        )
    if conditions.occlusion_text:
        sequence = [
            "【各候选前后交互序列】",
            "以下由求解器按图层掩膜逐像素计算。“前”表示笔触在物体前方可见，“后”表示笔触在物体后方被遮挡。",
            f"序列遍历方向：{occlusion_direction or 'left_to_right'}。这是规范方向，不一定等于落笔方向。",
        ]
        sequence.extend(f"- {option}：{occlusion_by_option.get(option, '')}" for option in options)
        add("occlusion_text", "遮挡序列", "\n".join(sequence))

    example_top = options[: min(3, count)]
    example_last = options[-1] if options else "#1"
    first = options[0] if options else "#1"
    add(
        "base",
        "输出要求",
        "\n".join(
            [
                "【输出要求】",
                f"编号必须写成 {first} 这种格式，且只能使用本次候选：{', '.join(options)}。",
                "eliminated_implausible 最多 5 条，只写明显违背物理或意图的候选。",
                "不要输出 JSON 以外的文字。",
                "",
                "{",
                f'  "best_choice": "{first}",',
                f'  "top3_ranking": {example_top},'.replace("'", '"'),
                '  "inferred_intent": "一句话推断空间意图",',
                '  "selection_rationale": "用 1 到 2 句话说明首选为什么更好",',
                '  "top3_eval": [',
                "    {",
                f'      "option": "{first}",',
                '      "plausibility_score": 5,',
                '      "is_physically_plausible": true,',
                '      "perceived_behavior": "一句话描述这条候选的前后关系",',
                '      "reason": "推荐理由"',
                "    }",
                "  ],",
                '  "eliminated_implausible": [',
                "    {",
                f'      "option": "{example_last}",',
                '      "reason": "淘汰理由"',
                "    }",
                "  ]",
                "}",
            ]
        ),
    )
    return "\n\n".join(block["text"] for block in blocks), blocks
