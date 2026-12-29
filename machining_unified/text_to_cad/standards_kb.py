"""国标机械工程标准知识库与 build123d 0.15 验证代码片段库（Pillar 2）。

用于在 LLM 生成 CAD 代码前，按用户需求关键词自动注入：
1. 精确的国标机械尺寸表（M3~M20 螺栓过孔与沉头孔、GB/T 1095 平键槽、常用深沟球轴承尺寸等）；
2. 已验证可编译的 build123d 0.15 高级特征代码片段（加强筋、沉头孔、阶梯轴、散热片、抽壳、装配体等）。

无需升级大模型即可显著提升复杂零件和国标特征的一次成型率与尺寸准确性。
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class KnowledgeSnippet:
    id: str
    tag: str
    keywords: tuple[str, ...]
    regex: str | None
    content: str


_SNIPPETS: list[KnowledgeSnippet] = [
    KnowledgeSnippet(
        id="gb_metric_bolts",
        tag="GB/T 5277 螺栓过孔与沉头孔",
        keywords=("螺栓", "螺钉", "沉头", "沉孔", "过孔", "通孔", "螺纹孔", "m3", "m4", "m5", "m6", "m8", "m10", "m12", "m16"),
        regex=r"(?<![A-Za-z0-9])M(3|4|5|6|8|10|12|14|16|20)(?![A-Za-z0-9])",
        content=(
            "【国标公制内六角螺钉过孔与沉头孔标准（GB/T 5277 & GB/T 70.1，单位 mm）】\n"
            "- M3: 过孔 Ø3.4, 沉头直径 Ø6.0, 沉头深 3.5\n"
            "- M4: 过孔 Ø4.5, 沉头直径 Ø8.0, 沉头深 4.5\n"
            "- M5: 过孔 Ø5.5, 沉头直径 Ø9.5, 沉头深 5.5\n"
            "- M6: 过孔 Ø6.6, 沉头直径 Ø11.0, 沉头深 6.5\n"
            "- M8: 过孔 Ø9.0, 沉头直径 Ø14.5, 沉头深 8.5\n"
            "- M10: 过孔 Ø11.0, 沉头直径 Ø17.5, 沉头深 10.5\n"
            "- M12: 过孔 Ø13.5, 沉头直径 Ø20.0, 沉头深 12.5\n"
            "- M16: 过孔 Ø17.5, 沉头直径 Ø26.0, 沉头深 16.5\n"
            "build123d 沉头孔示例：\n"
            "```python\n"
            "with Locations(part.faces().sort_by(Axis.Z)[-1]):\n"
            "    with Locations((dx, dy), (-dx, dy)):\n"
            "        CounterBoreHole(radius=4.5, counter_bore_radius=7.25, counter_bore_depth=8.5)\n"
            "```"
        ),
    ),
    KnowledgeSnippet(
        id="gb_keyway",
        tag="GB/T 1095 平键槽",
        keywords=("键槽", "平键", "花键", "keyway"),
        regex=None,
        content=(
            "【国标普通平键槽尺寸（GB/T 1095，单位 mm）】\n"
            "- 轴径 12~17: 键宽 b=5, 轴槽深 t1=3.0\n"
            "- 轴径 17~22: 键宽 b=6, 轴槽深 t1=3.5\n"
            "- 轴径 22~30: 键宽 b=8, 轴槽深 t1=4.0\n"
            "- 轴径 30~38: 键宽 b=10, 轴槽深 t1=5.0\n"
            "- 轴径 38~44: 键宽 b=12, 轴槽深 t1=5.0\n"
            "- 轴径 44~50: 键宽 b=14, 轴槽深 t1=5.5\n"
            "- 轴径 50~58: 键宽 b=16, 轴槽深 t1=6.0\n"
            "build123d 轴上开键槽示例：\n"
            "```python\n"
            "with Locations((x_mid, 0, shaft_r - t1)):\n"
            "    Box(key_len, key_b, t1 + 4.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)\n"
            "```"
        ),
    ),
    KnowledgeSnippet(
        id="gb_bearings",
        tag="深沟球轴承常用尺寸",
        keywords=("轴承", "轴承座", "轴承孔", "bearing", "600", "620", "630"),
        regex=r"(?<![0-9])6[023]\d{2}(?![0-9])",
        content=(
            "【常用深沟球轴承尺寸（内径 d × 外径 D × 宽度 B，单位 mm）】\n"
            "- 6004: 20 × 42 × 12 | 6005: 25 × 47 × 12 | 6006: 30 × 55 × 13\n"
            "- 6201: 12 × 32 × 10 | 6202: 15 × 35 × 11 | 6203: 17 × 40 × 12\n"
            "- 6204: 20 × 47 × 14 | 6205: 25 × 52 × 15 | 6206: 30 × 62 × 16\n"
            "- 6207: 35 × 72 × 17 | 6208: 40 × 80 × 18 | 6305: 25 × 62 × 17\n"
            "提示：轴承座孔径应等于轴承外径 D，座体宽度 >= B + 8mm，轴承室壁厚 >= 10mm。"
        ),
    ),
    KnowledgeSnippet(
        id="snippet_rib",
        tag="加强筋建模规范",
        keywords=("加强筋", "筋板", "肋板", "支架", "rib", "bracket"),
        regex=None,
        content=(
            "【build123d 加强筋防悬空写法】\n"
            "确保加强筋草图略微嵌入相邻壁面 0.5mm，避免共面切线导致分离实体：\n"
            "```python\n"
            "with BuildSketch(Plane.XZ):\n"
            "    with BuildLine():\n"
            "        Polyline((T - 0.5, T - 0.5), (T + rib_l, T - 0.5), (T - 0.5, T + rib_h), close=True)\n"
            "    make_face()\n"
            "extrude(amount=rib_t / 2.0, both=True)\n"
            "```"
        ),
    ),
    KnowledgeSnippet(
        id="snippet_heatsink",
        tag="散热片阵列模板",
        keywords=("散热", "翅片", "散热器", "heatsink", "fin"),
        regex=None,
        content=(
            "【build123d 散热片阵列示例】\n"
            "```python\n"
            "Box(L, W, base_t, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
            "spacing = (L - fin_t) / max(1, fin_count - 1)\n"
            "with Locations((0, 0, base_t - 0.5)):\n"
            "    with GridLocations(spacing, 0, fin_count, 1):\n"
            "        Box(fin_t, W, fin_h + 0.5, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
            "```"
        ),
    ),
    KnowledgeSnippet(
        id="snippet_shell_enclosure",
        tag="壳体/盒体抽壳模板",
        keywords=("壳体", "外壳", "盒子", "腔体", "罩子", "箱体", "enclosure", "housing", "box"),
        regex=None,
        content=(
            "【build123d 腔体/外壳稳健写法（优先用内部减法腔，比 offset 抽壳更稳定）】\n"
            "```python\n"
            "with BuildSketch():\n"
            "    RectangleRounded(L, W, radius=cr)\n"
            "extrude(amount=H)\n"
            "with Locations((0, 0, wall)):\n"
            "    with BuildSketch():\n"
            "        RectangleRounded(L - 2 * wall, W - 2 * wall, radius=max(1.0, cr - wall))\n"
            "    extrude(amount=H - wall + 2.0, mode=Mode.SUBTRACT)\n"
            "```"
        ),
    ),
    KnowledgeSnippet(
        id="snippet_gear",
        tag="高阶渐开线直齿轮 API",
        keywords=("齿轮", "齿圈", "链轮", "gear", "sprocket"),
        regex=None,
        content=(
            "【推荐使用高阶特征库 machining_cad.spur_gear（精确 20° 渐开线齿廓 + 轮毂 + 键槽）】\n"
            "```python\n"
            "from machining_cad import spur_gear\n"
            "return spur_gear(module=2.5, teeth=24, face_width=18.0, bore_diameter=18.0, hub_diameter=34.0, hub_height=10.0, keyway_width=6.0, keyway_depth=2.8)\n"
            "```"
        ),
    ),
    KnowledgeSnippet(
        id="snippet_tslot",
        tag="高阶 T 型槽工作台 API",
        keywords=("t型槽", "t槽", "工作台", "槽板", "夹具板", "t-slot", "tslot"),
        regex=None,
        content=(
            "【推荐使用高阶特征库 machining_cad.t_slot_profile】\n"
            "```python\n"
            "from machining_cad import t_slot_profile\n"
            "return t_slot_profile(length=180, width=110, height=28, slot_top_width=10, slot_bottom_width=18, slot_neck_depth=8, slot_total_depth=16, slot_count=3)\n"
            "```"
        ),
    ),
    KnowledgeSnippet(
        id="snippet_assembly",
        tag="多零件装配体规范",
        keywords=("装配", "装配体", "多零件", "套件", "分体", "assembly"),
        regex=None,
        content=(
            "【build123d 多零件装配体（Compound）写法】\n"
            "若用户明确要求多零件装配体，分别构造各 `BuildPart`，再设置 `.label` 并打包返回 `Compound(children=[p1, p2])`：\n"
            "```python\n"
            "p1.label = '底座'\n"
            "p2.label = '压盖'\n"
            "return Compound(children=[p1, p2])\n"
            "```"
        ),
    ),
    KnowledgeSnippet(
        id="gb_tapped_drill",
        tag="GB/T 196 螺纹攻丝底孔速查",
        keywords=("攻丝", "底孔", "牙孔", "内螺纹", "螺纹孔", "丝锥", "tap", "thread"),
        regex=r"(?<![A-Za-z0-9])M(3|4|5|6|8|10|12|14|16)(?![A-Za-z0-9]).*(牙|攻丝|底孔|螺纹)|(?:攻丝|底孔|螺纹孔|打牙|攻牙)\s*M(3|4|5|6|8|10|12|14|16)(?![A-Za-z0-9])",
        content=(
            "【公制粗牙内螺纹攻丝底孔速查（GB/T 196，单位 mm；投产前请复核标准表）】\n"
            "- M3×0.5: 底孔 Ø2.5 | M4×0.7: 底孔 Ø3.3 | M5×0.8: 底孔 Ø4.2\n"
            "- M6×1.0: 底孔 Ø5.0 | M8×1.25: 底孔 Ø6.8 | M10×1.5: 底孔 Ø8.5\n"
            "- M12×1.75: 底孔 Ø10.2 | M14×2.0: 底孔 Ø12.0 | M16×2.0: 底孔 Ø14.0\n"
            "经验规则：普通攻丝盲孔深度建议 >= 有效牙深 + 2.5×螺距；CAD 建模中用底孔直径挖圆柱即可，勿盲目切真实螺旋牙面。"
        ),
    ),
    KnowledgeSnippet(
        id="gb_alu_profile",
        tag="常用工业铝型材规格",
        keywords=("铝型材", "型材", "欧标", "2020", "3030", "4040", "4080", "2040", "profile", "extrusion"),
        regex=r"(?<![0-9])(2020|2040|3030|3060|4040|4080)(?![0-9])",
        content=(
            "【常用欧标工业铝型材截面参考（单位 mm；不同品牌略有差异）】\n"
            "- 2020: 20×20, 槽口 6mm, 中心底孔 Ø4.2~5.0（M5/M6）\n"
            "- 3030: 30×30, 槽口 8mm, 中心底孔 Ø6.8（M8）\n"
            "- 4040: 40×40, 槽口 8~10mm, 中心底孔 Ø6.8~8.5（M8/M10）\n"
            "- 4080: 40×80, 双槽中心距 40mm, 槽口 8~10mm\n"
            "提示：型材连接角码/转接板孔距通常与槽中心距对齐（20/30/40mm），螺栓一般配 M5(20系)/M6(30系)/M8(40系) T 型螺母。"
        ),
    ),
    KnowledgeSnippet(
        id="gb_sheet_metal",
        tag="钣金折弯工艺规范",
        keywords=("钣金", "折弯", "折边", "弯板", "sheet metal", "bend"),
        regex=None,
        content=(
            "【通用钣金折弯设计规范（单位 mm）】\n"
            "- 常用板厚 t: 1.0 / 1.2 / 1.5 / 2.0 / 3.0\n"
            "- 最小内折弯半径: R_in >= t（冷轧钢/不锈钢建议 >= 1.0~1.5t，铝板建议 >= 1.5t）\n"
            "- 折弯边最小孔边距: 孔边到内折弯线距离 >= 2×t + R_in，避免孔在折弯时拉变形\n"
            "- 最小直边高度: >= 3×t + R_in；外拐角建议倒圆角 R2~R5 防划手。"
        ),
    ),
    KnowledgeSnippet(
        id="gb_motor_flange",
        tag="步进/伺服电机安装法兰",
        keywords=("电机", "步进", "伺服", "电机座", "电机支架", "nema", "42步进", "57步进", "86步进", "motor"),
        regex=r"(?<![A-Za-z0-9])nema\s*(17|23|34)(?![0-9])|(?<![0-9])(42|57|86)\s*(?:步进|电机)|(?<![0-9])(40|60|80)\s*伺服",
        content=(
            "【常用步进/伺服电机安装法兰参考（单位 mm；不同厂商出轴/止口需以手册为准）】\n"
            "- NEMA 17 (42步进): 外框 42×42, 孔距 31×31, 4×M3, 止口 Ø22\n"
            "- NEMA 23 (57步进): 外框 57×57, 孔距 47.1×47.1, 4×M5(过孔 Ø5.5), 止口 Ø38.1\n"
            "- NEMA 34 (86步进): 外框 86×86, 孔距 69.6×69.6, 4×M6(过孔 Ø6.6), 止口 Ø73\n"
            "- 60伺服: 法兰 60×60, 常见安装孔分布圆 Ø70, 4×M5, 止口 Ø50\n"
            "提示：电机安装板止口孔建议比电机止口大 +0.1~0.2mm（便于装配），周围留散热空间。"
        ),
    ),
    KnowledgeSnippet(
        id="gb_dowel_slot",
        tag="GB/T 119 定位销与调节腰型孔",
        keywords=("定位销", "销钉", "销孔", "腰型孔", "长圆孔", "滑槽", "可调孔", "dowel", "slot"),
        regex=None,
        content=(
            "【定位销（GB/T 119）与调节腰型孔规范】\n"
            "- 常用圆柱销公称直径: Ø3 / Ø4 / Ø5 / Ø6 / Ø8 / Ø10 mm（配合通常为 H7/m6 或过渡配合，孔距两端布置）\n"
            "- 调节腰型孔宽度取对应螺栓过孔直径（如 M6 取 6.6mm），总长 = 宽度 + 调节行程。\n"
            "build123d 腰型孔示例：\n"
            "```python\n"
            "with Locations(part.faces().sort_by(Axis.Z)[-1]):\n"
            "    with BuildSketch():\n"
            "        SlotOverall(width=slot_len, height=slot_w)\n"
            "    extrude(amount=-(t + 2.0), mode=Mode.SUBTRACT)\n"
            "```"
        ),
    ),
    KnowledgeSnippet(
        id="gb_oring_circlip",
        tag="GB/T 3452 O型圈沟槽与卡簧槽",
        keywords=("o型圈", "密封圈", "密封槽", "卡簧", "挡圈", "卡簧槽", "挡圈槽", "o-ring", "oring", "circlip"),
        regex=r"gb/t\s*(893|894|3452)",
        content=(
            "【O 型圈沟槽与挡圈槽设计参考（单位 mm；精密密封投产前务必复核国标）】\n"
            "- 静态径向/端面 O 型圈沟槽经验规则（线径 d2）:\n"
            "  * 沟槽深度 h ≈ 0.72~0.80 × d2（压缩率约 20%~28%）\n"
            "  * 沟槽宽度 b ≈ 1.30~1.40 × d2（预留膨胀空间），槽底圆角 R0.2~0.5\n"
            "- 孔用/轴用弹性挡圈（GB/T 893 / GB/T 894）:\n"
            "  * 务必按对应轴径/孔径查国标槽径 d2 与槽宽 m，槽口处去毛刺并避免尖锐应力集中。"
        ),
    ),
]


_SYNONYM_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("打牙", "攻丝"),
    ("攻牙", "攻丝"),
    ("跑道孔", "腰型孔"),
    ("长圆槽", "腰型孔"),
    ("椭圆孔", "腰型孔"),
    ("沉孔", "沉头孔"),
    ("42电机", "42步进 nema17"),
    ("57电机", "57步进 nema23"),
    ("86电机", "86步进 nema34"),
    ("卡环", "卡簧"),
    ("欧标型材", "铝型材"),
)


def _normalize_query(prompt: str) -> str:
    """将机加工口语同义词归一化为标准工程术语，提升中文口语召回率。"""
    normalized = prompt
    for slang, canonical in _SYNONYM_REPLACEMENTS:
        if slang in normalized:
            normalized = f"{normalized} {canonical}"
    return normalized


def retrieve_engineering_context(
    prompt: str,
    max_snippets: int = 4,
    max_chars: int = 2200,
) -> tuple[str, list[str]]:
    """根据用户提示词按同义词归一化 + 关键词 + ASCII 负向环视正则混合打分检索国标标准。

    打分规则：
    - 正则精确命中（如 M6 / 6205 / 4040 / NEMA23，支持中英数混排）每条 +3 分；
    - 关键词命中（长度>=3 记 +2 分，否则 +1 分）；
    - 按 (总分降序, 原始顺序升序) 排序，并受 ``max_snippets`` 与 ``max_chars`` 双重预算控制。

    返回 (拼装好的参考上下文文本, 命中的知识标签列表)。
    """
    expanded = _normalize_query(prompt)
    text_lower = expanded.lower()
    scored: list[tuple[int, int, KnowledgeSnippet]] = []
    for idx, item in enumerate(_SNIPPETS):
        score = sum((2 if len(kw) >= 3 else 1) for kw in item.keywords if kw in text_lower)
        if item.regex and re.search(item.regex, expanded, flags=re.IGNORECASE) is not None:
            score += 3
        if score > 0:
            scored.append((score, -idx, item))

    if not scored:
        return "", []

    scored.sort(key=lambda pair: (pair[0], pair[1]), reverse=True)
    matched: list[KnowledgeSnippet] = []
    used_chars = 0
    for _, _, item in scored:
        if len(matched) >= max_snippets:
            break
        # 至少保留第一条最高分标准；后续按字符预算裁剪，避免过度占用 System Prompt Token
        if matched and used_chars + len(item.content) > max_chars:
            continue
        matched.append(item)
        used_chars += len(item.content)

    tags = [m.tag for m in matched]
    blocks = "\n\n".join(m.content for m in matched)
    context = (
        "以下是根据用户需求自动匹配到的国标工程标准与已验证 `build123d` 代码参考，"
        "请优先遵循其中的精确尺寸与稳健写法：\n\n"
        f"{blocks}"
    )
    return context, tags


@dataclass(frozen=True)
class ModelingStrategy:
    id: str
    feature_name: str
    keywords: tuple[str, ...]
    primary_method: str
    fallback_method: str
    constraints: tuple[str, ...]
    code_hint: str = ""


_MODELING_STRATEGIES: list[ModelingStrategy] = [
    ModelingStrategy(
        id="rect_plate",
        feature_name="矩形板",
        keywords=("安装板", "底板", "平板", "垫板", "矩形板", "plate", "base"),
        primary_method="使用 Box(L, W, H, align=(Align.CENTER, Align.CENTER, Align.MIN)) 定位在 Z=0",
        fallback_method="在 Plane.XY 上用 Rectangle / RectangleRounded 草图拉伸 extrude(amount=H)",
        constraints=("底面严格位于 Z=0", "开孔深度至少为 H + 2.0 mm 避免共面奇异"),
    ),
    ModelingStrategy(
        id="cylindrical_pin",
        feature_name="圆柱销",
        keywords=("圆柱销", "定位销", "销杆", "销轴", "圆杆", "pin", "dowel", "rod"),
        primary_method="使用 Cylinder(radius=d/2, height=h, align=(Align.CENTER, Align.CENTER, Align.MIN))",
        fallback_method="在 Plane.XY 上画 Circle(d/2) 后 extrude(amount=h)",
        constraints=("明确轴线方向与端面 Z 基准", "与其他零件配合时留合理间隙防止穿模"),
    ),
    ModelingStrategy(
        id="stepped_shaft",
        feature_name="阶梯轴",
        keywords=("阶梯轴", "传动轴", "主轴", "转轴", "stepped shaft", "shaft"),
        primary_method="分段同轴 Cylinder 重叠 0.2mm 融合，或直接调用 machining_cad.stepped_shaft_with_keyway",
        fallback_method="在 Plane.XZ 上绘制半截面 Polyline(close=True) 绕 Axis.Z 执行 revolve()",
        constraints=("各轴段严格同轴", "相邻段重叠融合避免产生分离实体"),
    ),
    ModelingStrategy(
        id="tapered_tip",
        feature_name="锥形轴端",
        keywords=("锥形", "圆锥", "锥端", "倒锥", "锥度", "cone", "taper"),
        primary_method="使用 Cone(bottom_radius=r1, top_radius=r2, height=h) 与直杆重叠 0.2mm 融合",
        fallback_method="在 Plane.XZ 上绘制梯形/三角形截面绕 Axis.Z 执行 revolve()",
        constraints=("锥体大端与圆柱端面直径严格相等且同轴", "避免尖端零厚度退化面"),
    ),
    ModelingStrategy(
        id="ring_groove",
        feature_name="圆环槽 / 卡簧槽",
        keywords=("环槽", "圆环槽", "卡簧槽", "挡圈槽", "退刀槽", "凹槽", "groove", "circlip"),
        primary_method="构造同轴外径大于轴径、内径等于槽底径的环形圆柱（外圆柱减内圆柱）执行 Mode.SUBTRACT",
        fallback_method="在 Plane.XZ 上绘制槽截面矩形绕 Axis.Z 执行 revolve(mode=Mode.SUBTRACT)",
        constraints=("槽中心与轴线严格同轴", "槽宽与轴向 Z 位置精确对齐，槽深不超过轴半径的 40%"),
    ),
    ModelingStrategy(
        id="split_sleeve",
        feature_name="开口卷筒 / 开口卡环",
        keywords=("开口卷筒", "卷筒", "开口套", "卡环", "开口环", "c型环", "套筒", "split sleeve", "c-clip", "clip"),
        primary_method="直接调用 machining_cad.split_sleeve(outer_diameter, inner_diameter, length, opening_angle_deg) 或扇形圆柱减内部同轴圆柱",
        fallback_method="在 Plane.XY 上用内外同心圆弧 + 两端连线构造封闭圆弧截面后沿轴向 extrude(amount=length)",
        constraints=(
            "内外圆柱必须严格同轴",
            "保证壁厚恒定 (OD - ID)/2 > 0",
            "保证开口角度准确且生成非零体积有效实体",
            "禁止用错误的草图旋转平面导致零体积实体",
        ),
        code_hint="from machining_cad import split_sleeve\nsleeve = split_sleeve(outer_diameter=16.0, inner_diameter=12.0, length=18.0, opening_angle_deg=60.0)",
    ),
    ModelingStrategy(
        id="l_bent_rod",
        feature_name="L形弯杆 / 折弯销",
        keywords=("l形", "l型", "弯杆", "弯头", "折弯销", "折弯杆", "肘杆", "l-bend", "bent rod", "elbow"),
        primary_method="直接调用 machining_cad.l_bent_rod(diameter, straight_length, bend_radius, horizontal_length) 或直杆 + 局部圆环体(Torus切片) + 水平圆柱精确切点融合",
        fallback_method="在 Plane.XZ 构造直线+圆弧+直线的连续 Wire 路径，在起点法平面画 Circle(d/2) 执行 sweep()",
        constraints=(
            "弯头圆心高度 = 直杆结束高度 straight_length",
            "90° 折弯后水平杆中心高度 = straight_length + bend_radius（精确切点连续，绝不错位）",
            "弯头与两段直杆无缝融合为单一实体（solids=1）",
        ),
        code_hint="from machining_cad import l_bent_rod\npin = l_bent_rod(diameter=6.0, straight_length=64.0, bend_radius=4.0, horizontal_length=20.0)",
    ),
    ModelingStrategy(
        id="helical_spring",
        feature_name="螺旋弹簧",
        keywords=("弹簧", "螺旋弹簧", "压簧", "拉簧", "spring", "helix", "coil"),
        primary_method="使用 Helix(pitch, height, radius) 生成螺旋线路径，在路径起点法平面画圆执行 sweep(is_frenet=True)",
        fallback_method="用参数化离散点构造 Spline 螺旋路径再扫掠，或分段环形等效压簧实体",
        constraints=("丝径 < 节距避免自相交", "中径、节距、圈数与总高满足 height = pitch * turns"),
    ),
    ModelingStrategy(
        id="counterbore_hole",
        feature_name="沉头孔",
        keywords=("沉头孔", "沉孔", "埋头孔", "反面", "counterbore", "countersink"),
        primary_method="使用过孔 Cylinder + 沉头 Cylinder 组合 Mode.SUBTRACT（正面沉孔从 Z=T-cb_depth 向上切至 Z=T+1；反面/底面沉孔从 Z=-1 向上切至 Z=cb_depth；通孔从 Z=-1 向上高 T+2）",
        fallback_method="正面顶面可用 CounterBoreHole，但反面（底面 Z=0 向上）严禁直接用 CounterBoreHole（它会向 -Z 钻入空气！），反面必须用 Cylinder(..., align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)",
        constraints=(
            "过孔与沉孔严格同轴",
            "明确沉孔在正面（Z=T 向下）还是反面（Z=0 向上），反面沉孔严禁钻入空气",
            "明确沉孔底面 Z 高度或深度，不随意使用默认深度覆盖图纸",
        ),
    ),
    ModelingStrategy(
        id="hole_array",
        feature_name="阵列孔",
        keywords=("阵列孔", "均布孔", "分布圆", "孔阵", "bolt circle", "pattern", "polar"),
        primary_method="使用 PolarLocations(radius, count) 或 GridLocations(dx, dy, nx, ny) 定位后统一 Mode.SUBTRACT",
        fallback_method="用显式坐标列表 for (x, y) in hole_coords: 循环执行 Cylinder(..., mode=Mode.SUBTRACT)",
        constraints=("检查孔边到外缘与槽壁距离 >= 1.5mm，严禁切出残缺半圆孔"),
    ),
    ModelingStrategy(
        id="rib_feature",
        feature_name="加强筋",
        keywords=("加强筋", "筋板", "肋板", "rib"),
        primary_method="在法平面画三角轮廓（嵌入相邻壁面 0.5mm）双向拉伸 extrude(amount=t/2, both=True)",
        fallback_method="直接调用 machining_cad.rib_plate(length, height, thickness, embed=0.5)",
        constraints=("必须与两相邻壁面重叠 >= 0.5mm，绝不悬空分离"),
    ),
    ModelingStrategy(
        id="sheet_metal_bend",
        feature_name="等厚钣金折弯",
        keywords=("钣金", "折弯", "折边", "u型架", "l型支架", "sheet metal", "bend"),
        primary_method="在折弯侧面绘制等厚 U/L 形封闭截面（含内外同心圆弧 R_out = R_in + t）后沿宽度一次拉伸",
        fallback_method="直板 + 局部圆弧过渡段重叠融合，再统一倒角",
        constraints=("全段板厚恒定", "外圆角半径 = 内圆角半径 + 板厚"),
    ),
    ModelingStrategy(
        id="u_bracket_cavity",
        feature_name="U型主体与凹腔",
        keywords=("u型", "u形", "支架", "橡胶模", "模具", "凹腔", "型腔", "u-shaped", "holder", "mold"),
        primary_method="先整块拉伸外包矩形主体，再布尔切出中间 U 型开口槽与凹腔（天然保证单一实体 solids=1）",
        fallback_method="分别构造左右翼臂与后横梁并确保相互重叠 >= 1.0mm 后布尔合并，再切除凹腔",
        constraints=("严禁翼臂与横梁仅切线接触导致 3 个分离实体", "先做主体与大槽布尔，最后统一小圆角"),
    ),
]


def retrieve_modeling_strategies(
    prompt: str,
    extracted_dims: dict[str, object] | None = None,
    *,
    prefer_fallback: bool = False,
    max_items: int = 4,
) -> tuple[str, list[str]]:
    """根据用户描述与结构化特征分解，自动检索建模策略知识库。

    - prefer_fallback=False（首次生成 / 局部修复）：输出优先建模策略与关键约束；
    - prefer_fallback=True（同类错误二修切换策略）：输出备用建模策略，引导模型更换构造方法。
    """
    extra_tokens: list[str] = [prompt or ""]
    if isinstance(extracted_dims, dict):
        for feat in (extracted_dims.get("features") or []):
            if isinstance(feat, dict):
                extra_tokens.append(str(feat.get("feature_type") or ""))
                extra_tokens.append(str(feat.get("name") or ""))
                extra_tokens.append(str(feat.get("part") or ""))
        if extracted_dims.get("holes"):
            extra_tokens.append("沉头孔 阵列孔")
    expanded = _normalize_query(" ".join(extra_tokens)).lower()

    scored: list[tuple[int, int, ModelingStrategy]] = []
    for idx, st in enumerate(_MODELING_STRATEGIES):
        score = sum((2 if len(kw) >= 3 else 1) for kw in st.keywords if kw in expanded)
        if score > 0:
            scored.append((score, -idx, st))

    if not scored:
        return "", []

    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    chosen = [item for _, _, item in scored[:max_items]]
    names = [c.feature_name for c in chosen]

    blocks: list[str] = []
    for st in chosen:
        c_lines = "\n".join(f"  {i + 1}. {c}" for i, c in enumerate(st.constraints))
        if prefer_fallback:
            block = (
                f"【特征策略切换：{st.feature_name}】\n"
                f"- 严禁重复此前失败的构造方式，请切换为【备用建模方法】：{st.fallback_method}\n"
                f"- （原优先方法参考：{st.primary_method}）\n"
                f"- 关键几何约束：\n{c_lines}"
            )
        else:
            block = (
                f"【特征建模策略：{st.feature_name}】\n"
                f"- 优先建模方法：{st.primary_method}\n"
                f"- 备用建模方法：{st.fallback_method}\n"
                f"- 关键几何约束：\n{c_lines}"
            )
            if st.code_hint:
                block += f"\n- 已验证代码参考：\n```python\n{st.code_hint}\n```"
        blocks.append(block)

    header = (
        "## 建模策略切换指令（第二次自动修复 · 改用备用几何构造方法）\n"
        if prefer_fallback
        else "## 自动匹配的几何特征建模策略（请严格优先遵循）\n"
    )
    return header + "\n\n".join(blocks), names
