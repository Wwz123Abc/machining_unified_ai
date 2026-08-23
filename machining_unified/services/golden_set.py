"""自然语言/文字检索的黄金集回放骨架（工业化计划 Q5）。

**这是一把尺子，不是一份黄金集。** 真实的人工标注数据由 Q1/N5 提供（需要
懂业务的工程师，本模块不能替代那个判断）；这里只负责"标注一旦到位，
立刻能跑出可信、可分层的准确率数字"，骨架与标注解耦——文件不存在或为空
都必须能正常运行（返回空报告），不能因为还没有标注数据就报错。

对每条查询跑三个检索分支，覆盖现有引擎里所有"文字进、零件出"的路径：

- ``hybrid``：``search_by_text`` 的工程混合排序（BM25 + 向量 + 知识图谱）；
- ``semantic``：同一次 ``search_by_text`` 调用里的 BGE 语义候选
  （与 ``hybrid`` 复用同一次调用，不重复检索）；
- ``nl``：``search_by_natural_language`` 的结构化通道——无论 DeepSeek 翻译
  成功与否都会返回一个排序结果（翻译失败时内部退化为 ``search_by_text``，
  这本身也是要被这把尺子量出来的真实行为，不特殊处理）。

STEP 语义分支（几何 QUERY 走 ``search_by_step``）不在这里量，因为黄金集的
``query`` 字段是自然语言文本、不是 STEP 文件——那条分支的准确率已经由
``tests/test_retrieval_gates.py`` 的 R1/质量层用真实 STEP 文件单独量过。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

QUERY_TYPES = ("part_id", "material", "category", "shape", "function")


class GoldenQuery(BaseModel):
    """一条标注：查询文本 + 期望命中的零件 + 查询类型 + 可选负例。"""

    query: str
    expected_part_ids: list[str] = Field(min_length=1)
    query_type: Literal["part_id", "material", "category", "shape", "function"]
    # 负例：明确不应该被当作正确答案返回的零件（比如容易和期望零件混淆的
    # 近似件）。不参与 Recall/MRR 计算，只用于诊断"是否命中了不该命中的"——
    # 这是调参方向的关键：Recall 低说明召回不够，负例命中高说明排序/过滤
    # 出了问题，两者需要的修法不一样，混在一个数字里会让人往错误方向调参。
    negative_part_ids: list[str] = Field(default_factory=list)


class GoldenSet(BaseModel):
    queries: list[GoldenQuery] = Field(default_factory=list)


def load_golden_set(path: Path) -> tuple[GoldenSet, str | None]:
    """加载黄金集；文件不存在返回空集（这是正常状态，不是错误）。

    返回 ``(golden_set, error)``：``error`` 非空表示文件存在但内容不合法
    （schema 校验失败），此时 ``golden_set`` 是空集，调用方应该展示这条
    错误而不是假装一切正常地跑出一份空报告。
    """

    if not path.is_file():
        return GoldenSet(queries=[]), None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        return GoldenSet(queries=[]), f"{path} 不是合法 JSON：{error}"
    try:
        return GoldenSet.model_validate(payload), None
    except ValidationError as error:
        return GoldenSet(queries=[]), f"{path} 不满足黄金集 schema：{error}"


def _reciprocal_rank(ranked_ids: list[str], expected: set[str]) -> float:
    for index, part_id in enumerate(ranked_ids, start=1):
        if part_id in expected:
            return 1.0 / index
    return 0.0


def _recall_at_k(ranked_ids: list[str], expected: set[str]) -> float:
    if not expected:
        return 0.0
    hit = len(set(ranked_ids) & expected)
    return hit / len(expected)


def _negative_hit(ranked_ids: list[str], negatives: set[str]) -> bool:
    return bool(negatives) and bool(set(ranked_ids) & negatives)


def _score_branch(ranked_ids: list[str], query: GoldenQuery) -> dict[str, Any]:
    expected = set(query.expected_part_ids)
    negatives = set(query.negative_part_ids)
    return {
        "recall": _recall_at_k(ranked_ids, expected),
        "reciprocal_rank": _reciprocal_rank(ranked_ids, expected),
        "negative_hit": _negative_hit(ranked_ids, negatives),
    }


def _aggregate(per_query: list[dict[str, Any]]) -> dict[str, float]:
    if not per_query:
        return {"recall_at_k": 0.0, "mrr": 0.0, "negative_hit_rate": 0.0, "query_count": 0}
    return {
        "recall_at_k": round(sum(item["recall"] for item in per_query) / len(per_query), 4),
        "mrr": round(sum(item["reciprocal_rank"] for item in per_query) / len(per_query), 4),
        "negative_hit_rate": round(sum(1 for item in per_query if item["negative_hit"]) / len(per_query), 4),
        "query_count": len(per_query),
    }


def replay_golden_set(
    golden: GoldenSet,
    top_k: int = 10,
    *,
    include_nl_branch: bool = True,
) -> dict[str, Any]:
    """跑三个检索分支，返回整体 + 按查询类型分层的 Recall@K / MRR 报告。

    ``include_nl_branch=False``：NL 分支每条查询都要真实调用 DeepSeek，
    黄金集跑到 200+ 条时是可观的网络开销和延迟——大规模回放时可以先关掉，
    只看 hybrid/semantic 两条不依赖外部服务的分支，需要时再单独跑 NL 分支。
    """

    # 延迟导入：避免这个纯逻辑模块在被 golden_set schema 校验等场景单独
    # 使用时，被迫拉起 BGE/Chroma 等重量级依赖。
    from machining_unified.services.model_search import search_by_text
    from machining_unified.services.nl_search import search_by_natural_language

    branch_names = ["hybrid", "semantic"] + (["nl"] if include_nl_branch else [])
    per_query_by_branch: dict[str, list[dict[str, Any]]] = {name: [] for name in branch_names}
    per_type_by_branch: dict[str, dict[str, list[dict[str, Any]]]] = {
        name: {query_type: [] for query_type in QUERY_TYPES} for name in branch_names
    }
    skipped: list[str] = []

    for query in golden.queries:
        try:
            text_result = search_by_text(query.query, top_k=top_k)
        except Exception as error:  # noqa: BLE001 - 回放工具边界：单条查询失败不能中断整份报告
            skipped.append(f"{query.query!r}: {error}")
            continue

        hybrid_score = _score_branch([hit.part_id for hit in text_result.hybrid], query)
        semantic_score = _score_branch([hit.part_id for hit in text_result.semantic], query)
        per_query_by_branch["hybrid"].append(hybrid_score)
        per_query_by_branch["semantic"].append(semantic_score)
        per_type_by_branch["hybrid"][query.query_type].append(hybrid_score)
        per_type_by_branch["semantic"][query.query_type].append(semantic_score)

        if include_nl_branch:
            try:
                nl_result, _structured, _note = search_by_natural_language(query.query, top_k=top_k)
                nl_score = _score_branch([hit.part_id for hit in nl_result.hybrid], query)
            except Exception as error:  # noqa: BLE001 - 同上，NL 分支失败不该拖垮其余分支的报告
                nl_score = _score_branch([], query)
                skipped.append(f"{query.query!r} (NL 分支): {error}")
            per_query_by_branch["nl"].append(nl_score)
            per_type_by_branch["nl"][query.query_type].append(nl_score)

    return {
        "top_k": top_k,
        "query_count": len(golden.queries),
        "skipped": skipped,
        "overall": {name: _aggregate(per_query_by_branch[name]) for name in branch_names},
        "by_query_type": {
            name: {
                query_type: _aggregate(scores)
                for query_type, scores in per_type_by_branch[name].items()
                if scores
            }
            for name in branch_names
        },
    }


__all__ = ["GoldenQuery", "GoldenSet", "QUERY_TYPES", "load_golden_set", "replay_golden_set"]
