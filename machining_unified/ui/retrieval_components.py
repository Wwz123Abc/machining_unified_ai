"""统一工作台的模型检索结果展示组件。

本层只消费 ``machining_unified.dto`` 中的类型化结果，不再按字符串键取值：
字段改名会在这里直接变成 AttributeError，而不是页面上悄悄少一块内容。
"""

from __future__ import annotations

from typing import Any, Sequence

import streamlit as st

from machining_unified.cad.viewer import render_step_file, render_step_payload
from machining_unified.config.paths import PROJECT_ROOT
from machining_unified.dto import (
    GeometryHit,
    HybridHit,
    VisualHit,
)
from machining_unified.knowledge.engineering import ensure_knowledge_graph_ready, expand_part_relations


# 结果卡片排成两列。
# 预览高度不能一味压小：半宽卡片约 520px 宽，高度取 190 时宽高比达 2.75:1，
# 而机械零件多为方正外形，按高度约束缩放后左右必然大片留白。
# 取 300 让画布接近 1.7:1，模型随之整体变大、空白显著减少。
RESULT_COLUMNS = 2
GRID_PREVIEW_HEIGHT = 300
# 画布在卡片内收窄居中。模型尺寸由高度约束决定，收窄不改变它，
# 只是把原本落在画布内部的左右留白挪到卡片边距，观感更紧凑。
PREVIEW_WIDTH_RATIO = 0.7


def _preview_slot(width_ratio: float = PREVIEW_WIDTH_RATIO):
    """返回卡片内居中收窄的预览容器。

    gap=None 是必要的：默认的列间距会额外吃掉宽度，
    使实际画布比设定比例更窄。
    """

    side = max((1 - width_ratio) / 2, 1e-6)
    return st.columns([side, width_ratio, side], gap=None)[1]


def _grid(items: Sequence[Any], columns: int = RESULT_COLUMNS):
    """按固定列数分行铺开结果，逐个产出（列容器, 条目, 从 1 开始的序号）。

    条目数为奇数时最后一行只填左列，右列留空——不做补位，
    否则会出现一个没有内容却带边框的空卡片。
    """

    for row_start in range(0, len(items), columns):
        row = items[row_start : row_start + columns]
        cells = st.columns(columns, gap="medium")
        for offset, (cell, item) in enumerate(zip(cells, row)):
            yield cell, item, row_start + offset + 1


def render_graph_relations(part_id: str) -> None:
    """展示该零件在知识图谱中的直接邻域。

    导入的 BOM/工程图关系是事实，类别、功能和圆柱接口是几何规则候选，
    两者必须分开呈现，不能让候选看起来像已确认的装配关系。
    """

    if not ensure_knowledge_graph_ready():
        # 冷缓存构图约 55~90 秒，不能让点开这张卡片的用户在这里干等；
        # 后台线程已经在预热，下次重跑（刷新页面、切换查询）就会命中磁盘缓存。
        st.caption("知识图谱正在后台构建（首次访问或目录刚更新），完成后刷新页面可见关联关系。")
        return

    relations = expand_part_relations(str(part_id))
    if not relations["facts"] and not relations["candidates"]:
        return
    with st.expander("知识图谱关联", icon=":material/hub:"):
        if relations["facts"]:
            st.caption("导入资料事实（装配 BOM / 工程图）")
            for item in relations["facts"]:
                st.write(f"• {item['relation']}：{item['node']}")
        if relations["candidates"]:
            st.caption("几何规则候选（需人工确认）")
            for item in relations["candidates"]:
                st.write(f"• {item['relation']}：{item['node']}")


