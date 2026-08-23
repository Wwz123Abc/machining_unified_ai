"""数据状态面板的 Streamlit 渲染。只消费 data_status 的只读采集结果。"""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any

import streamlit as st

from machining_unified.config.paths import PROJECT_ROOT
from machining_unified.knowledge.vendor_classification import vendor_category_options
from machining_unified.storage.data_status import FAMILY_LABELS, catalog_rows, collect_data_status

_FAMILY_OPTIONS = ["轴类", "套筒", "板件", "箱体", "复杂", "通用"]
_FAMILY_CODE_BY_LABEL = {label: code for code, label in FAMILY_LABELS.items()}
# 1x1 不透明白色 PNG：ImageColumn 遇到空字符串会显示"损坏图片"图标，用一个
# 真正合法的占位图代替，缩略图缺失时观感应该是"空白"而不是"加载失败"。
# 之前用的是透明 PNG——在本项目深色主题（.streamlit/config.toml 的
# backgroundColor #050B10）下，透明像素会透出深色表格背景，看起来像一整块
# 黑色缩略图，和真的渲染失败没法区分（用户报告过"这个零件预览图怎么是
# 黑的"，实际是这条记录还没被检索/图片比对碰过、网格没有磁盘缓存，
# 走的正是这条占位分支，不是 VTK 渲染出了问题）。改成不透明白色后，
# 未缓存的记录会显示一块干净的白色方块，和真实缩略图的白色背景一致，
# 不再被误读成渲染故障。
_BLANK_THUMBNAIL = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC"
)


def _image_to_data_uri(image: Any) -> str:
    """把缩略图编码成内嵌 data URI。

    用 JPEG 而不是 PNG——真实故障排查发现的问题：508 行每行都嵌一张
    base64 图片，PNG 在 240px 分辨率下全库合计 ~10MB，作为一次 ``st.
    dataframe`` 渲染载荷通过 WebSocket 传输时会导致连接反复断开重连
    （浏览器控制台可见多次 "WebSocket onclose"），前端最终只画出工具栏、
    表格主体一行都渲染不出来，看起来像"点了没反应"，其实是数据没传完整。
    VTK 渲染出的图本来就是连续色调（有真实光照渐变），JPEG 对这类内容
    压缩比远高于 PNG（同样 240px 全库实测 10.1MB → 3.7MB），配合缩小
    渲染分辨率后总体积降到 ~2MB 量级，足以稳定传输。
    """
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


@st.cache_data(show_spinner=False)
def _thumbnail_map(catalog_mtime: str) -> dict[str, str]:
    """按 part_id 缓存缩略图 data URI。

    ``catalog_mtime`` 只用作缓存失效键（目录重建后失效重算），函数体本身
    不使用它。用 Streamlit 自己的 ``st.cache_data`` 而不是裸 ``lru_cache``：
    面板每次筛选条件变化都会重跑整个脚本，没有这一层缓存会导致每次交互
    都重新遍历一遍目录（哪怕只是勾选/取消一个筛选框），体验上不可接受。
    """

    from machining_unified.cad.retrieval import load_cad_catalog
    from machining_unified.cad.visual import cached_thumbnail

    thumbnails: dict[str, str] = {}
    for record in load_cad_catalog():
        image = cached_thumbnail(record, size=180)
        if image is not None:
            thumbnails[str(record.get("part_id", ""))] = _image_to_data_uri(image)
    return thumbnails


