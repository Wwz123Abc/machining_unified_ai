"""统一模型检索的业务编排；不包含 Streamlit 页面代码。

各检索模块内部返回自己的字典表示，本层负责在跨出服务边界前
包装成 ``machining_unified.dto`` 中的类型化结果，供页面层按属性消费。
"""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any

from machining_unified.cad.extraction import (
    describe_step_format,
    extract_step_features,
    looks_like_part21_step,
)
from machining_unified.cad.retrieval import (
    load_cad_catalog,
    retrieve_similar_cad_by_shape,
    retrieve_verified_identical_cad,
    score_cad_similarity,
)
from machining_unified.cad.visual import retrieve_by_image
from machining_unified.dto import (
    GeometryHit,
    HybridHit,
    ImageSearchResult,
    SemanticHit,
    StepSearchResult,
    TextSearchResult,
    VisualHit,
)
from machining_unified.config.retrieval_params import get_retrieval_params
from machining_unified.knowledge.engineering import FAMILY_LABELS, hierarchical_retrieve
from machining_unified.retrieval.cad_rag import retrieve_cad_rag, retrieve_cad_rag_by_text


def save_step_upload(uploaded_file: Any) -> Path:
    """把上传 STEP 保存到并发安全的临时文件，并校验扩展名与文件内容。

    只看扩展名不够：实践中常见把二进制 CAD 文件改成 .step 后缀的情况，
    此时底层解析器只会返回 IFSelect_RetFail 这种无从下手的状态码。
    在入口处按 ISO-10303-21 标记判定，才能给出用户可据以行动的提示。
    """

    suffix = Path(uploaded_file.name).suffix.lower()
    if suffix not in {".step", ".stp"}:
        raise ValueError("仅支持 .step 或 .stp 文件")
    payload = uploaded_file.getvalue()
    if not looks_like_part21_step(payload):
        raise ValueError(
            f"该文件不是 ISO-10303-21 文本 STEP（{describe_step_format(payload)}）。"
            "扩展名虽为 .step，但内容是其他格式，请用 CAD 软件重新导出为 STEP AP203/AP214/AP242。"
        )
    source_stem = re.sub(r"[^0-9A-Za-z_-]+", "_", Path(uploaded_file.name).stem)[:48] or "step_query"
    handle, name = tempfile.mkstemp(prefix=f"{source_stem}_", suffix=suffix)
    os.close(handle)
    path = Path(name)
    path.write_bytes(uploaded_file.getvalue())
    return path


def _geometry_hits(items: list[dict[str, Any]]) -> tuple[GeometryHit, ...]:
    return tuple(
        GeometryHit(
            part_id=str(item["part_id"]),
            score=float(item["score"]),
            reasons=tuple(item.get("reasons", ())),
            file_name=str(item.get("file_name") or ""),
            source_file=str(item.get("source_file") or ""),
            model_group_id=str(item.get("model_group_id") or item["part_id"]),
            model_group_type=str(item.get("model_group_type") or "单模型"),
            component_count=int(item.get("component_count") or 1),
            search_text=str(item.get("search_text") or ""),
            volume_mm3=item.get("volume_mm3"),
            updated_at=item.get("updated_at"),
        )
        for item in items
    )


def _semantic_hits(items: list[dict[str, Any]]) -> tuple[SemanticHit, ...]:
    return tuple(
        SemanticHit(
            part_id=str(item["document"].metadata.get("part_id", "")),
            score=float(item["score"]),
            source_file=str(item["document"].metadata.get("source_file", "")),
            document=item["document"],
        )
        for item in items
    )


def _visual_hits(items: list[dict[str, Any]]) -> tuple[VisualHit, ...]:
    return tuple(
        VisualHit(
            part_id=str(item["record"]["part_id"]),
            score=float(item["score"]),
            source_file=str(item["record"].get("source_file") or ""),
            method=str(item["method"]),
            preview=item["preview"],
        )
        for item in items
    )


