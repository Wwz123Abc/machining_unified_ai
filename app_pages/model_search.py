"""模型检索页面：STEP/文字/图片三种查询方式的统一工作台。

页面级设置（``st.set_page_config``）、全局 CSS 已在入口 ``app.py`` 里
处理一次，这里只写这一页自己的内容——与其它页面共用的部分不在本文件
重复。不再使用侧边栏：返回数量上限挪进主区一个折叠的"检索设置"里。
"""

from __future__ import annotations

import time
from pathlib import Path

import streamlit as st
from PIL import Image

from machining_unified.cad.retrieval import load_cad_catalog
from machining_unified.cad.viewer import step_mesh_payload
from machining_unified.config.logging_setup import configure_logging
from machining_unified.knowledge.engineering import ensure_knowledge_graph_ready
from machining_unified.observability.metrics import record_query
from machining_unified.retrieval.cad_rag import generate_rag_explanation
from machining_unified.services.model_search import save_step_upload, search_by_image, search_by_step, search_by_text
from machining_unified.services.nl_search import search_by_natural_language
from machining_unified.services.rerank import rerank_with_llm
from machining_unified.ui import components, retrieval_components

logger = configure_logging()


def initialize_state() -> None:
    """集中初始化跨重跑的会话状态。"""

    # 检索结果只在提交那一次重跑里产生。存入会话状态后，调整返回数量、
    # 切换查询方式等交互引发的重跑才不会把已有结果整块清空。
    st.session_state.setdefault("model_search", None)
    # LLM 重排（N4）判定信息不足时挂起的追问：原始查询 + 追问问题 +
    # 当时是否开着自然语言理解。跨重跑保留，直到用户补充信息或提交新查询。
    st.session_state.setdefault("nl_clarification", None)


def _run_text_search(query_text: str, nl_enabled: bool, rerank_enabled: bool, top_k: int) -> dict:
    """执行一次文字检索（可选自然语言翻译 + 可选 LLM 重排），返回要存进
    ``session_state.model_search`` 的字段。

    抽成函数是因为"追问补充信息后重新检索"要走一遍一模一样的逻辑——
    不能只在表单提交那一处写一份，否则两处容易在后续修改中悄悄分叉。
    """

    nl_structured = None
    nl_note = None
    reranked = None
    rerank_degraded_reason = None

    if rerank_enabled:
        # 重排需要比最终展示更宽的候选池，否则"重排"只是在已经被断崖
        # 截断到 top_k 的几条里面瞎排，起不到"从更大候选池里挑"的作用。
        wide_top_k = max(20, top_k)
        if nl_enabled:
            results, nl_structured, nl_note = search_by_natural_language(query_text, top_k=wide_top_k)
        else:
            results = search_by_text(query_text, top_k=wide_top_k)
        rerank_result = rerank_with_llm(query_text, results.hybrid)
        if rerank_result.needs_clarification:
            return {"clarification_pending": True, "clarification_question": rerank_result.clarification_question}
        reranked = rerank_result.ranked[:top_k]
        rerank_degraded_reason = rerank_result.degraded_reason
    else:
        if nl_enabled:
            results, nl_structured, nl_note = search_by_natural_language(query_text, top_k=top_k)
        else:
            results = search_by_text(query_text, top_k=top_k)

    return {
        "clarification_pending": False,
        "results": results,
        "nl_structured": nl_structured,
        "nl_note": nl_note,
        "reranked": reranked,
        "rerank_degraded_reason": rerank_degraded_reason,
    }


initialize_state()
catalog = load_cad_catalog()
# 尽早触发知识图谱磁盘缓存预热：给它比"用户点开第一张几何结果卡片"更长的
# 准备时间。冷缓存不阻塞——已就绪时是免费的只读探测，未就绪时后台线程接管。
ensure_knowledge_graph_ready()

with st.expander("检索设置", icon=":material/tune:"):
    top_k = st.slider(
        "返回数量上限",
        min_value=1,
        max_value=8,
        value=2,
        key="top_k",
        persist_state="session",
        help="实际返回数由分数断崖自动截断决定，可能少于这个上限；这里只设置硬顶。",
    )

