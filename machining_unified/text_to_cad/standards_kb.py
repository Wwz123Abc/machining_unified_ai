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
    KnowledgeSnippet(
        id="gb_linear_guide",
        tag="直线导轨与滑块安装规范（MGN/HGR）",
        keywords=("直线导轨", "导轨", "滑轨", "滑块", "上银", "hiwin", "mgn", "hgr", "hgw", "linear guide"),
        regex=r"(?<![A-Za-z0-9])(MGN|MGW|HGR|HGW|EGR|EGW)\s*(9|12|15|20|25|30)(?![0-9])",
        content=(
            "【常用直线导轨安装基准参考（HIWIN 官方样本 MGN/HGR 系列，单位 mm）】\n"
            "- MGN12: 轨宽 12, 轨高 8.0, M3 节距 25, 建议靠山台肩高 <= 2.5\n"
            "- MGN15: 轨宽 15, 轨高 10.0, M3 节距 40, 建议靠山台肩高 <= 3.5\n"
            "- HGR15: 轨宽 15, 轨高 15.0, M4 节距 60, 轨底距 H1=4.3 (建议靠山台肩高 3.5, 根部圆角 <= R0.5)\n"
            "- HGR20: 轨宽 20, 轨高 17.5, M5 节距 60, 轨底距 H1=4.6 (建议靠山台肩高 4.0, 根部圆角 <= R0.6)\n"
            "- HGR25: 轨宽 23, 轨高 22.0, M6 节距 60, 轨底距 H1=5.5 (建议靠山台肩高 4.5~5.0, 根部圆角 <= R1.0)\n"
            "提示：注意 HGR25 导轨实际宽度为 23mm（非 25mm）；靠山台肩根部宜切 0.5~1.0mm 清根避让槽防干涉。"
        ),
    ),
    KnowledgeSnippet(
        id="gb_pneumatic_cylinder",
        tag="气缸与气口接口规范（SMC/亚德客）",
        keywords=("气缸", "手指气缸", "滑台气缸", "气爪", "气口", "气管", "smc", "hlq", "mhf", "sda", "mal", "pneumatic", "cylinder"),
        regex=r"(?<![A-Za-z0-9])(HLQ|MHF2?|SDA|MAL|MGPM|MXS|CXSM)\s*\d+(?![A-Za-z0-9])|(?<![A-Za-z0-9])G1/(8|4|2)(?![0-9])",
        content=(
            "【气动元件安装与 ISO 228 圆柱管螺纹气口底孔参考（单位 mm）】\n"
            "- 常用气口攻丝底孔：M5×0.8 → Ø4.2 | G1/8(28牙) → Ø8.8 | G1/4(19牙) → Ø11.8 | G3/8(19牙) → Ø15.25\n"
            "- 气缸安装孔通常配 2× Ø3/Ø4 H7 定位销孔 + 4× M4/M5 沉头或螺纹孔，进排气口在侧面沿水平轴贯穿至主缸孔。\n"
            "提示：G 系列为平行管螺纹，需留端面 O 型圈/垫片密封平面；多向通孔务必校核错位间距 >= 2.0mm 防气路串通。"
        ),
    ),
    KnowledgeSnippet(
        id="gb_ball_screw_support",
        tag="滚珠丝杠与支撑座规范（SFU/BK/BF）",
        keywords=("滚珠丝杠", "丝杠", "丝杆", "螺母座", "支撑座", "sfu", "bk10", "bk12", "bk15", "bf12", "ball screw"),
        regex=r"(?<![A-Za-z0-9])(SFU\d{4}|BK1[025]|BF1[025]|FK1[025]|FF1[025])(?![0-9])",
        content=(
            "【滚珠丝杠螺母与支撑座安装参考（单位 mm）】\n"
            "- SFU1605 螺母: 筒径 Ø28, 法兰 Ø48 (双边切平宽 40, 厚 10), PCD Ø38, 6×Ø5.5(M5)\n"
            "- SFU2005 螺母: 筒径 Ø36, 法兰 Ø58 (双边切平宽 44, 厚 10), PCD Ø47, 6×Ø6.6(M6)\n"
            "- BK12/BF12 支撑座: 中心高 25, 底宽 60, 安装孔距 46, 安装过孔 Ø5.5/沉头 Ø9.5(配 M5)\n"
            "- BK15/BF15 支撑座: 中心高 28, 底宽 70, 安装孔距 54, 安装过孔 Ø5.5/沉头 Ø11(配 M5)\n"
            "提示：螺母座中心高必须与 BK/BF 支撑座及导轨滑块高度严格对齐。"
        ),
    ),
    KnowledgeSnippet(
        id="gb_pipe_flange",
        tag="管法兰与圆盘法兰规范（GB/T 9119）",
        keywords=("管法兰", "法兰", "法兰盘", "分布圆", "pcd", "dn15", "dn20", "dn25", "dn50", "flange"),
        regex=r"(?<![A-Za-z0-9])DN(15|20|25|32|40|50|65|80|100)(?![0-9])",
        content=(
            "【常用平焊管法兰参考（GB/T 9119 PN16，单位 mm；压力容器请按现行国标复核）】\n"
            "- DN15: 外径 Ø95, PCD Ø65, 4×Ø14(M12), 厚 14 | DN25: 外径 Ø115, PCD Ø85, 4×Ø14(M12), 厚 16\n"
            "- DN40: 外径 Ø150, PCD Ø110, 4×Ø18(M16), 厚 18 | DN50: 外径 Ø165, PCD Ø125, 4×Ø18(M16), 厚 20\n"
            "- DN80: 外径 Ø200, PCD Ø160, 8×Ø18(M16), 厚 20 | DN100: 外径 Ø220, PCD Ø180, 8×Ø18(M16), 厚 22\n"
            "提示：常规圆盘法兰优先调用 `machining_cad.flange_plate(...)`，螺栓孔用 `PolarLocations(pcd/2, n)` 均布。"
        ),
    ),
    KnowledgeSnippet(
        id="gb_countersink_screw",
        tag="GB/T 70.3 90° 沉头（平头）螺钉锥孔",
        keywords=("平头螺钉", "平头螺丝", "锥形沉孔", "90度沉孔", "埋头螺钉", "countersink", "flat head"),
        regex=r"(?:平头|埋头|锥形沉孔|90°沉孔).*(?:M[3-9]|M1[02])|(?:M[3-9]|M1[02]).*(?:平头|埋头|锥形沉孔)",
        content=(
            "【国标 90° 内六角平圆/沉头螺钉锥形沉孔（GB/T 70.3 / ISO 10642，单位 mm）】\n"
            "- M3: 过孔 Ø3.4, 螺钉头径 dk<=6.72, 建议 90° 锥口 Ø6.9\n"
            "- M4: 过孔 Ø4.5, 螺钉头径 dk<=8.96, 建议 90° 锥口 Ø9.1\n"
            "- M5: 过孔 Ø5.5, 螺钉头径 dk<=11.20, 建议 90° 锥口 Ø11.4\n"
            "- M6: 过孔 Ø6.6, 螺钉头径 dk<=13.44, 建议 90° 锥口 Ø13.6\n"
            "- M8: 过孔 Ø9.0, 螺钉头径 dk<=17.92, 建议 90° 锥口 Ø18.1\n"
            "- M10: 过孔 Ø11.0, 螺钉头径 dk<=22.40, 建议 90° 锥口 Ø22.6\n"
            "提示：板厚应 >= 锥深 + 1.5mm（锥深 = (锥口径 - 过孔径) / 2），避免孔口变薄刃。"
        ),
    ),
    KnowledgeSnippet(
        id="gb_cnc_machining_design",
        tag="CNC 机加工可制造性（DFM）规范",
        keywords=("cnc", "机加工", "铣削", "加工中心", "清根", "避空槽", "减重槽", "薄壁", "可制造性"),
        regex=None,
        content=(
            "【CNC 三轴铣削核心可制造性规范（单位 mm）】\n"
            "- 内腔竖直转角必须留立铣刀圆角：建议 R >= 槽深 / 6（常用 R2 / R3 / R5），避免 R=0 内直角；\n"
            "- 最小安全壁厚：铝合金 >= 1.5mm（推荐 >= 2.0mm），碳钢/不锈钢 >= 1.0~1.5mm；\n"
            "- 孔边到外缘/槽壁安全距离 >= 1.5~2.0mm，盲孔深径比 <= 5；\n"
            "- 装配靠山直角根部宜切 0.5~1.0mm 清根越程槽，保证配合件贴合不顶角。"
        ),
    ),
    KnowledgeSnippet(
        id="gb_bearing_shoulder",
        tag="轴承轴肩、退刀槽与端盖定位规范",
        keywords=("轴肩", "退刀槽", "越程槽", "轴承端盖", "压盖", "定位台肩", "shoulder", "undercut"),
        regex=None,
        content=(
            "【轴承定位轴肩与磨削退刀槽规范（单位 mm）】\n"
            "- 轴肩高度 h：一般取轴承内圈厚度的 2/3~3/4（常用 2.5~5.0mm），既保证可靠轴向定位又不高于内圈外缘；\n"
            "- 轴肩根部过渡圆角 R 必须小于轴承内圈倒角 r（通常 R <= 0.5~0.8mm），或切宽 2~3mm × 深 0.5~1.0mm 的退刀槽；\n"
            "- 轴承端盖止口与座孔采用间隙配合（止口外径 = 轴承孔径 D - 0.05mm），压紧面伸入轴承室 2~4mm。"
        ),
    ),
    KnowledgeSnippet(
        id="gb_pulley_coupling",
        tag="同步带轮（GT2/HTD）与联轴器锁紧规范",
        keywords=("同步带轮", "同步轮", "皮带轮", "带轮", "联轴器", "顶丝", "d型轴", "gt2", "htd", "pulley", "coupling"),
        regex=r"(?<![A-Za-z0-9])(GT2|HTD\s*[358]M|T5|AT5|XL)(?![A-Za-z0-9])",
        content=(
            "【同步带轮与联轴器常用结构参考（单位 mm）】\n"
            "- 常见齿距：GT2 = 2.0mm | HTD 3M = 3.0mm | HTD 5M = 5.0mm；带轮两端挡边厚 1.5~2.0mm，外径比齿顶大 4~6mm；\n"
            "- 轮毂径向顶丝孔：轴径 <= 8mm 配 M3(底孔 Ø2.5)，轴径 8~14mm 配 M4(Ø3.3)，轴径 14~22mm 配 M5(Ø4.2)；\n"
            "- D 型扁轴切边深度一般为 0.15~0.25 × 轴半径（如 Ø8 轴切深 0.8~1.0mm），顶丝正对扁平面锁紧。"
        ),
    ),
    KnowledgeSnippet(
        id="gb_3d_printing_clearance",
        tag="3D 打印（FDM/SLA）间隙与自支撑规范",
        keywords=("3d打印", "fdm", "sla", "光固化", "打印件", "卡扣", "悬垂", "3d print"),
        regex=None,
        content=(
            "【3D 打印零件装配间隙与结构设计参考（单位 mm）】\n"
            "- 装配间隙：紧配/插接留单边 0.10~0.15mm，滑配/转动留单边 0.25~0.40mm；\n"
            "- 最小壁厚：FDM >= 1.6mm（4 圈 0.4mm 喷嘴），SLA >= 1.2mm；\n"
            "- 悬垂角度尽量 <= 45°，底面外缘宜倒 C0.5~C1.0 倒角防象脚效应，小孔建议实测偏大 +0.2mm 补偿收缩。"
        ),
    ),
]