def render_catalog_page() -> None:
    """零件库独立页面：状态总览 + 可筛选目录表格（含预览图）+ 选中详情。

    原来是主区底部一个默认折叠的 expander，容易被忽略；按用户要求提升为
    独立页面（``app_pages/catalog_browser.py``），内容不变，只是不再包一层
    ``st.expander``——整页本身就是这块内容的容器，不需要再折叠。
    """

    status = collect_data_status()
    cols = st.columns(4)
    cols[0].metric("CAD 目录", f"{status['catalog_count']} 条")
    cols[1].metric(status["stores"][0].key, f"{status['stores'][0].count if status['stores'][0].count is not None else '?'} 条")
    cols[2].metric(status["stores"][1].key, f"{status['stores'][1].count if status['stores'][1].count is not None else '?'} 条")
    cols[3].metric("带设计属性", f"{status['attributed_count']} 条")
    for issue in status["issues"]:
        st.warning(issue, icon=":material/warning:")
    st.caption(
        f"目录构建 {status['catalog_mtime']} · 台账 {status['ledger'].get('mtime', '未导入拆解台账')} "
        f"· 多模态清单 {status['multimodal_manifest'].get('mtime', '缺失')} · "
        f"拆解规则版本：{status['ledger'].get('rule_version') or '未记录'} · "
        "完整一致性核对请运行 scripts/check_databases.py"
    )

    rows = catalog_rows()
    row1_left, row1_mid, row1_right = st.columns([1.4, 1.4, 1])
    with row1_left:
        families = st.multiselect("零件族", _FAMILY_OPTIONS, key="panel_family")
    with row1_mid:
        keyword = st.text_input("图号/文件名关键词", key="panel_keyword")
    with row1_right:
        only_design = st.toggle("仅看带设计属性", key="panel_design_only")

    # 组合筛选增强（工业化计划 L1）：来源装配 + 是否外购件。
    # 与上面三个筛选条件叠加生效（全部是"与"关系），不是互斥的独立视图。
    # 尺寸范围滑块已按用户要求删除。
    assembly_options = sorted({row["origin_assembly"] for row in rows if row["origin_assembly"]})
    row2_left, row2_mid, row2_right = st.columns([1.4, 1.4, 1])
    with row2_left:
        assemblies = st.multiselect("来源装配", assembly_options, key="panel_assembly")
    with row2_mid:
        # 外购件二级类别（L4）：只按已识别出的类别筛选，"未识别"不作为一个
        # 可选类别出现——那不是一种类别，是"规则表暂时覆盖不到"，选它会
        # 让用户误以为这是系统认定的一类外购件。
        vendor_categories = st.multiselect("外购件类别", vendor_category_options(), key="panel_vendor_category")
    with row2_right:
        only_vendor = st.toggle("仅看外购件", key="panel_vendor_only")

    filtered = [
        row
        for row in rows
        if (not families or row["family"] in families)
        and (not keyword or keyword.lower() in f"{row['part_id']} {row['file_name']}".lower())
        and (not only_design or row["has_design"])
        and (not assemblies or row["origin_assembly"] in assemblies)
        and (not only_vendor or row["is_vendor_part"])
        and (not vendor_categories or row["vendor_category"] in vendor_categories)
    ]
    st.caption(f"显示 {len(filtered)} / {len(rows)} 条")

    # 缩略图列（L1）：只对已有磁盘网格缓存的记录出图，未缓存的显示占位透明图，
    # 不在这里触发任何 STEP 重新解析——见 cad/visual.cached_thumbnail 的说明。
    thumbnails = _thumbnail_map(status["catalog_mtime"])
    for row in filtered:
        row["thumbnail"] = thumbnails.get(row["part_id"], _BLANK_THUMBNAIL)

    # 列缩减：file_name 与 group 两列实测与其它列高度重复，不是主观感觉——
    # 508 条里 505 条 file_name 就是"part_id + 扩展名"；group（内部索引用的
    # model_group_id）在有装配归属的 484 条里去掉"GROUP-"前缀后与
    # origin_assembly（来源装配）逐字相同。保留信息量更大、更可读的
    # part_id 与来源装配，去掉纯冗余的两列。
    # dims/faces/has_design/is_vendor_part 按用户要求从表格里去掉（用户
    # 认为对浏览场景用处不大）——filters（尺寸范围滑块、仅看带设计属性、
    # 仅看外购件）仍然保留，这四个字段只是不再单独占一列展示；换成
    # updated_at（最近更新时间），用户在多个候选字段里明确选了这个。
    event = st.dataframe(
        filtered,
        height=720,
        row_height=200,
        hide_index=True,
        column_order=["thumbnail", "part_id", "family", "vendor_category", "origin_assembly", "updated_at"],
        column_config={
            "thumbnail": st.column_config.ImageColumn("预览图", width=220),
            "vendor_category": st.column_config.TextColumn("外购件类别"),
            "origin_assembly": st.column_config.TextColumn("来源装配"),
            "updated_at": st.column_config.TextColumn("最近更新"),
        },
        selection_mode="single-row",
        on_select="rerun",
        key="panel_table",
    )
    if event.selection.rows:
        _render_selected_row_actions(filtered[event.selection.rows[0]])


