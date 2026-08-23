"""外购件二级类别识别（工业化计划 L4 第一步）。

**设计边界，与最初计划草稿的一处刻意偏离**：L4 原计划是"识别结果写进 L2
覆盖表（复用 ``set_part_family_override``）"，即用外购件类别覆盖
``part_family``。改成本模块这样的独立只读字段，是因为 ``part_family``
不是一个纯展示字段——它同时驱动 NL 检索的类别路由（``nl_search.py`` 的
``FAMILY_LABELS[structured.category]``）、混合检索的类别过滤
（``hierarchical_retrieve``）、几何相似度打分的"零件类型候选一致"项
（``score_cad_similarity``）。把"紧固件/轴承/直线导轨…"这类商用类别塞进
``part_family`` 的取值范围，意味着上述三处都要能正确处理这些新值，
波及面远超"零件库多显示一列"这个诉求本身。改成新增、独立、只读的
``vendor_category`` 字段：**不改** ``part_family``/``KNOWN_PART_FAMILIES``/
``FAMILY_LABELS``，检索链路零改动、零回归风险；"零件族"列继续显示几何
分类（对螺钉仍是箱体，几何上并非错误——六角头短粗回转体确实平面占比高，
这是 §11 已记录的规则边界，不是本次要"纠正"的对象），新增的"外购件类别"
列才是本次要交付的商用准确类别。

**只覆盖有把握的情况，宁可漏判也不瞎猜**：规则表只收录能用真实、可验证
证据支撑的品牌/型号特征（品牌名、国标/行标代号前缀、型号里明写的中文
字样），不对"看起来像调达型号但没有其它信号"的记录做没有依据的类别猜测——
猜错一个类别比"未识别"更糟糕，用户会当真。规则表外置在
``data/config/vendor_category_rules.json``，新增品牌/型号特征只需要改
JSON、不需要碰代码，与 N2 的 ``classification_tree.json``（分类树同义词，
另一个用途）刻意分开成两份文件，不共用。
"""

from __future__ import annotations

import json
import re
from functools import lru_cache

from machining_unified.config.paths import VENDOR_CATEGORY_RULES_PATH


@lru_cache(maxsize=1)
def _load_rules() -> tuple[dict[str, str], tuple[tuple[re.Pattern[str], str], ...]]:
    if not VENDOR_CATEGORY_RULES_PATH.is_file():
        return {}, ()
    payload = json.loads(VENDOR_CATEGORY_RULES_PATH.read_text(encoding="utf-8"))
    categories = {str(k): str(v) for k, v in payload.get("categories", {}).items()}
    rules = tuple(
        (re.compile(str(rule["pattern"]), re.IGNORECASE), str(rule["category"]))
        for rule in payload.get("rules", [])
    )
    return categories, rules


def classify_vendor_part(part_id: str) -> str | None:
    """按型号/品牌特征匹配外购件二级类别；匹配不到返回 ``None``（"尚未识别"，
    不是"通用"——两者含义不同，不能用一个假装确定的标签盖住"不知道"）。
    """

    categories, rules = _load_rules()
    for pattern, category_code in rules:
        if pattern.search(part_id):
            return categories.get(category_code, category_code)
    return None


def vendor_category_options() -> list[str]:
    """规则表里全部已定义的类别标签（用于面板筛选下拉的固定选项）。"""

    categories, _ = _load_rules()
    return sorted(set(categories.values()))


__all__ = ["classify_vendor_part", "vendor_category_options"]