submitted, query_mode, query_text, uploaded_file, progress_slot, nl_enabled, rerank_enabled = (
    components.render_model_search_workbench()
)
if submitted:
    if query_mode in {"STEP 模型", "零件图片"} and uploaded_file is None:
        st.error("请先上传查询文件。", icon=":material/upload_file:")
    elif query_mode == "文字描述" and not query_text.strip():
        st.error("请先输入零件描述。", icon=":material/input:")
    elif query_mode == "STEP 模型":
        # UI 是请求边界：这里刻意捕获 BaseException 之外的所有异常，
        # 避免一次查询失败让整页崩溃；代价由 logger.exception 记录完整堆栈补偿。
        query_path: Path | None = None
        started = time.perf_counter()
        try:
            with progress_slot.status("正在解析 STEP 并执行多路检索", expanded=True) as status:
                query_path = save_step_upload(uploaded_file)
                st.write(":material/view_in_ar: 提取 OCP/XCAF 几何事实")
                results = search_by_step(query_path, top_k=top_k)
                # 临时文件稍后删除，这里先把网格取出来随结果一起保存。
                # 三角化失败不能连累检索：几何提取本身有文本摘要降级路径，
                # 检索结果此时已经产生，仅仅是画不出预览而已。
                try:
                    query_mesh = step_mesh_payload(str(query_path.resolve()))
                except (OSError, ValueError, RuntimeError) as mesh_error:
                    query_mesh = None
                    mesh_warning = f"查询模型无法三维预览：{mesh_error}"
                    logger.warning(
                        "查询模型网格提取失败，检索结果不受影响",
                        extra={"file_name": getattr(uploaded_file, "name", None)},
                    )
                else:
                    mesh_warning = None
                # DeepSeek 说明是可选增强：它失败或超时不能连累已经算出的
                # 几何/语义检索结果——那些结果此时已经产生，不该被一起丢弃。
                try:
                    explanation = generate_rag_explanation(results.query, results.semantic)
                except Exception:  # noqa: BLE001 - 外部服务边界，失败模式不可枚举
                    explanation = None
                    logger.exception(
                        "STEP 差异说明生成失败，检索结果不受影响",
                        extra={"file_name": getattr(uploaded_file, "name", None)},
                    )
                status.update(label="STEP 模型检索完成", state="complete", expanded=False)
            st.session_state.model_search = {
                "mode": query_mode,
                "results": results,
                "query_mesh": query_mesh,
                "explanation": explanation,
                "mesh_warning": mesh_warning,
            }
            elapsed_seconds = time.perf_counter() - started
            record_query(query_mode, elapsed_seconds, success=True)
            logger.info(
                "STEP 检索完成",
                extra={
                    "query_mode": query_mode,
                    "file_name": getattr(uploaded_file, "name", None),
                    "top_k": top_k,
                    "geometry_hits": len(results.geometry),
                    "semantic_hits": len(results.semantic),
                    "triangle_count": query_mesh["triangle_count"] if query_mesh else None,
                    "geometry_confidence": results.query["features"].get("geometry_confidence"),
                    "elapsed_ms": round(elapsed_seconds * 1000, 1),
                },
            )
        except Exception as error:
            st.session_state.model_search = None
            record_query(query_mode, time.perf_counter() - started, success=False)
            logger.exception(
                "STEP 检索失败",
                extra={
                    "query_mode": query_mode,
                    "file_name": getattr(uploaded_file, "name", None),
                    "top_k": top_k,
                    "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            st.error(f"STEP 检索失败：{error}", icon=":material/error:")
        finally:
            # Windows 上文件可能仍被句柄占用；清理失败不应掩盖上面的真实错误。
            if query_path is not None:
                try:
                    query_path.unlink(missing_ok=True)
                except OSError:
                    logger.warning("查询临时文件清理失败", extra={"path": str(query_path)})

    elif query_mode == "文字描述":
        started = time.perf_counter()
        # 新查询开始，任何上一轮悬挂的追问都已经过时——不清掉的话，用户提交
        # 一个全新问题后，页面上还会挂着上一个问题的追问框，答非所问。
        st.session_state.nl_clarification = None
        try:
            with progress_slot.status("正在执行中文语义与工程混合检索", expanded=True) as status:
                if rerank_enabled:
                    status.update(label="正在执行检索与 LLM 重排")
                elif nl_enabled:
                    status.update(label="正在执行自然语言翻译与结构化检索")
                outcome = _run_text_search(query_text.strip(), nl_enabled, rerank_enabled, top_k)
                status.update(label="文字模型检索完成", state="complete", expanded=False)
            if outcome["clarification_pending"]:
                st.session_state.nl_clarification = {
                    "original_query": query_text.strip(),
                    "question": outcome["clarification_question"],
                    "nl_enabled": nl_enabled,
                }
                st.session_state.model_search = None
            else:
                st.session_state.model_search = {"mode": query_mode, **outcome}
            elapsed_seconds = time.perf_counter() - started
            record_query(query_mode, elapsed_seconds, success=True)
            logger.info(
                "文字检索完成",
                extra={
                    "query_mode": query_mode,
                    "query_length": len(query_text.strip()),
                    "top_k": top_k,
                    "nl_enabled": nl_enabled,
                    "rerank_enabled": rerank_enabled,
                    "clarification_pending": outcome["clarification_pending"],
                    "elapsed_ms": round(elapsed_seconds * 1000, 1),
                },
            )
        except Exception as error:  # noqa: BLE001 - UI 请求边界，同 STEP 分支说明
            st.session_state.model_search = None
            record_query(query_mode, time.perf_counter() - started, success=False)
            logger.exception(
                "文字检索失败",
                extra={
                    "query_mode": query_mode,
                    "query_length": len(query_text.strip()),
                    "top_k": top_k,
                    "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            st.error(f"文字模型检索失败：{error}", icon=":material/error:")

    else:
        started = time.perf_counter()
        try:
            image = Image.open(uploaded_file).convert("RGB")
            with progress_slot.status("正在执行视觉模型检索", expanded=True) as status:
                results = search_by_image(image, catalog, top_k=top_k)
                status.update(label="图片模型检索完成", state="complete", expanded=False)
            st.session_state.model_search = {"mode": query_mode, "results": results, "query_image": image}
            elapsed_seconds = time.perf_counter() - started
            record_query(query_mode, elapsed_seconds, success=True)
            logger.info(
                "图片检索完成",
                extra={
                    "query_mode": query_mode,
                    "file_name": getattr(uploaded_file, "name", None),
                    "image_size": list(image.size),
                    "top_k": top_k,
                    "visual_hits": len(results.visual),
                    "visual_method": results.visual[0].method if results.visual else None,
                    "elapsed_ms": round(elapsed_seconds * 1000, 1),
                },
            )
        except Exception as error:  # noqa: BLE001 - UI 请求边界，同 STEP 分支说明
            st.session_state.model_search = None
            record_query(query_mode, time.perf_counter() - started, success=False)
            logger.exception(
                "图片检索失败",
                extra={
                    "query_mode": query_mode,
                    "file_name": getattr(uploaded_file, "name", None),
                    "top_k": top_k,
                    "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            st.error(f"图片模型检索失败：{error}", icon=":material/error:")

if query_mode == "文字描述" and st.session_state.nl_clarification:
    clarification = st.session_state.nl_clarification
    with st.container(border=True):
        st.markdown("##### :material/help: LLM 重排：候选信息不足，需要你补充")
        st.write(clarification["question"])
        supplement = st.text_input("补充信息", key="nl_clarification_answer")
        if st.button("补充后重新检索", key="nl_clarification_submit", icon=":material/manage_search:"):
            combined_query = (
                f"{clarification['original_query']}；补充信息：{supplement.strip()}"
                if supplement.strip()
                else clarification["original_query"]
            )
            started = time.perf_counter()
            try:
                with st.spinner("正在补充信息后重新检索..."):
                    outcome = _run_text_search(combined_query, clarification["nl_enabled"], True, top_k)
                if outcome["clarification_pending"]:
                    st.session_state.nl_clarification = {
                        "original_query": combined_query,
                        "question": outcome["clarification_question"],
                        "nl_enabled": clarification["nl_enabled"],
                    }
                    st.session_state.model_search = None
                else:
                    st.session_state.nl_clarification = None
                    st.session_state.model_search = {"mode": "文字描述", **outcome}
                record_query("文字描述", time.perf_counter() - started, success=True)
            except Exception as error:  # noqa: BLE001 - UI 请求边界，同其它检索分支说明
                record_query("文字描述", time.perf_counter() - started, success=False)
                logger.exception("追问补充检索失败", extra={"combined_query": combined_query})
                st.error(f"补充检索失败：{error}", icon=":material/error:")
            st.rerun()

# 从会话状态渲染：切换查询方式时不展示上一种方式留下的结果。
search_state = st.session_state.model_search
if search_state and search_state["mode"] == query_mode:
    results = search_state["results"]
    if query_mode == "STEP 模型":
        if search_state.get("mesh_warning"):
            st.warning(search_state["mesh_warning"], icon=":material/3d_rotation:")
        # 查询模型、身份区（I1）、相似区共用同一个两列网格顺次铺开：
        # 查询模型固定第一格，身份区候选紧随其后（通常第一行第二格就是
        # "相同模型"），用完再接相似区——不再各自起一个新网格。
        retrieval_components.render_step_results(
            results.identical, results.geometry, query_mesh=search_state["query_mesh"]
        )
        # 中文工程语义结果不再单独展示：24 条库时它与几何区 98.6% 重复，
        # 508 条库时它与混合区各说各话、自称"名次仅供参考"，留着只会让用户
        # 纠结信哪个区。底层管线仍在跑——几何重排候选与 STEP 差异说明都消费它，
        # 只是不再单独摆出一块结果。
        if search_state["explanation"]:
            with st.container(border=True):
                st.markdown("#### 基于检索证据的差异说明")
                st.write(search_state["explanation"])
    elif query_mode == "文字描述":
        nl_structured = search_state.get("nl_structured")
        nl_note = search_state.get("nl_note")
        if nl_structured is not None:
            recognized = ", ".join(
                filter(
                    None,
                    [
                        f"图号={nl_structured.part_id}" if nl_structured.part_id else "",
                        f"类别={nl_structured.raw_category_label}" if nl_structured.raw_category_label else "",
                        *(f"{key}={value}" for key, value in nl_structured.attributes.items()),
                        f"关键词={nl_structured.keywords}" if nl_structured.keywords else "",
                    ],
                )
            )
            st.caption(f"自然语言识别结果：{recognized or '未识别出结构化字段，按关键词检索'}")
        elif nl_note:
            st.caption(f"自然语言理解：{nl_note}")
        reranked = search_state.get("reranked")
        if reranked is not None:
            retrieval_components.render_reranked_results(
                reranked, results.families, search_state.get("rerank_degraded_reason")
            )
        else:
            retrieval_components.render_hybrid_results(results.hybrid, results.families)
    else:
        st.image(search_state["query_image"], caption="查询图片", width=320)
        retrieval_components.render_image_results(results.visual)