def _render_selected_row_actions(row: dict[str, Any]) -> None:
    """选中一行后的操作区：三维预览 + 来源信息 + 以此零件发起检索 + 分类人工复核（L2）。

    表格里的缩略图是静态图（``st.dataframe`` 的 ``ImageColumn`` 只能放
    静态图片，没法给 508 行同时塞一个可交互 3D 组件——那要同时起几百个
    WebGL 上下文，浏览器扛不住）。用户想要"3D 旋转"的预览，落地方式是
    选中一行后只对这一条记录渲染一次真正可交互的三维视图，复用检索结果
    卡片里已经在用的 ``cad.viewer.render_step_file``（自动旋转、可拖动
    接管、可缩放），不是另外实现一套。
    """

    from machining_unified.cad.viewer import render_step_file

    source = PROJECT_ROOT / str(row["source_file"])
    if source.is_file():
        render_step_file(source, key=f"panel_viewer_{row['part_id']}")
    else:
        st.warning(f"源文件不存在，无法显示三维模型：{row['source_file']}", icon=":material/warning:")

    st.caption(f"来源：`{row['source_file']}` ｜ 被装配共用：{'、'.join(row['shared']) or '仅来源装配'}")

    action_left, action_right = st.columns(2)
    with action_left:
        if st.button("以此零件发起检索", key=f"panel_search_from_{row['part_id']}", icon=":material/manage_search:"):
            _run_search_from_row(row)
    with action_right:
        _render_classification_override(row)


def _run_search_from_row(row: dict[str, Any]) -> None:
    """只读发起一次几何检索，不写任何数据；复用现有 search_by_step，不重新实现。"""

    from machining_unified.services.model_search import search_by_step
    from machining_unified.ui.retrieval_components import render_geometry_results

    source = PROJECT_ROOT / str(row["source_file"])
    if not source.is_file():
        st.error(f"源文件不存在：{row['source_file']}", icon=":material/error:")
        return
    with st.spinner("正在检索..."):
        result = search_by_step(source, top_k=5)
    st.markdown(f"##### 以 `{row['part_id']}` 发起的检索结果")
    render_geometry_results(result.geometry)


def _render_classification_override(row: dict[str, Any]) -> None:
    """人工复核并回写零件族分类（工业化计划 L2）。

    只改分类标签，不改动任何几何特征；写入独立的覆盖 JSON
    （``knowledge.manifests.set_part_family_override``），下次重建目录时
    合并生效，覆盖优先级高于几何自动分类。
    """

    from machining_unified.knowledge.manifests import load_part_family_overrides, set_part_family_override

    current_code = row.get("family_code") or "general"
    current_label = FAMILY_LABELS.get(current_code, current_code)
    override_entry = load_part_family_overrides().get(row["part_id"])

    chosen_label = st.selectbox(
        "人工复核零件族（自动分类错误时修正）",
        _FAMILY_OPTIONS,
        index=_FAMILY_OPTIONS.index(current_label) if current_label in _FAMILY_OPTIONS else 0,
        key=f"panel_family_override_{row['part_id']}",
    )
    if override_entry:
        st.caption(
            f"已有人工复核记录：{FAMILY_LABELS.get(override_entry['part_family'], override_entry['part_family'])}"
            f"（{override_entry.get('updated_by', '未知')} · {override_entry.get('updated_at', '')}）"
        )
    if st.button("保存分类复核", key=f"panel_save_family_{row['part_id']}"):
        chosen_code = _FAMILY_CODE_BY_LABEL.get(chosen_label, "general")
        set_part_family_override(row["part_id"], chosen_code, updated_by="面板人工复核")
        st.success("已保存，下次运行 build_cad_catalog.py 重建目录后生效。", icon=":material/check_circle:")