def _hybrid_hits(items: list[dict[str, Any]]) -> tuple[HybridHit, ...]:
    return tuple(
        HybridHit(
            part_id=str(item["record"]["part_id"]),
            family_label=str(item["profile"]["name"]),
            score=float(item["score"]),
            vector_score=float(item["vector_score"]),
            lexical_score=float(item["lexical_score"]),
            ensemble_score=float(item["ensemble_score"]),
            graph_score=float(item["graph_score"]),
            evidence=tuple(item.get("evidence", ())),
            functions=tuple(item["profile"].get("functions", ())),
            source_file=str(item["record"].get("source_file") or ""),
            retrieval_warning=item.get("retrieval_warning"),
        )
        for item in items
    )


# 语义召回作候选集时的放大倍数。实测本库语义分几乎无区分度，
# 只取 top_k 会让真正相关的模型落在候选之外，重排也就无从纠正。
SEMANTIC_CANDIDATE_FACTOR = 3

# 身份检索（I1）的候选上限：宽松固定值，不跟随用户的 top_k 滑块——
# 指纹全等组天然很小（全库实测最大 4~5 件一组），用一个远大于任何真实
# 组规模的上限，保证"指纹全等的都召回"不会被用户调小返回数量误伤。
IDENTITY_TOP_K = 50

# 断崖截断阈值：排名 i 的分数低于榜首这个比例时视为"跟不上"，自动截断。
# 三个展示分支（几何/混合/视觉）共用同一条规则——它们各自的分数序列已经带着
# 自己的分布信息，不需要为每个分支单独标定一个绝对阈值：绝对阈值在分支间
# 没有统一含义（几何是代码加权分、混合是 BM25+向量+图谱融合分、视觉是另一
# 空间的相似度），也会随索引重建或权重配置整体漂移。这里只看"相对榜首掉了
# 多少"，随数据自动重新标定。比例本身是查询期外置配置
# （``data/config/retrieval_params.json`` 的 ``result_display.cliff_ratio``），
# 不再是源码常量——运营调整不需要改代码重新部署。


def _cliff_truncate(items: tuple[Any, ...]) -> tuple[Any, ...]:
    """在按分数降序排列的结果里找第一个低于榜首这个比例的位置，就地截断。

    ``top_k`` 仍然是硬上限——调用方已经按 top_k 取到这里，这一步只会让返回
    数量变得更少，不会更多，也不会重新排序。分数全部打平（例如多个候选并列
    最高分）时不会误截断：并列分数不低于榜首的比例，天然会全部保留。
    """
    if not items:
        return items
    top_score = float(items[0].score)
    if top_score <= 0:
        # 没有一条真正打上分（例如没有可比较字段），阈值判断没有意义，
        # 原样返回交给上层处理，不要在这里制造一个"全部截空"的假象。
        return items
    cutoff = top_score * get_retrieval_params().result_display.cliff_ratio
    kept: list[Any] = []
    for item in items:
        if float(item.score) < cutoff:
            break
        kept.append(item)
    return tuple(kept)


def _rerank_semantic_by_geometry(
    query: dict[str, Any], hits: tuple[SemanticHit, ...], top_k: int
) -> tuple[SemanticHit, ...]:
    """用可解释几何加权分重排语义候选。

    语义分负责"捞得到"，几何分负责"排得准"——这是刻意的分工：
    实测 BGE 在本库上把全部候选压在 0.952~0.971 的窄带内，名次基本由噪声决定；
    而几何分是代码计算的可解释加权分，含义明确且可给出依据。
    两个分数都会保留并展示，不用一种证据的数值冒充另一种证据的排序。
    """

    catalog = {str(record["part_id"]): record for record in load_cad_catalog()}
    reranked: list[SemanticHit] = []
    for hit in hits:
        candidate = catalog.get(hit.part_id)
        if candidate is None:
            # 目录里已不存在的记录无法几何比较，保留原样并排在有分者之后。
            reranked.append(hit)
            continue
        score, reasons = score_cad_similarity(query, candidate)
        reranked.append(replace(hit, rerank_score=score, rerank_reasons=tuple(reasons)))
    reranked.sort(key=lambda item: (item.rerank_score is not None, item.rerank_score or 0.0), reverse=True)
    return tuple(reranked[:top_k])


