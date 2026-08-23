"""LLM 结果重排与追问（工业化计划 N4）。

不重造检索：候选集合仍由现有引擎（``hybrid_retrieve`` 及其上层 ``search_by_text``/
``search_by_natural_language``）产生，LLM 只在这份真实候选内部重新排序、给出
理由，禁止引入候选之外的 part_id——防止"重排"变成"编造新证据"。信息不足以
自信排序时（比如候选之间靠尺寸/材料区分，而查询没提供）追问而不瞎猜，
这与 N1 的"结构化输出约束 + 优雅降级"是同一套已验证过的设计原则。

降级路径与 ``generate_rag_explanation``/``translate_nl_query`` 一致：没有
DeepSeek Key、超时、解析失败或候选为空，一律退回原始检索顺序，不抛异常，
检索能力不因为重排层不可用而下降。
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

from dotenv import load_dotenv
from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field

from machining_unified.config.paths import PROJECT_ROOT
from machining_unified.dto import HybridHit

logger = logging.getLogger(__name__)


class _RerankedItemSchema(BaseModel):
    part_id: str = Field(description="必须是给定候选列表里出现过的 part_id，禁止编造")
    reason: str = Field(description="这个零件为什么排在这个位置的一句话理由，只依据提供的候选信息作答，不编造未提供的事实")


class _RerankResponseSchema(BaseModel):
    needs_clarification: bool = Field(
        description="候选之间的关键区分信息（如尺寸、材料）查询里没有提供、导致无法给出有把握的排序时为 true"
    )
    clarification_question: str | None = Field(
        default=None, description="needs_clarification 为 true 时，向用户提出的一个具体澄清问题；否则为 null"
    )
    ranked: list[_RerankedItemSchema] = Field(
        default_factory=list,
        description="needs_clarification 为 false 时按新顺序给出候选，只能引用输入里出现过的 part_id",
    )


@dataclass(frozen=True)
class RerankedHit:
    """重排后的一条结果：真实候选 + LLM 给出的理由。"""

    part_id: str
    reason: str
    hit: HybridHit


@dataclass(frozen=True)
class RerankResult:
    needs_clarification: bool
    clarification_question: str | None = None
    ranked: tuple[RerankedHit, ...] = ()
    # None 表示重排真的由 LLM 完成；非 None 时说明退化原因，UI 应该提示
    # "以下是原始检索顺序，重排未生效"，不能悄悄把降级结果冒充成真实重排。
    degraded_reason: str | None = None


def _candidates_to_text(hits: tuple[HybridHit, ...]) -> str:
    lines = []
    for index, hit in enumerate(hits, start=1):
        evidence = "、".join(hit.evidence) or "无"
        functions = "、".join(hit.functions) or "未知"
        lines.append(
            f"{index}. part_id={hit.part_id}；族={hit.family_label}；"
            f"混合相关度={hit.score:.3f}；证据维度={evidence}；功能候选={functions}"
        )
    return "\n".join(lines)


def _invoke_rerank_llm(query: str, candidates_text: str, api_key: str) -> _RerankResponseSchema:
    """实际发起 DeepSeek function-calling 调用。单独成函数，便于测试直接打桩
    （与 nl_search._invoke_llm_translation 同一个理由，不深入 mock LangChain 内部）。"""

    model = ChatOpenAI(
        model=os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
        api_key=api_key,
        base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        temperature=0,
        timeout=15.0,
        max_retries=1,
    ).with_structured_output(_RerankResponseSchema, method="function_calling")

    prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "你是机械零件检索的重排助手。只能对下面给出的候选零件重新排序并给出理由，"
                "禁止引入候选列表之外的 part_id，禁止编造候选信息里没有出现的事实"
                "（材料、尺寸、用途等）。如果候选之间的关键区分信息查询里没有提供、"
                "导致你没有把握给出排序，把 needs_clarification 设为 true 并提出一个"
                "具体、可回答的问题，不要在信息不足时强行排序或瞎猜。",
            ),
            ("human", "用户查询：{query}\n\n候选零件（已按检索引擎给出的顺序排列，附带真实分数与证据）：\n{candidates}"),
        ]
    )
    return (prompt | model).invoke({"query": query, "candidates": candidates_text})


def _identity_rerank(hits: tuple[HybridHit, ...]) -> tuple[RerankedHit, ...]:
    return tuple(RerankedHit(part_id=hit.part_id, reason="", hit=hit) for hit in hits)


def rerank_with_llm(query: str, hits: tuple[HybridHit, ...]) -> RerankResult:
    """对已有的真实候选做 LLM 重排，或在信息不足时返回追问。

    调用方负责把候选池截到合适规模（如 Top-20）再传进来——本函数不做候选
    截断，只做排序/追问判断。
    """

    if not hits:
        return RerankResult(needs_clarification=False, ranked=(), degraded_reason="没有候选可供重排")

    load_dotenv(PROJECT_ROOT / ".env")
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        return RerankResult(needs_clarification=False, ranked=_identity_rerank(hits), degraded_reason="未配置 DeepSeek Key，展示原始检索顺序")
    if not query.strip():
        return RerankResult(needs_clarification=False, ranked=_identity_rerank(hits), degraded_reason="查询为空，展示原始检索顺序")

    try:
        parsed = _invoke_rerank_llm(query, _candidates_to_text(hits), api_key)
    except Exception as error:  # noqa: BLE001 - 外部服务边界，失败模式不可枚举（同 generate_rag_explanation）
        logger.exception("LLM 重排失败，已降级为原始检索顺序", extra={"query_length": len(query), "candidate_count": len(hits)})
        return RerankResult(needs_clarification=False, ranked=_identity_rerank(hits), degraded_reason=f"LLM 重排失败（{error}），展示原始检索顺序")

    if parsed.needs_clarification:
        question = (parsed.clarification_question or "").strip()
        if not question:
            # LLM 说需要澄清却没给出具体问题——这种半成品输出不能扔给用户一个
            # 空追问框，只能当作重排失败处理，退回原始顺序。
            return RerankResult(needs_clarification=False, ranked=_identity_rerank(hits), degraded_reason="LLM 请求澄清但未给出具体问题，展示原始检索顺序")
        return RerankResult(needs_clarification=True, clarification_question=question)

    by_id = {hit.part_id: hit for hit in hits}
    ranked: list[RerankedHit] = []
    seen: set[str] = set()
    for item in parsed.ranked:
        original = by_id.get(item.part_id)
        if original is None or item.part_id in seen:
            # 防幻觉兜底：LLM 引用了候选之外的 part_id，或重复引用同一个——
            # 丢弃这一条，不让它进最终结果，也不让同一张卡片显示两次。
            continue
        seen.add(item.part_id)
        ranked.append(RerankedHit(part_id=item.part_id, reason=item.reason, hit=original))
    # 没被 LLM 提到的候选按原始相对顺序追加在后面：重排的目的是调整名次，
    # 不能让一个真实候选因为被 LLM 漏掉就从结果里彻底消失。
    for hit in hits:
        if hit.part_id not in seen:
            ranked.append(RerankedHit(part_id=hit.part_id, reason="（未获得 LLM 排序理由，按原始检索顺序保留）", hit=hit))

    if not ranked:
        return RerankResult(needs_clarification=False, ranked=_identity_rerank(hits), degraded_reason="LLM 重排结果为空，展示原始检索顺序")
    return RerankResult(needs_clarification=False, ranked=tuple(ranked))


__all__ = ["RerankedHit", "RerankResult", "rerank_with_llm"]