_SYNONYM_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("打牙", "攻丝"),
    ("攻牙", "攻丝"),
    ("跑道孔", "腰型孔"),
    ("长圆槽", "腰型孔"),
    ("腰形槽", "腰型孔"),
    ("腰形孔", "腰型孔"),
    ("椭圆孔", "腰型孔"),
    ("沉孔", "沉头孔"),
    ("平头螺丝", "平头螺钉 锥形沉孔"),
    ("42电机", "42步进 nema17"),
    ("57电机", "57步进 nema23"),
    ("86电机", "86步进 nema34"),
    ("卡环", "卡簧"),
    ("欧标型材", "铝型材"),
    ("滑轨", "直线导轨"),
    ("丝杆", "滚珠丝杠"),
    ("同步轮", "同步带轮"),
    ("越程槽", "退刀槽"),
    ("气爪", "手指气缸 气缸"),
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
    ModelingStrategy(
        id="pillow_block_housing",
        feature_name="立式轴承座 / 水平轴承孔座体",
        keywords=("轴承座", "立式轴承座", "轴承孔", "注油孔", "pillow block", "bearing housing"),
        primary_method="优先调用 machining_cad.pillow_block_housing，或底座 + 立墙（立墙 X 宽必须 >= 轴承外径 D + 2×wall，严禁用底座 Y 宽 W 替代！）融合后，沿 Y 贯穿轴承孔并从顶部打竖直注油孔至孔内壁",
        fallback_method="在 Plane.XZ 绘制底座以上半圆拱顶立墙轮廓沿 Y 双向拉伸与底座重叠 0.5mm 融合，再切轴承孔与腰形安装槽",
        constraints=(
            "立墙横向宽度必须严格大于轴承外径 D + 2×wall（否则轴承孔会把立墙切穿劈成 2 个悬空实体）",
            "轴承中心高 H 需满足 H - D/2 >= base_thickness + 2mm",
            "顶部注油孔贯通至轴承孔内壁（Z 从顶面到 H + D/2 - 2mm），不可只打盲孔未连通",
        ),
    ),
    ModelingStrategy(
        id="stadium_slot",
        feature_name="腰形槽 / 调节长圆孔",
        keywords=("腰形槽", "腰型槽", "腰型孔", "腰形孔", "长圆孔", "调节槽", "slot", "obround"),
        primary_method="在 Plane.XY.offset(-1.0) 草图中使用 SlotOverall(width=slot_len, height=slot_w) 沿 Z 贯穿切除 extrude(amount=T+2.0, mode=Mode.SUBTRACT)",
        fallback_method="在同草图中用中心 Rectangle(slot_len - slot_w, slot_w) 并集两端 Circle(slot_w/2) 后一次贯穿切除",
        constraints=(
            "腰形槽总长 slot_len 必须严格大于槽宽 slot_w",
            "槽外端距零件边缘及相邻立墙至少保留 >= 2.0mm 安全壁厚",
        ),
    ),
    ModelingStrategy(
        id="countersink_hole",
        feature_name="90° 锥形沉头孔（平头螺钉）",
        keywords=("平头螺钉", "平头螺丝", "锥形沉孔", "埋头", "countersink"),
        primary_method="正面顶面使用 CounterSinkHole(radius=r_through, counter_sink_radius=r_head, counter_sink_angle=90)；或通孔 Cylinder + 倒置 Cone 组合 Mode.SUBTRACT",
        fallback_method="反面（底面 Z=0 向上）严禁直接用 CounterSinkHole（会朝 -Z 钻空），必须用通孔 Cylinder + Z=0 处底大顶小的 Cone(..., mode=Mode.SUBTRACT)",
        constraints=(
            "锥形沉孔深度 (d_head - d_through)/2 必须小于板厚 - 1.5mm，防孔口切穿成薄刃",
            "过孔与锥口严格同轴",
        ),
    ),
    ModelingStrategy(
        id="flange_with_boss",
        feature_name="带凸台/止口圆盘法兰",
        keywords=("法兰", "法兰盘", "圆盘", "端盖", "压盖", "止口", "flange", "cap"),
        primary_method="优先调用 machining_cad.flange_plate，或同轴分段 Cylinder 重叠 0.2mm 融合主体与止口凸台，再以 PolarLocations(pcd/2, n) 统一切除螺栓孔阵",
        fallback_method="在 Plane.XZ 绘制带止口台阶的回转半截面执行 revolve()，再打中心孔与均布螺栓孔",
        constraints=(
            "外圆、止口凸台、中心孔与螺栓分布圆必须严格同轴",
            "螺栓孔分布圆 PCD 满足 中心孔径 + 2×孔径 + 4mm <= PCD <= 法兰外径 - 2×孔径 - 4mm",
        ),
    ),
    ModelingStrategy(
        id="hollow_enclosure_pocket",
        feature_name="多腔体 / 减重槽盒体",
        keywords=("壳体", "外壳", "盒体", "腔体", "减重槽", "格栅", "enclosure", "pocket", "cavity"),
        primary_method="先整块拉伸外轮廓（RectangleRounded），再从顶面或指定面以内部减法腔（RectangleRounded / Box Mode.SUBTRACT）挖出主腔与分格减重槽",
        fallback_method="将底板与四周封闭围墙重叠 0.5mm 融合构造腔体，严禁在复杂多特征上盲目使用易报错的 offset 抽壳",
        constraints=(
            "底厚与侧壁厚均 >= 1.5mm，内腔圆角 radius = max(1.0, outer_r - wall)",
            "若要求背面减重槽，务必从底面 Z=-1 向上切除至指定槽深，不可挖到正面",
        ),
    ),
    ModelingStrategy(
        id="dovetail_t_slot",
        feature_name="T 型槽 / 燕尾槽",
        keywords=("t型槽", "t槽", "燕尾槽", "导槽", "t-slot", "dovetail"),
        primary_method="优先调用 machining_cad.t_slot_profile，或在端面（Plane.YZ / Plane.XZ）绘制完整 T 型或燕尾封闭截面后沿通长方向一次 extrude(mode=Mode.SUBTRACT)",
        fallback_method="先切上口窄颈矩形槽，再切底部宽腔矩形/梯形槽，两槽高度重叠 >= 0.5mm 保证贯通",
        constraints=("槽顶颈深与总深之和必须小于板厚 - 4mm，保证槽底承载强度",),
    ),
    ModelingStrategy(
        id="d_shaft_and_setscrew",
        feature_name="D 型扁轴与径向顶丝孔",
        keywords=("d型轴", "扁轴", "切边轴", "顶丝", "止付螺钉", "同步带轮", "联轴器", "d-shaft", "setscrew"),
        primary_method="D 型轴先生成整圆轴，再用单侧切边 Box(mode=Mode.SUBTRACT) 切平扁面；轮毂径向顶丝孔用旋转 90° 的 Cylinder 从外圆贯通至内孔壁",
        fallback_method="在 Plane.XY 绘制圆与弦截交的 D 形草图直接拉伸",
        constraints=("径向顶丝孔中心轴线必须垂直穿过主轴轴线并贯通至内孔，且避开键槽空腔",),
    ),
    ModelingStrategy(
        id="chamfer_fillet_order",
        feature_name="倒角与圆角防爆顺序",
        keywords=("倒角", "圆角", "清角", "去毛刺", "chamfer", "fillet"),
        primary_method="所有主体融合、孔、槽布尔切除完成后，在最后阶段按明确几何条件筛选边再执行 fillet / chamfer",
        fallback_method="若批量倒角/圆角导致 OCCT 拓扑失败，缩小半径至壁厚 30% 以内，或拆分为外轮廓竖直边与顶面边分批包裹 try/except 执行",
        constraints=(
            "倒角/圆角尺寸严禁大于相邻最小台阶宽或壁厚的 40%",
            "禁止在布尔合并前对接触边提前倒圆角，避免产生缝隙或分离实体",
        ),
    ),
    ModelingStrategy(
        id="multi_step_datum_plate",
        feature_name="多台阶 / 正反面异形安装板",
        keywords=("台阶", "多台阶", "平台", "沉台", "凹台", "异形板", "安装块", "stepped", "datum"),
        primary_method="统一以底面 Z=0 为全局绝对基准，先按总长×总宽×总高拉伸整块毛坯，再按每级平台目标 Z 高度自顶向下逐层布尔切除（切至准确 Z 平面）",
        fallback_method="在底板基准上按绝对 Z 坐标分段叠加凸台（向下重叠 0.5mm 防悬空），最后统一开正反面孔系",
        constraints=(
            "所有平台高度必须直接引用绝对 Z 坐标（以底面 Z=0 计），避免层层累加产生累积误差",
            "各台阶高度差与图纸标注严格一致",
        ),
    ),
]


