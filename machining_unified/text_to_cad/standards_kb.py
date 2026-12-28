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