def search_by_step(path: Path, top_k: int) -> StepSearchResult:
    """并行保留严格几何与 BGE 语义结果，不混成伪统一分数。

    ``top_k`` 是几何结果的硬上限，不是目标值：断崖截断会按几何分自动去掉
    "跟不上榜首"的尾部，实际返回数可能少于 ``top_k``。语义结果不展示给用户
    （仅供 STEP 差异说明内部消费），不做截断。
    """

    query = extract_step_features(path, part_id="QUERY", use_filename_hint=False)
    semantic = _semantic_hits(retrieve_cad_rag(query, top_k=top_k * SEMANTIC_CANDIDATE_FACTOR))
    # 身份检索（I1）：先找强指纹全等的候选——不是"分数很高的相似"，是"指纹
    # 全等"，两者语义不同，不能混进同一个加权相似列表。IDENTITY_TOP_K 用
    # 一个宽松的固定上限而不是跟随用户的 top_k 滑块：指纹全等组天然很小
    # （全库实测最大 4~5 件一组），不应该因为用户把"返回数量上限"调小
    # 就把本该全部召回的孪生件砍掉——那正是 I1 验收要求的"27 组冲突
    # 62/62 全部出现"，用 top_k 限制会直接违反这条验收标准。
    # 身份检索（I1 L0 + I2 L1）：L0 指纹全等只是候选身份，`retrieve_verified_
    # identical_cad` 在此基础上逐个做归一化几何验证（真正的三角网格比较，
    # 不是标量指纹）。验证通过的留在 identity 区（"验证通过"）；未通过的
    # 不丢弃、也不硬留在 identity 区，交还给下面的相似度计算——它们指纹
    # 全等，`score_cad_similarity` 大概率会给出很高的真实相似分，这正是
    # I2 要求的"未通过（降级为 similarity）"：降级不是排除，是换一种诚实
    # 的证据类型展示。
    identical_items = retrieve_verified_identical_cad(query, top_k=IDENTITY_TOP_K)
    identical_ids = {str(item["part_id"]) for item in identical_items}
    # 加权相似分区排除掉已经在身份分区出现的候选，避免同一条记录在两个
    # 分区里重复展示、让用户不知道该信哪个分数（"证据分层"的既有原则）；
    # L0 命中但 L1 未通过的候选不在排除名单里，会正常参与相似度计算。
    # 相似度分区用真实几何距离精排（不是 score_cad_similarity 的粗特征
    # 分）——用户实测发现粗特征分能把拓扑完全不同的两个零件打到 0.96，
    # 见 retrieve_similar_cad_by_shape 的详细说明。
    similarity_candidates = retrieve_similar_cad_by_shape(query, top_k=top_k, exclude_part_ids=identical_ids)
    return StepSearchResult(
        query=query,
        identical=_geometry_hits(identical_items),
        geometry=_cliff_truncate(_geometry_hits(similarity_candidates[:top_k])),
        semantic=_rerank_semantic_by_geometry(query, semantic, top_k),
    )


def search_by_text(question: str, top_k: int) -> TextSearchResult:
    """执行中文向量召回与 BM25/知识路由混排。

    ``top_k`` 是混合结果的硬上限，实际返回数由断崖截断决定，可能更少。
    图号精确命中的置顶结果不受影响——它们排在断崖判断的参照点（榜首）
    之前，天然通过截断。
    """

    hybrid, family_codes = hierarchical_retrieve(question, top_k=top_k)
    return TextSearchResult(
        semantic=_semantic_hits(retrieve_cad_rag_by_text(question, top_k=top_k)),
        hybrid=_cliff_truncate(_hybrid_hits(hybrid)),
        families=tuple(FAMILY_LABELS.get(code, code) for code in family_codes),
    )


def search_by_image(image: Any, catalog: list[dict[str, Any]], top_k: int) -> ImageSearchResult:
    """执行专用视觉排序。

    ``retrieve_by_image`` 内部会先用 CLIP 统一库粗召回候选、再只对候选精排——
    这一步对本层透明，本层只关心最终排序结果。``top_k`` 是硬上限，
    实际返回数由断崖截断决定。
    """

    return ImageSearchResult(visual=_cliff_truncate(_visual_hits(retrieve_by_image(image, catalog, top_k=top_k))))
