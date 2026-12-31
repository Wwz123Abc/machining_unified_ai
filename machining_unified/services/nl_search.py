"""自然语言检索：LLM 翻译层 + 结构化查询接线（工业化计划 N1/N3）。

核心思路（对应调研方案第五部分）：**不让 LLM"看懂 3D"，只让它当翻译官**——
把自然语言翻译成结构化字段，再交给现有引擎去查：图号→图号快速通道，
类别→零件族过滤，材料/表面处理→本模块新写的属性精确匹配（补 BM25 对
结构化事实恒为零命中的已知缺口），其余关键词→现有 ``hybrid_retrieve``
混合排序。不重造检索引擎，只补翻译层和一条新的属性匹配通道。

降级原则与 ``retrieve_cad_rag.generate_rag_explanation`` 一致：没有 DeepSeek
Key、超时或解析失败都不能让检索失败，只能退化为现有的纯文字检索
（``search_by_text``），检索能力不因为翻译层不可用而下降。
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any

from dotenv import load_dotenv
from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field

from machining_unified.cad.retrieval import load_cad_catalog
from machining_unified.config.paths import PROJECT_ROOT
from machining_unified.dto import TextSearchResult
from machining_unified.knowledge.engineering import (
    FAMILY_LABELS,
    _identifier_matches,  # 与图号快速通道共用同一套解析，见函数内注释
    hybrid_retrieve,
    part_family,
)
from machining_unified.knowledge.terms import known_family_codes, resolve_category
from machining_unified.services.model_search import _cliff_truncate, _hybrid_hits, search_by_text

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StructuredQuery:
    """翻译层的输出：自然语言查询拆成的结构化字段。"""

    part_id: str | None = None
    # 已解析为已知零件族代码（shaft/sleeve/plate/housing/complex/general）；
    # LLM 输出的类别词无法归类时为 None，调用方按"无类别约束"处理，不报错。
    category: str | None = None
    attributes: dict[str, str] = field(default_factory=dict)
    keywords: str | None = None
    # LLM 原始类别输出，仅用于展示/日志，不参与检索判断。
    raw_category_label: str | None = None


class _NLQuerySchema(BaseModel):
    """DeepSeek function-calling 的输出 schema，约束字段与取值以防幻觉。"""

    part_id: str | None = Field(default=None, description="查询中出现的具体图号/零件编号；没有就填 null，不要编造")
    category: str | None = Field(default=None, description="零件类别的自然语言描述（如“轴承座”“法兰盘”）；没有明确类别就填 null")
    material: str | None = Field(default=None, description="查询中明确提到的材料；没有就填 null，不要编造")
    surface_treatment: str | None = Field(default=None, description="查询中明确提到的表面处理；没有就填 null，不要编造")
    keywords: str | None = Field(default=None, description="除图号/类别/材料/表面处理外，用于文字检索的其余关键词或形状/功能描述")


def _invoke_llm_translation(query: str, api_key: str) -> _NLQuerySchema:
    """实际发起 DeepSeek function-calling 调用。单独成函数，便于测试直接打桩，
    不必深入 mock LangChain 的 Runnable 组合内部。"""

    model = ChatOpenAI(
        model=os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
        api_key=api_key,
        base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        temperature=0,
        # 与 generate_rag_explanation 同一个理由：翻译失败比不翻译更差，
        # 不能让这一步的网络挂起拖死整个检索请求。
        timeout=15.0,
        max_retries=1,
        # method="function_calling"：langchain_openai 默认走 json_schema 严格模式，
        # 实测 DeepSeek 直接拒绝（400 "This response_format type is unavailable
        # now"）。DeepSeek 的 API 文档只承诺 OpenAI 风格的 tool/function calling，
        # 没有承诺更新的严格 json_schema 模式；改成 function_calling 用真实 Key
        # 验证过可以正常返回结构化结果。
    ).with_structured_output(_NLQuerySchema, method="function_calling")

    prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "你是机械零件检索的翻译官，只负责把用户的自然语言查询翻译成结构化字段，"
                "不进行任何检索、排序或推理判断，不编造查询中没有出现的信息；"
                "无法从原文直接确定的字段一律留空（null）。",
            ),
            ("human", "{query}"),
        ]
    )
    return (prompt | model).invoke({"query": query})


def _to_structured_query(parsed: _NLQuerySchema) -> StructuredQuery:
    """把 schema 输出映射成内部结构化查询：类别词解析、属性字段过滤。

    与 LLM 调用本身分离，是纯逻辑，便于单独测试类别解析/属性提取是否正确，
    不需要在测试里假装一次真实的 DeepSeek 调用。
    """

    category_code = resolve_category(parsed.category)
    attributes = {
        key: value.strip()
        for key, value in {"material": parsed.material, "surface_treatment": parsed.surface_treatment}.items()
        if value and value.strip()
    }
    return StructuredQuery(
        part_id=(parsed.part_id or "").strip() or None,
        category=category_code,
        attributes=attributes,
        keywords=(parsed.keywords or "").strip() or None,
        raw_category_label=parsed.category,
    )


def translate_nl_query(query: str) -> tuple[StructuredQuery | None, str | None]:
    """把自然语言查询翻译成结构化字段。

    返回 ``(结构化查询, None)`` 表示翻译成功；返回 ``(None, 原因说明)``
    表示已降级，调用方应改用现有的纯文字检索。永远不抛异常——翻译只是
    锦上添花，让它的失败方式和已经上线的 ``generate_rag_explanation`` 一致。
    """

    load_dotenv(PROJECT_ROOT / ".env")
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        return None, "未配置 DeepSeek Key，已使用普通文字检索"
    if not query.strip():
        return None, "查询为空，已使用普通文字检索"

    try:
        parsed = _invoke_llm_translation(query, api_key)
    except Exception as error:  # noqa: BLE001 - 外部服务边界，失败模式不可枚举（同 generate_rag_explanation）
        logger.exception("自然语言翻译失败，已降级为普通文字检索", extra={"query_length": len(query)})
        return None, f"自然语言翻译失败（{error}），已使用普通文字检索"

    return _to_structured_query(parsed), None


def _family_filtered_candidates(records: list[dict[str, Any]], category: str | None) -> list[dict[str, Any]]:
    if not category:
        return records
    filtered = [record for record in records if part_family(record) == category]
    # 路由错误时空集合退化为全库，而不是让用户拿到一个空结果——
    # 与 hierarchical_retrieve 的族路由回填是同一个降级原则。
    return filtered or records


def _attribute_matches(records: list[dict[str, Any]], attributes: dict[str, str]) -> list[dict[str, Any]]:
    """按 ``design_metadata`` 做属性精确匹配（新写，N3 要求）。

    这是 BM25 分支对材料类查询恒为零命中的已知缺口（见 CLAUDE.md 第 11 节：
    ``enriched_text`` 根本没有属性行，"45钢的轴"这类查询在 BM25 上永远零命中，
    与数据多少无关）。BM25/向量都是从自由文本里统计词频或语义距离，抠不出
    "材料=45钢"这种结构化事实，必须直接比较目录记录里已回填的 ``design_metadata``。
    大小写不敏感的精确匹配（不是子串/模糊匹配）：材料/表面处理是需要精确对上的
    工程事实，不适合模糊命中。
    """

    if not attributes:
        return []
    matches = []
    for record in records:
        design = record.get("design_metadata") or {}
        if all(
            str(design.get(key, "")).strip().lower() == value.strip().lower()
            for key, value in attributes.items()
        ):
            matches.append(record)
    return matches


def search_by_structured_query(structured: StructuredQuery, top_k: int) -> TextSearchResult:
    """把结构化查询接到现有引擎，不重造检索引擎（N3）。

    - 图号 → 复用 ``knowledge.engineering._identifier_matches``，与写入期/
      现有文字检索图号快速通道同一套解析规则；
    - 类别 → 只影响非确定性候选的排序范围（软过滤），**不排除已确认的事实命中**；
    - 材料/表面处理 → 上面新写的 ``_attribute_matches``；
    - 关键词（含图号原文，帮助 BM25 命中）→ 现有 ``hybrid_retrieve``。

    图号命中与属性命中都会被置顶，但真实分数不变——置顶只调整排序位置，
    不会像人工编一个满分去冒充计算出的分数（与图号快速通道同一条项目原则）。

    **N6 修复（2026-08-19，黄金集回放骨架首测发现）**：图号/属性这类确定性命中
    必须在**全库**范围内计算，不能先被类别硬过滤挡在候选集之外——实测
    "45钢的轴类零件"被 LLM 翻成 ``category=shaft``，而材料标注为 45钢 的
    TEACH-CAD-001 几何族实际是 ``housing``（文件名带 "shaft" 但几何分类不是），
    旧实现里类别过滤发生在属性匹配**之前**，正确答案在还没来得及被属性匹配
    检查之前就已经被踢出候选集，material Recall@10 因此恒为 0%——不是数据
    不够，是过滤顺序错了。修法：先在全库上算出确定性命中，再把它们并入
    （而不是受限于）类别过滤后的候选集，确保它们既能进入最终排序、
    又能拿到 ``hybrid_retrieve`` 算出的真实分数（不是编造的占位分）。
    """

    records = load_cad_catalog()

    # 确定性命中：必须在全库范围内计算，类别过滤不能排除已经被事实确认的记录。
    pinned_records: dict[str, dict[str, Any]] = {}
    if structured.part_id:
        for record in _identifier_matches(structured.part_id, records):
            pinned_records[str(record["part_id"])] = record
    if structured.attributes:
        for record in _attribute_matches(records, structured.attributes):
            pinned_records[str(record["part_id"])] = record

    # 类别只用来收窄非确定性候选的排序范围（软过滤，空族退化为全库）；
    # 确定性命中即使被类别过滤挡在外面，也要并入候选集才能拿到真实分数。
    category_candidates = _family_filtered_candidates(records, structured.category)
    category_ids = {str(record["part_id"]) for record in category_candidates}
    candidates = list(category_candidates) + [
        record for part_id, record in pinned_records.items() if part_id not in category_ids
    ]

    query_text = " ".join(part for part in (structured.part_id, structured.keywords) if part) or (
        structured.raw_category_label or "零件"
    )
    # top_k 取候选总数：让 hybrid_retrieve 给每个候选都打出真实分数，
    # 后面置顶命中记录时才有真实分数可用，不需要为置顶记录编造分数。
    ranked = hybrid_retrieve(query_text, top_k=len(candidates) or 1, candidates=candidates)

    pinned_ids = set(pinned_records)
    if pinned_ids:
        pinned = [item for item in ranked if str(item["record"]["part_id"]) in pinned_ids]
        remaining = [item for item in ranked if str(item["record"]["part_id"]) not in pinned_ids]
        # 仅对 remaining 执行断崖截断，避免置顶的确定性精确命中破坏降序前提或被误截断
        pinned_hits = _hybrid_hits(pinned[:top_k])
        slots_left = max(0, top_k - len(pinned_hits))
        remaining_hits = _cliff_truncate(_hybrid_hits(remaining[:slots_left])) if slots_left else ()
        hybrid_hits = pinned_hits + remaining_hits
    else:
        hybrid_hits = _cliff_truncate(_hybrid_hits(ranked[:top_k]))
    families = (FAMILY_LABELS[structured.category],) if structured.category else ()
    return TextSearchResult(semantic=(), hybrid=hybrid_hits, families=families)


def search_by_natural_language(
    query: str, top_k: int
) -> tuple[TextSearchResult, StructuredQuery | None, str | None]:
    """自然语言检索入口：翻译成功走结构化通道，翻译失败/降级退回普通文字检索。

    返回的 ``StructuredQuery``/说明文本只供 UI 展示"识别结果"，不影响检索
    本身是否成功——即使翻译完全不可用，仍然返回可用的检索结果。
    """

    structured, note = translate_nl_query(query)
    if structured is None:
        return search_by_text(query, top_k=top_k), None, note
    return search_by_structured_query(structured, top_k=top_k), structured, note


__all__ = [
    "StructuredQuery",
    "translate_nl_query",
    "search_by_structured_query",
    "search_by_natural_language",
    "known_family_codes",
]