def render_geometry_results(
    items: Sequence[GeometryHit],
    query_mesh: dict[str, Any] | None = None,
) -> None:
    """展示可解释的结构化几何相似结果。

    传入 ``query_mesh`` 时，查询模型作为首个卡片与候选同行、同尺寸展示——
    比对形状时视线不必在整宽预览与半宽候选之间来回换算大小。独立于
    ``render_step_results``：数据状态面板"以此零件发起检索"只想要一块
    简单结果区（不带身份区、不带查询卡片），复用这里而不是拆解合并函数。
    """

    st.markdown("#### 结构化几何相似结果")
    if not items:
        st.warning("CAD 目录中没有可比较的模型。", icon=":material/search_off:")
    # None 占位代表查询模型卡片，其余为候选命中；两者同走一个网格才能保证尺寸一致。
    cards: list[GeometryHit | None] = ([None] if query_mesh is not None else []) + list(items)
    if not cards:
        return
    rank = 0
    for cell, card, _ in _grid(cards):
        with cell, st.container(border=True):
            if card is None:
                st.write("**查询模型** · 本次检索的输入")
                st.caption("下方候选均与它比较；相似度基于真实网格的归一化几何轮廓距离，不是向量相似度。")
                with _preview_slot():
                    render_step_payload(query_mesh, key="query-step-model", height=GRID_PREVIEW_HEIGHT)
                continue
            rank += 1
            st.write(f"**{rank}. {card.part_id}** · 几何相似度 **{card.score:.3f}**")
            st.caption(f"资料组：{card.model_group_id} ｜来源：`{card.source_file or card.file_name}`")
            metadata_parts = []
            if card.volume_mm3 is not None:
                metadata_parts.append(f"体积 ≈ {card.volume_mm3 / 1000:.1f} cm³")
            if card.updated_at:
                metadata_parts.append(f"更新于 {card.updated_at[:10]}")
            if metadata_parts:
                st.caption(" ｜".join(metadata_parts))
            if card.source_file:
                with _preview_slot():
                    render_step_file(
                        (PROJECT_ROOT / card.source_file).resolve(),
                        key=f"geometry-result-{rank}-{card.part_id}",
                        height=GRID_PREVIEW_HEIGHT,
                    )
            st.write("相似依据：" + ("；".join(card.reasons) or "可比较字段有限"))
            render_graph_relations(card.part_id)


def render_step_results(
    identical_items: Sequence[GeometryHit],
    geometry_items: Sequence[GeometryHit],
    query_mesh: dict[str, Any] | None,
) -> None:
    """展示 STEP 检索主工作台的完整结果网格：查询模型→身份区→相似区顺次铺开。

    与旧版"身份区一个独立网格、相似区另起一个网格（查询模型是它的首卡）"
    不同——旧版在身份区非空时会让查询模型的相邻格显示相似区第一条，
    观感上查询模型不再和"检索出来的相同模型"同行。这里改成三类卡片
    （查询模型、几何一致、几何相似）共用同一个两列网格顺序铺开：
    查询模型固定占第一格，身份区候选紧随其后（通常第一行第二格就是
    "相同模型"），身份区用完接着铺相似区，不再各自起新网格。
    证据类型不会因为同网格而混淆——每张卡片仍标注自己是"指纹全等"还是
    "几何相似度 X.XXX"，读者始终能看出这条候选的证据类别，不是伪造的
    统一排序。
    """

    st.markdown("#### 检索结果")
    if not identical_items and not geometry_items:
        st.warning("CAD 目录中没有可比较的模型。", icon=":material/search_off:")
        return
    if not identical_items:
        st.caption("未发现与查询指纹全等的模型，以下为按几何相似度排序的候选。")

    cards: list[tuple[str, GeometryHit | None]] = [("query", None)]
    cards += [("identical", item) for item in identical_items]
    cards += [("similar", item) for item in geometry_items]

    identical_rank = 0
    similar_rank = 0
    for cell, (kind, card), _ in _grid(cards):
        with cell, st.container(border=True):
            if kind == "query":
                st.write("**查询模型** · 本次检索的输入")
                st.caption("下方候选均与它比较：几何一致=指纹全等，几何相似=基于真实网格的归一化几何轮廓距离，不是向量相似度。")
                if query_mesh is not None:
                    with _preview_slot():
                        render_step_payload(query_mesh, key="query-step-model", height=GRID_PREVIEW_HEIGHT)
                continue
            if kind == "identical":
                identical_rank += 1
                assert card is not None
                st.write(f"**{identical_rank}. {card.part_id}** · 指纹全等")
                st.caption(f"资料组：{card.model_group_id} ｜来源：`{card.source_file or card.file_name}`")
                if card.volume_mm3 is not None:
                    st.caption(f"体积 ≈ {card.volume_mm3 / 1000:.1f} cm³")
                if card.source_file:
                    with _preview_slot():
                        render_step_file(
                            (PROJECT_ROOT / card.source_file).resolve(),
                            key=f"identical-result-{identical_rank}-{card.part_id}",
                            height=GRID_PREVIEW_HEIGHT,
                        )
                st.write("身份依据：" + ("；".join(card.reasons) or "指纹全等"))
                continue
            similar_rank += 1
            assert card is not None
            st.write(f"**{similar_rank}. {card.part_id}** · 几何相似度 **{card.score:.3f}**")
            st.caption(f"资料组：{card.model_group_id} ｜来源：`{card.source_file or card.file_name}`")
            metadata_parts = []
            if card.volume_mm3 is not None:
                metadata_parts.append(f"体积 ≈ {card.volume_mm3 / 1000:.1f} cm³")
            if card.updated_at:
                metadata_parts.append(f"更新于 {card.updated_at[:10]}")
            if metadata_parts:
                st.caption(" ｜".join(metadata_parts))
            if card.source_file:
                with _preview_slot():
                    render_step_file(
                        (PROJECT_ROOT / card.source_file).resolve(),
                        key=f"geometry-result-{similar_rank}-{card.part_id}",
                        height=GRID_PREVIEW_HEIGHT,
                    )
            st.write("相似依据：" + ("；".join(card.reasons) or "可比较字段有限"))
            render_graph_relations(card.part_id)


