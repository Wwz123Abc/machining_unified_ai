"""零件库页面：浏览 CAD 目录，看预览图，按族/来源装配等条件筛选。

原来是"模型检索"页面底部一个默认折叠的 expander，容易被忽略；按用户要求
提升为独立页面，与检索工作台平级。渲染逻辑本身在
``machining_unified/ui/status_components.py`` 的 ``render_catalog_page``，
这里只负责页面标题和调用，不重复实现。
"""

from __future__ import annotations

import streamlit as st

from machining_unified.ui.status_components import render_catalog_page

st.markdown("### :material/inventory_2: 零件库")
st.caption("浏览可检索 CAD 目录，查看预览图，按零件族、来源装配等条件筛选。")

render_catalog_page()
