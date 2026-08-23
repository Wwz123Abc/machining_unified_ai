"""DeepSeek 故障注入回归（工业化计划 O4）。

验证两件事，对应 app.py / retrieval/cad_rag.py 里做过的两处修复：

1. ``ChatOpenAI`` 构造时确实带了超时与重试上限（不会无限挂起）；
2. 说明生成失败（超时/5xx/任意异常）时，已经算出的几何/语义检索结果
   不会被一起丢弃——这是 app.py 把说明生成单独包一层 try/except 才做到的。

第 2 组用真实 AppTest 跑 app.py，需要加载 BGE 权重，冷启动可能要十几秒；
这与 tests/test_upload_flows.py 的开销是同一量级。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_deepseek_fault_injection.py

退出码 0 表示全部通过，非 0 表示存在失败用例。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import langchain_openai  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

APP = ROOT / "app.py"
TIMEOUT = 600.0

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def _assert_no_exception(at: AppTest, stage: str) -> bool:
    messages = [element.value for element in at.exception]
    return check(f"{stage}：页面无未捕获异常", not messages, "; ".join(messages)[:200])


def _new_app() -> AppTest:
    """启动一个干净的 AppTest 会话（复用 test_upload_flows.py 的隔离方式）。"""
    for name in [n for n in sys.modules if n.startswith("machining_unified")]:
        del sys.modules[name]
    at = AppTest.from_file(str(APP), default_timeout=TIMEOUT)
    return at.run(timeout=TIMEOUT)


def _set_query_mode(at: AppTest, mode: str) -> AppTest:
    control = next(item for item in at.segmented_control if item.key == "model_query_mode")
    control.set_value(mode)
    return at.run(timeout=TIMEOUT)


def _submit(at: AppTest) -> AppTest:
    submit = next(item for item in at.button if "开始模型检索" in (item.label or ""))
    submit.click()
    return at.run(timeout=TIMEOUT)


def test_chat_model_has_timeout_and_retry_cap() -> None:
    """构造配置层面的断言：不依赖网络，跑得快，直接锁死 O4 的代码修复。"""
    print("\n== 配置：ChatOpenAI 超时与重试上限 ==")
    captured: dict[str, Any] = {}
    original_init = langchain_openai.ChatOpenAI.__init__

    def spy_init(self, *args, **kwargs):
        captured.update(kwargs)
        return original_init(self, *args, **kwargs)

    langchain_openai.ChatOpenAI.__init__ = spy_init
    old_key = os.environ.get("DEEPSEEK_API_KEY")
    os.environ["DEEPSEEK_API_KEY"] = "test-fake-key-for-config-inspection"
    try:
        for name in [n for n in sys.modules if n.startswith("machining_unified")]:
            del sys.modules[name]
        from machining_unified.retrieval.cad_rag import generate_rag_explanation
        from machining_unified.dto import SemanticHit

        fake_hit = SemanticHit(
            part_id="X",
            score=0.9,
            source_file="data/enterprise/cad_samples/fake.step",
            document=type("Doc", (), {"page_content": "占位"})(),
        )
        # 目的只是触发到 ChatOpenAI 构造这一步；真正的网络调用会在 invoke 时失败，
        # 这里用一个必然失败的假 base_url 让它快速报错而不是真的等待，
        # __init__ 的 kwargs 在报错前已经被 spy 捕获。
        try:
            generate_rag_explanation({"part_id": "QUERY", "features": {}}, [fake_hit])
        except Exception:
            pass
    finally:
        langchain_openai.ChatOpenAI.__init__ = original_init
        if old_key is None:
            os.environ.pop("DEEPSEEK_API_KEY", None)
        else:
            os.environ["DEEPSEEK_API_KEY"] = old_key

    check("ChatOpenAI 构造时传入了 timeout", captured.get("timeout") == 15.0, str(captured.get("timeout")))
    check("ChatOpenAI 构造时传入了 max_retries 上限", captured.get("max_retries") == 1, str(captured.get("max_retries")))


def test_explanation_failure_does_not_blank_step_results() -> None:
    """故障注入：说明生成抛异常时，STEP 检索结果必须仍然完整可用。"""
    print("\n== 故障注入：DeepSeek 调用抛异常不连累已算出的检索结果 ==")
    step_file = ROOT / "data/enterprise/cad_samples/TEACH-CAD-001_shaft_keyway.step"
    if not check("查询用 STEP 文件存在", step_file.is_file(), str(step_file)):
        return

    old_key = os.environ.get("DEEPSEEK_API_KEY")
    os.environ["DEEPSEEK_API_KEY"] = "test-fake-key-for-fault-injection"

    def failing_invoke(self, *args, **kwargs):
        raise TimeoutError("simulated DeepSeek timeout")

    original_invoke = langchain_openai.ChatOpenAI.invoke
    langchain_openai.ChatOpenAI.invoke = failing_invoke
    try:
        at = _new_app()
        _assert_no_exception(at, "初始渲染")
        at = _set_query_mode(at, "STEP 模型")

        uploader = next(item for item in at.file_uploader if item.key == "model_step_upload")
        uploader.upload(step_file.name, step_file.read_bytes(), "application/step")
        at = _submit(at)

        _assert_no_exception(at, "STEP 提交（DeepSeek 模拟超时）")
        state = at.session_state["model_search"]
        if not check("session_state.model_search 仍然写入（没有被说明生成失败连累）", state is not None):
            return
        check("几何相似结果仍然非空", len(state["results"].geometry) > 0, f"{len(state['results'].geometry)} 条")
        check("语义召回结果仍然非空", len(state["results"].semantic) > 0, f"{len(state['results'].semantic)} 条")
        check("说明字段已降级为 None（不是编造内容）", state["explanation"] is None)
        rendered = " ".join(element.value for element in at.markdown)
        check("页面仍渲染出几何结果区", "检索结果" in rendered)
    finally:
        langchain_openai.ChatOpenAI.invoke = original_invoke
        if old_key is None:
            os.environ.pop("DEEPSEEK_API_KEY", None)
        else:
            os.environ["DEEPSEEK_API_KEY"] = old_key


def main() -> int:
    test_chat_model_has_timeout_and_retry_cap()
    test_explanation_failure_does_not_blank_step_results()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("DeepSeek 故障注入回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
