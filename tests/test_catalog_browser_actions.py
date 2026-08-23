"""L1"以此零件发起检索" + L2 分类复核 UI 动作回归。

浏览器自动化工具在这台环境里点不动 Streamlit 的 ``st.dataframe``
（glide-data-grid 渲染在 canvas 上，不是可寻址的 DOM 节点，与 N1 复选框
遇到的 react-aria 限制是同一类"自动化工具够不到，不是代码缺陷"的情况）。

改用 Streamlit 官方 AppTest 跑一个只包含这两个函数调用的最小页面
（不是完整的 app.py，那需要先选中表格里的一行，AppTest 同样模拟不了
表格选中事件）——直接对已知的真实 part_id 调用
``_run_search_from_row``/``_render_classification_override``，验证它们
在真实 Streamlit ScriptRunContext 下真的能跑通、不抛异常、产出预期内容。
这比什么都不测更接近真实使用路径，也比假装点击一个模拟不了的画布更诚实。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_catalog_browser_actions.py
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


_MICRO_APP_SEARCH = '''
import sys
sys.path.insert(0, r"{root}")
from machining_unified.storage.data_status import catalog_rows
from machining_unified.ui.status_components import _run_search_from_row

rows = {{row["part_id"]: row for row in catalog_rows()}}
row = rows["TEACH-CAD-001"]
_run_search_from_row(row)
'''

_MICRO_APP_OVERRIDE = '''
import sys
sys.path.insert(0, r"{root}")
from machining_unified.storage.data_status import catalog_rows
from machining_unified.ui.status_components import _render_classification_override

rows = {{row["part_id"]: row for row in catalog_rows()}}
row = rows["TEACH-CAD-001"]
_render_classification_override(row)
'''

_MICRO_APP_SELECTED_ROW = '''
import sys
sys.path.insert(0, r"{root}")
from machining_unified.storage.data_status import catalog_rows
from machining_unified.ui.status_components import _render_selected_row_actions

rows = {{row["part_id"]: row for row in catalog_rows()}}
row = rows["TEACH-CAD-001"]
_render_selected_row_actions(row)
'''


def test_run_search_from_row() -> None:
    print("\n== L1：_run_search_from_row 在真实 Streamlit 上下文里跑通 ==")
    from streamlit.testing.v1 import AppTest

    script_path = ROOT / "tests/_tmp_micro_app_search.py"
    script_path.write_text(_MICRO_APP_SEARCH.format(root=str(ROOT)), encoding="utf-8")
    try:
        at = AppTest.from_file(str(script_path), default_timeout=120.0).run(timeout=120.0)
        messages = [element.value for element in at.exception]
        check("无未捕获异常", not messages, "; ".join(messages)[:300])
        markdown_text = " ".join(element.value for element in at.markdown)
        check("渲染出检索结果标题", "TEACH-CAD-001" in markdown_text and "检索结果" in markdown_text, markdown_text[:200])
    finally:
        script_path.unlink(missing_ok=True)


def test_render_classification_override() -> None:
    print("\n== L2：_render_classification_override 在真实 Streamlit 上下文里跑通，且保存按钮真实生效 ==")
    from streamlit.testing.v1 import AppTest
    from machining_unified.config.paths import PART_CLASSIFICATION_OVERRIDES_PATH
    from machining_unified.knowledge.manifests import load_part_family_overrides, resolve_part_family_override

    had_original = PART_CLASSIFICATION_OVERRIDES_PATH.is_file()
    backup_path = ROOT / "data/catalogs/_part_classification_overrides_backup_for_ui_test.json"
    if had_original:
        shutil.copy(PART_CLASSIFICATION_OVERRIDES_PATH, backup_path)
    PART_CLASSIFICATION_OVERRIDES_PATH.unlink(missing_ok=True)
    load_part_family_overrides.cache_clear()

    script_path = ROOT / "tests/_tmp_micro_app_override.py"
    script_path.write_text(_MICRO_APP_OVERRIDE.format(root=str(ROOT)), encoding="utf-8")
    try:
        at = AppTest.from_file(str(script_path), default_timeout=120.0).run(timeout=120.0)
        messages = [element.value for element in at.exception]
        check("首次渲染无未捕获异常", not messages, "; ".join(messages)[:300])
        check("渲染出零件族下拉选择框", len(at.selectbox) == 1, str(len(at.selectbox)))

        # 选一个与当前值不同的族，模拟工程师发现自动分类错了、手动改选。
        select = at.selectbox[0]
        other_label = next(label for label in select.options if label != select.value)
        select.set_value(other_label)
        submit = next(item for item in at.button if "保存分类复核" in (item.label or ""))
        submit.click()
        at = at.run(timeout=120.0)

        messages = [element.value for element in at.exception]
        check("点击保存后无未捕获异常", not messages, "; ".join(messages)[:300])
        success_text = " ".join(element.value for element in at.success)
        check("显示保存成功提示", "已保存" in success_text, success_text)

        from machining_unified.ui.status_components import _FAMILY_CODE_BY_LABEL

        expected_code = _FAMILY_CODE_BY_LABEL[other_label]
        check(
            "覆盖记录真的落盘生效（不是只改了页面显示）",
            resolve_part_family_override("TEACH-CAD-001") == expected_code,
            f"期望 {expected_code}，实际 {resolve_part_family_override('TEACH-CAD-001')}",
        )
    finally:
        script_path.unlink(missing_ok=True)
        load_part_family_overrides.cache_clear()
        PART_CLASSIFICATION_OVERRIDES_PATH.unlink(missing_ok=True)
        if had_original:
            shutil.copy(backup_path, PART_CLASSIFICATION_OVERRIDES_PATH)
            backup_path.unlink(missing_ok=True)
        load_part_family_overrides.cache_clear()


def test_render_selected_row_actions_shows_3d_viewer() -> None:
    print('\n== 用户要求"预览图能不能 3D 旋转"：选中一行后渲染真实可交互三维视图 ==')
    from streamlit.testing.v1 import AppTest

    # cad/viewer.py 在模块级注册三维查看器组件，而每个 AppTest 会话有独立的
    # 组件注册表；本文件前两个用例已经把 machining_unified.* import 进当前
    # 进程的 sys.modules，不清掉这里就会复用缓存、不会重新注册，抛
    # Component 'step_mesh_viewer' is not registered——与 test_upload_flows.py
    # 里记录的同一个已知情况，不是新缺陷。真实部署是单进程单次注册，不存在
    # 这个问题。
    for name in [n for n in sys.modules if n.startswith("machining_unified")]:
        del sys.modules[name]

    script_path = ROOT / "tests/_tmp_micro_app_selected_row.py"
    script_path.write_text(_MICRO_APP_SELECTED_ROW.format(root=str(ROOT)), encoding="utf-8")
    try:
        at = AppTest.from_file(str(script_path), default_timeout=120.0).run(timeout=120.0)
        messages = [element.value for element in at.exception]
        check("无未捕获异常", not messages, "; ".join(messages)[:300])
        markdown_text = " ".join(element.value for element in at.markdown)
        caption_text = " ".join(element.value for element in at.caption)
        check(
            "渲染出三维视图说明（自动旋转/可拖动/可缩放）",
            "自动旋转" in markdown_text or "自动旋转" in caption_text,
            (markdown_text + caption_text)[:200],
        )
        check("仍渲染出来源信息", "来源" in caption_text, caption_text[:200])
    finally:
        script_path.unlink(missing_ok=True)


def main() -> int:
    test_run_search_from_row()
    test_render_classification_override()
    test_render_selected_row_actions_shows_3d_viewer()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("目录浏览面板交互动作回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
