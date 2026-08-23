"""LLM 重排 UI 集成回归（工业化计划 N4）：追问 → 补充 → 重新检索的完整闭环。

``tests/test_rerank.py`` 已经用真实 DeepSeek 调用验证过重排/追问机制本身；
这里要验证的是 app.py 的状态机——勾选"LLM 重排与追问"提交查询后，页面
是否正确挂起追问框、用户补充信息提交后是否正确清空追问并展示结果。
这条状态转换用真实 DeepSeek 调用验证会不确定（同一个查询这次追问、
下次可能不追问），所以在 DeepSeek 调用这一层打桩、让第一轮必定追问、
第二轮必定给出排序——这是在测应用状态机是否接得对，不是在测 LLM 会不会
判断，那件事已经在 test_rerank.py 里用真实调用测过。

刻意不清空 ``machining_unified.*`` 模块缓存（与本项目其它 AppTest 用例的
惯例不同）：本文件只跑一次 AppTest 会话，没有"上一个用例残留组件注册"
的风险；反而是清空缓存会让新导入的 ``rerank`` 模块丢失下面打的桩，
app.py 里 ``from ... import rerank_with_llm`` 拿到的就不是打桩后的实现。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_rerank_ui.py
"""

from __future__ import annotations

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


def main() -> int:
    import os

    from streamlit.testing.v1 import AppTest

    from machining_unified.services import rerank as rerank_module
    from machining_unified.services.rerank import RerankedHit, RerankResult

    old_key = os.environ.get("DEEPSEEK_API_KEY")
    os.environ["DEEPSEEK_API_KEY"] = "test-fake-key-for-rerank-ui-fixture"

    call_count = {"n": 0}
    original_rerank = rerank_module.rerank_with_llm

    def fake_rerank(query: str, hits):
        call_count["n"] += 1
        if call_count["n"] == 1:
            check("第一轮调用时收到了真实候选（不是空列表）", len(hits) > 0, str(len(hits)))
            return RerankResult(needs_clarification=True, clarification_question="你需要多大内径的零件？")
        check("第二轮调用发生在补充信息之后", call_count["n"] == 2, str(call_count["n"]))
        ranked = tuple(RerankedHit(part_id=hit.part_id, reason=f"补充信息后的排序理由：{hit.part_id}", hit=hit) for hit in hits)
        return RerankResult(needs_clarification=False, ranked=ranked)

    rerank_module.rerank_with_llm = fake_rerank
    # app.py 用 `from machining_unified.services.rerank import rerank_with_llm` 拿到的
    # 是函数对象本身，不会因为上面重新赋值 rerank_module.rerank_with_llm 而自动更新——
    # 必须同时打桩 app.py 实际调用的那个引用。app.py 尚未被 import 过，所以这里改
    # rerank_module 的属性，配合下面不清空 machining_unified.* 缓存，能保证 app.py
    # 首次执行 `from ... import rerank_with_llm` 时拿到的就是打桩后的版本。

    try:
        app_path = ROOT / "app.py"
        at = AppTest.from_file(str(app_path), default_timeout=120.0).run(timeout=120.0)
        check("初始渲染无异常", not [e.value for e in at.exception])

        control = next(item for item in at.segmented_control if item.key == "model_query_mode")
        control.set_value("文字描述")
        at = at.run(timeout=120.0)

        text_area = next(item for item in at.text_area if item.key == "model_text_query")
        text_area.set_value("带轴承孔的箱体")
        rerank_checkbox = next(item for item in at.checkbox if item.key == "model_rerank_enabled")
        rerank_checkbox.set_value(True)
        at = at.run(timeout=120.0)

        submit = next(item for item in at.button if "开始模型检索" in (item.label or ""))
        submit.click()
        at = at.run(timeout=120.0)

        check("第一轮提交后页面无未捕获异常", not [e.value for e in at.exception])
        check("第一轮调用确实发生了", call_count["n"] == 1, str(call_count["n"]))
        clarification = at.session_state["nl_clarification"]
        check("session_state 挂起了追问", clarification is not None, str(clarification))
        if clarification:
            check("追问问题正确保留", clarification["question"] == "你需要多大内径的零件？", str(clarification))
            check("原始查询正确保留", clarification["original_query"] == "带轴承孔的箱体", str(clarification))
        check("挂起追问时 model_search 被清空（不展示上一轮结果）", at.session_state["model_search"] is None)

        rendered_markdown = " ".join(element.value for element in at.markdown)
        check("页面渲染出追问提示区块", "候选信息不足" in rendered_markdown, rendered_markdown[:300])

        answer_input = next(item for item in at.text_input if item.key == "nl_clarification_answer")
        answer_input.set_value("内径 30mm 左右")
        follow_up_submit = next(item for item in at.button if "补充后重新检索" in (item.label or ""))
        follow_up_submit.click()
        at = at.run(timeout=120.0)

        check("第二轮提交后页面无未捕获异常", not [e.value for e in at.exception])
        check("第二轮调用确实发生了", call_count["n"] == 2, str(call_count["n"]))
        check("追问已清空", at.session_state["nl_clarification"] is None)
        final_state = at.session_state["model_search"]
        check("补充信息后 model_search 写入了结果", final_state is not None)
        if final_state:
            check("结果里带真实候选（reranked 非空）", bool(final_state.get("reranked")))
        rendered_markdown_after = " ".join(element.value for element in at.markdown)
        check(
            "页面渲染出重排结果标题与理由文案",
            "LLM 重排结果" in rendered_markdown_after and "补充信息后的排序理由" in rendered_markdown_after,
            rendered_markdown_after[-500:],
        )
    finally:
        rerank_module.rerank_with_llm = original_rerank
        if old_key is None:
            os.environ.pop("DEEPSEEK_API_KEY", None)
        else:
            os.environ["DEEPSEEK_API_KEY"] = old_key

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("LLM 重排 UI 集成回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
