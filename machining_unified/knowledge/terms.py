"""自然语言检索的分类树与同义词映射（工业化计划 N2）。

只解决"LLM 或用户说的类别词（轴承座、法兰盘……）该归到哪个已有零件族"这一件事，
不重新定义分类体系——真正的族划分仍由 ``cad/extraction.classify_part_family``
的几何规则决定（shaft/sleeve/plate/housing/complex/general），本模块的分类树
只是这 6 个族之上的一层同义词/别名索引。

数据外置在 ``data/config/classification_tree.json``（走 D5/M4 已确立的"运营可编辑，
不改代码"模式）；文件缺失时退化为下面这份内置兜底表，保证在数据文件被误删时
分类识别功能不会直接崩溃，只是同义词覆盖面变窄。
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from machining_unified.config.paths import CLASSIFICATION_TREE_PATH

_FALLBACK_CATEGORIES: list[dict[str, Any]] = [
    {"code": "shaft", "label": "轴类零件", "synonyms": ["轴"]},
    {"code": "sleeve", "label": "套筒/衬套类零件", "synonyms": ["套筒", "衬套"]},
    {"code": "plate", "label": "板件/法兰类零件", "synonyms": ["法兰", "板件"]},
    {"code": "housing", "label": "箱体/支架类零件", "synonyms": ["箱体", "支架", "轴承座"]},
    {"code": "complex", "label": "复杂机械零件", "synonyms": ["复杂零件"]},
    {"code": "general", "label": "通用机械零件", "synonyms": ["零件"]},
]


@lru_cache(maxsize=1)
def load_classification_tree() -> list[dict[str, Any]]:
    if not CLASSIFICATION_TREE_PATH.exists():
        return _FALLBACK_CATEGORIES
    payload = json.loads(CLASSIFICATION_TREE_PATH.read_text(encoding="utf-8"))
    categories = payload.get("categories")
    return categories if categories else _FALLBACK_CATEGORIES


@lru_cache(maxsize=1)
def _synonym_index() -> dict[str, str]:
    # label 与每个同义词都指向同一个族代码；同义词表里出现重复词，
    # 后写入的类别会覆盖先写入的——数据文件里不应该有跨类别的重复同义词，
    # 这里不做校验报错，交给数据维护者自行保证（与 retrieval_params 的
    # 外置配置一样，是"运营可编辑"的数据，不是需要防御的用户输入）。
    index: dict[str, str] = {}
    for category in load_classification_tree():
        code = str(category["code"])
        index[str(category["label"]).strip().lower()] = code
        for synonym in category.get("synonyms", []):
            text = str(synonym).strip().lower()
            if text:
                index[text] = code
    return index


def known_family_codes() -> tuple[str, ...]:
    return tuple(str(category["code"]) for category in load_classification_tree())


def resolve_category(text: str | None) -> str | None:
    """把任意类别词解析成已知零件族代码；解析不出返回 ``None``（不是报错）。

    先精确匹配（同义词表命中的主路径），再退化为子串包含匹配——LLM 有时会
    输出"轴承座类零件"这种带后缀的变体，精确匹配会漏掉这种情况。
    调用方必须把 ``None`` 当作"无法确定类别"处理，不能因为解析失败而报错，
    这与项目里图号快速通道"解析不出就退化"的降级原则一致。
    """

    if not text:
        return None
    normalized = text.strip().lower()
    if not normalized:
        return None
    index = _synonym_index()
    if normalized in index:
        return index[normalized]
    # 按同义词长度从长到短尝试：短词（如"轴"）几乎是任何带这个字的长词
    # （如"轴承座"）的子串，先匹配短词会把"轴承座类零件"误判成 shaft 而不是
    # housing。字典遍历顺序等于插入顺序（先 shaft 后 housing），不排序会
    # 让先插入、更短的同义词系统性地抢先命中，这不是偶发 bug，是必然发生。
    for synonym in sorted(index, key=len, reverse=True):
        if synonym and synonym in normalized:
            return index[synonym]
    return None
