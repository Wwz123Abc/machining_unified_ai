"""机械智能制造统一工作台的 Streamlit 入口。

只负责跨页面共用的一次性设置（页面配置、样式）和导航定义；
各页面自己的内容在 ``app_pages/`` 下，不在这里重复。
"""

from __future__ import annotations

import streamlit as st

from machining_unified.config.logging_setup import configure_logging
from machining_unified.ui.styles import apply_industrial_style

# 入口负责配置日志；库层只取 logger。该函数幂等，可安全承受 Streamlit 的反复重跑。
configure_logging()

st.set_page_config(
    page_title="工艺智核｜机械智能制造统一工作台",
    page_icon=":material/precision_manufacturing:",
    layout="wide",
    initial_sidebar_state="collapsed",
)
apply_industrial_style()

page = st.navigation(
    [
        st.Page("app_pages/model_search.py", title="模型检索", icon=":material/manage_search:", default=True),
        st.Page("app_pages/catalog_browser.py", title="零件库", icon=":material/inventory_2:"),
    ],
    position="top",
)
page.run()