def retrieve_modeling_strategies(
    prompt: str,
    extracted_dims: dict[str, object] | None = None,
    *,
    prefer_fallback: bool = False,
    max_items: int = 4,
    failed_diagnostics: list[dict[str, object]] | None = None,
) -> tuple[str, list[str]]:
    """根据用户描述、结构化特征分解与失败诊断信息，精准检索建模策略知识库。

    - prefer_fallback=False（首次生成 / 局部修复）：输出优先建模策略与关键约束；
    - prefer_fallback=True（同类错误二修切换策略）：输出备用建模策略，引导模型更换构造方法；
    - failed_diagnostics（可选）：仅注入与失败特征直接相关的策略词，避免无关策略污染 Prompt。
    """
    extra_tokens: list[str] = [prompt or ""]
    if isinstance(extracted_dims, dict):
        for feat in (extracted_dims.get("features") or []):
            if isinstance(feat, dict):
                extra_tokens.append(str(feat.get("feature_type") or ""))
                extra_tokens.append(str(feat.get("name") or ""))
                extra_tokens.append(str(feat.get("part") or ""))
        holes = extracted_dims.get("holes") or []
        if isinstance(holes, list):
            for h in holes:
                if not isinstance(h, dict):
                    continue
                htype = str(h.get("type") or "").strip().lower()
                cb_dia = h.get("counterbore_diameter")
                side = str(h.get("side") or "").strip().lower()
                pos = h.get("positions")
                try:
                    cnt = int(h.get("count") or (len(pos) if isinstance(pos, list) else 0) or 1)
                except (TypeError, ValueError):
                    cnt = 1
                has_cb_dia = False
                if cb_dia is not None and cb_dia not in (0, 0.0, "", False):
                    try:
                        has_cb_dia = float(cb_dia) > 0.0
                    except (TypeError, ValueError):
                        has_cb_dia = False
                if htype == "counterbore" or has_cb_dia:
                    extra_tokens.append("沉头孔")
                    if side in ("bottom", "back", "反面", "底面"):
                        extra_tokens.append("反面")
                elif htype == "countersink":
                    extra_tokens.append("锥形沉孔 countersink")
                if cnt >= 3 or h.get("pcd") or h.get("pattern"):
                    extra_tokens.append("阵列孔")
        platforms = extracted_dims.get("platform_heights") or []
        if isinstance(platforms, list) and len(platforms) >= 2:
            extra_tokens.append("多台阶")

    diag_tokens: list[str] = []
    if isinstance(failed_diagnostics, list):
        _diag_type_map = {
            "counterbore": "沉头孔",
            "countersink": "锥形沉孔 countersink",
            "hole_position": "阵列孔",
            "platform": "多台阶",
            "bend": "弯杆 弯头",
            "cone": "圆锥",
            "slot": "腰形槽",
            "split_sleeve": "开口卷筒",
            "ring_groove": "圆环槽",
            "spring": "螺旋弹簧",
        }
        for d in failed_diagnostics:
            if not isinstance(d, dict):
                continue
            if str(d.get("status") or "").lower() not in ("fail", "error", ""):
                continue
            ft = str(d.get("feature_type") or "").strip().lower()
            mapped = _diag_type_map.get(ft)
            if mapped:
                diag_tokens.append(mapped)
            elif ft and ft not in ("bounding_box", "hole", "through", "blind"):
                diag_tokens.append(ft)
            reason = str(d.get("reason") or "")
            if "反面沉孔" in reason:
                diag_tokens.append("沉头孔 反面")
            elif "沉孔" in reason:
                diag_tokens.append("沉头孔")
            elif "腰形槽" in reason or "腰型槽" in reason:
                diag_tokens.append("腰形槽")
            elif "弯头" in reason or "弯杆" in reason:
                diag_tokens.append("弯杆 弯头")

    expanded = _normalize_query(" ".join(extra_tokens)).lower()
    diag_expanded = _normalize_query(" ".join(diag_tokens)).lower() if diag_tokens else ""

    scored: list[tuple[int, int, ModelingStrategy]] = []
    for idx, st in enumerate(_MODELING_STRATEGIES):
        score = sum((2 if len(kw) >= 3 else 1) for kw in st.keywords if kw in expanded)
        if diag_expanded:
            # 对失败诊断直接命中的特征策略加权，确保修复阶段精准优先召回故障特征策略
            score += sum((4 if len(kw) >= 3 else 2) for kw in st.keywords if kw in diag_expanded)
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