def render_image_results(items: Sequence[VisualHit]) -> None:
    """展示逐模型视觉检索结果。"""

    st.markdown("#### 视觉逐模型比对结果")
    if not items:
        st.warning("视觉检索没有返回模型。", icon=":material/search_off:")
        return
    for cell, hit, index in _grid(items):
        with cell, st.container(border=True):
            st.write(f"**{index}. {hit.part_id}** · 视觉相似度 **{hit.score:.3f}**")
            # 展示的正是参与比对的那张渲染图，而不是另行生成的示意图。
            with _preview_slot():
                st.image(hit.preview, width="stretch")
            st.caption(f"方式：{hit.method} ｜来源：`{hit.source_file}`")


def render_reranked_results(items: Sequence[Any], families: Sequence[str], degraded_reason: str | None) -> None:
    """展示 LLM 重排后的结果（工业化计划 N4）。

    ``items`` 是 ``services.rerank.RerankedHit`` 序列：真实候选（``.hit``，
    与 ``render_hybrid_results`` 同一种 ``HybridHit``，分数未被 LLM 篡改）
    附带 LLM 给出的排序理由（``.reason``）。``degraded_reason`` 非空时说明
    重排未真正生效（无 Key/调用失败/候选为空），此时展示的是原始检索顺序，
    必须明确提示，不能让用户误以为看到的是 LLM 重排结果。
    """

    st.markdown("#### LLM 重排结果")
    if families:
        st.caption("候选零件族路由：" + "、".join(families))
    if degraded_reason:
        st.caption(f"重排未生效：{degraded_reason}（以下为原始检索顺序）")
    if not items:
        st.warning("没有可展示的候选。", icon=":material/search_off:")
        return
    warning = next((item.hit.retrieval_warning for item in items if item.hit.retrieval_warning), None)
    if warning:
        st.warning(warning, icon=":material/warning:")
    for cell, item, index in _grid(items):
        hit = item.hit
        with cell, st.container(border=True):
            st.write(f"**{index}. {hit.part_id} · {hit.family_label}**")
            st.caption(
                f"混合相关度 {hit.score:.3f} ｜向量 {hit.vector_score:.3f} ｜"
                f"BM25 {hit.lexical_score:.3f} ｜族先验 {hit.family_prior:.3f}"
            )
            if item.reason:
                st.write(f"**为什么选它**：{item.reason}")
            st.write("证据维度：" + "、".join(hit.evidence))
            st.write("功能候选：" + "、".join(hit.functions))
            st.caption(f"来源：`{hit.source_file}`")


def render_hybrid_results(items: Sequence[HybridHit], families: Sequence[str]) -> None:
    """展示 BGE、BM25 与工程类别知识融合后的文字检索结果。"""

    st.markdown("#### 工程混合排序结果")
    if families:
        st.caption("候选零件族路由：" + "、".join(families))
    if not items:
        st.warning("工程混合检索没有返回模型。", icon=":material/search_off:")
        return
    warning = next((hit.retrieval_warning for hit in items if hit.retrieval_warning), None)
    if warning:
        st.warning(warning, icon=":material/warning:")
    for cell, hit, index in _grid(items):
        with cell, st.container(border=True):
            st.write(f"**{index}. {hit.part_id} · {hit.family_label}**")
            st.caption(
                f"混合相关度 {hit.score:.3f} ｜向量 {hit.vector_score:.3f} ｜"
                f"BM25 {hit.lexical_score:.3f} ｜族先验 {hit.family_prior:.3f}"
            )
            st.write("证据维度：" + "、".join(hit.evidence))
            st.write("功能候选：" + "、".join(hit.functions))
            st.caption(f"来源：`{hit.source_file}`")
