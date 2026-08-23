"""自然语言检索回归（工业化计划 N1/N2/N3）。

覆盖三块，均不依赖真实 DeepSeek 网络调用：

1. N2 分类树：同义词能解析到已知零件族代码，未知词返回 None（不报错）；
2. N1 翻译层：无 Key 时优雅降级；LLM 输出到内部 ``StructuredQuery`` 的
   映射逻辑（``_to_structured_query``）单独测试，不需要假装一次真实调用；
   一次真实的调用失败（monkeypatch ``_invoke_llm_translation`` 抛异常）
   验证降级路径不会让调用方看到异常；
3. N3 接线：图号/类别/属性三种结构化查询分别命中正确零件，用真实 CAD 目录
   （不是构造数据），因为置顶逻辑依赖目录里真实存在的 part_id 与
   design_metadata。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_nl_retrieval.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.cad.retrieval import load_cad_catalog  # noqa: E402
from machining_unified.knowledge.terms import known_family_codes, resolve_category  # noqa: E402
from machining_unified.services import nl_search  # noqa: E402
from machining_unified.services.nl_search import (  # noqa: E402
    StructuredQuery,
    _attribute_matches,
    _family_filtered_candidates,
    _to_structured_query,
    search_by_structured_query,
    translate_nl_query,
)

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def test_classification_tree() -> None:
    print("\n== N2：分类树同义词解析 ==")
    codes = known_family_codes()
    check("已知族代码覆盖 6 个现有零件族", set(codes) == {"shaft", "sleeve", "plate", "housing", "complex", "general"}, str(codes))
    check("“轴承座”解析为 housing", resolve_category("轴承座") == "housing")
    check("“法兰盘”解析为 plate", resolve_category("法兰盘") == "plate")
    check("“传动轴”解析为 shaft", resolve_category("传动轴") == "shaft")
    check("“轴承座类零件”（带后缀）仍能子串匹配到 housing", resolve_category("轴承座类零件") == "housing")
    check("完全无关的词解析为 None，不报错", resolve_category("阿姆斯特朗回旋加速器") is None)
    check("空字符串/None 解析为 None", resolve_category("") is None and resolve_category(None) is None)


def test_translate_degrades_without_key() -> None:
    print("\n== N1：无 DeepSeek Key 时优雅降级 ==")
    import os

    old_key = os.environ.pop("DEEPSEEK_API_KEY", None)
    # translate_nl_query 内部会重新 load_dotenv(.env)——这台机器的 .env 里
    # 真的配置了 Key，仅 pop os.environ 挡不住它被重新加载回来，必须连
    # load_dotenv 本身一起打桩，才能真实测到"没有 Key"这条路径。
    original_load_dotenv = nl_search.load_dotenv
    nl_search.load_dotenv = lambda *args, **kwargs: None
    try:
        structured, note = translate_nl_query("带法兰的轴承座")
        check("无 Key 时翻译结果为 None", structured is None)
        check("无 Key 时给出可读的降级说明", bool(note) and "Key" in note, str(note))
    finally:
        nl_search.load_dotenv = original_load_dotenv
        if old_key is not None:
            os.environ["DEEPSEEK_API_KEY"] = old_key


def test_translate_empty_query() -> None:
    print("\n== N1：空查询直接降级，不发起调用 ==")
    import os

    old_key = os.environ.get("DEEPSEEK_API_KEY")
    os.environ["DEEPSEEK_API_KEY"] = "test-fake-key-for-empty-query-check"
    try:
        structured, note = translate_nl_query("   ")
        check("空查询翻译结果为 None", structured is None)
        check("空查询给出说明", bool(note))
    finally:
        if old_key is None:
            os.environ.pop("DEEPSEEK_API_KEY", None)
        else:
            os.environ["DEEPSEEK_API_KEY"] = old_key


def test_translate_failure_degrades() -> None:
    print("\n== N1：LLM 调用异常时降级，不向上抛出（故障注入） ==")
    import os

    old_key = os.environ.get("DEEPSEEK_API_KEY")
    os.environ["DEEPSEEK_API_KEY"] = "test-fake-key-for-fault-injection"
    original = nl_search._invoke_llm_translation

    def failing(query: str, api_key: str):
        raise TimeoutError("simulated DeepSeek timeout")

    nl_search._invoke_llm_translation = failing
    try:
        structured, note = translate_nl_query("带法兰的轴承座")
        check("调用异常时翻译结果为 None（不抛出）", structured is None)
        check("调用异常时说明文本包含降级信息", bool(note) and "普通文字检索" in note, str(note))
    finally:
        nl_search._invoke_llm_translation = original
        if old_key is None:
            os.environ.pop("DEEPSEEK_API_KEY", None)
        else:
            os.environ["DEEPSEEK_API_KEY"] = old_key


def test_schema_to_structured_query_mapping() -> None:
    print("\n== N1：schema 输出 -> StructuredQuery 的映射逻辑 ==")
    parsed = nl_search._NLQuerySchema(
        part_id="TEACH-CAD-001",
        category="轴承座",
        material="45钢",
        surface_treatment=None,
        keywords="带法兰",
    )
    structured = _to_structured_query(parsed)
    check("图号原样保留", structured.part_id == "TEACH-CAD-001")
    check("类别解析为已知族代码 housing", structured.category == "housing")
    check("材料属性进入 attributes", structured.attributes.get("material") == "45钢")
    check("未提供的表面处理不进入 attributes", "surface_treatment" not in structured.attributes)
    check("关键词原样保留", structured.keywords == "带法兰")

    empty_parsed = nl_search._NLQuerySchema(part_id=None, category=None, material=None, surface_treatment=None, keywords=None)
    empty_structured = _to_structured_query(empty_parsed)
    check(
        "全 null 输出映射为全空结构化查询（不编造默认值）",
        empty_structured == StructuredQuery(part_id=None, category=None, attributes={}, keywords=None, raw_category_label=None),
    )


def test_attribute_matches_against_real_catalog() -> None:
    print("\n== N3：属性精确匹配通道（真实目录，material=45钢 命中 TEACH-CAD-001） ==")
    records = load_cad_catalog()
    matches = _attribute_matches(records, {"material": "45钢"})
    ids = {str(record["part_id"]) for record in matches}
    check("TEACH-CAD-001 被材料属性精确命中", "TEACH-CAD-001" in ids, str(ids))
    check("无属性时返回空列表", _attribute_matches(records, {}) == [])
    no_match = _attribute_matches(records, {"material": "钛合金-不存在的材料"})
    check("不存在的材料值不误命中任何记录", no_match == [])


def test_family_filter_fallback() -> None:
    print("\n== N3：类别硬过滤，路由失败时退化为全库 ==")
    records = load_cad_catalog()
    check("无类别时返回全部候选", len(_family_filtered_candidates(records, None)) == len(records))
    filtered = _family_filtered_candidates(records, "housing")
    check("housing 过滤结果是全库子集且非空", 0 < len(filtered) <= len(records), str(len(filtered)))
    check("过滤结果确实都是 housing 族", all(nl_search.part_family(r) == "housing" for r in filtered))
    bogus = _family_filtered_candidates(records, "not-a-real-family-code")
    check("不存在的族代码空集合退化为全库（不返回空结果）", len(bogus) == len(records))


def test_structured_query_pins_identifier_hit() -> None:
    print("\n== N3：图号结构化查询命中并置顶 TEACH-CAD-001 ==")
    structured = StructuredQuery(part_id="TEACH-CAD-001")
    result = search_by_structured_query(structured, top_k=5)
    check("混合结果非空", len(result.hybrid) > 0)
    if result.hybrid:
        check("TEACH-CAD-001 排在第一位", result.hybrid[0].part_id == "TEACH-CAD-001", result.hybrid[0].part_id)
    check("图号命中不是编造的满分，使用的是 hybrid_retrieve 算出的真实分数", result.hybrid and result.hybrid[0].score > 0)


def test_structured_query_pins_attribute_hit() -> None:
    print("\n== N3：材料属性结构化查询命中并置顶 TEACH-CAD-001 ==")
    structured = StructuredQuery(attributes={"material": "45钢"}, keywords="轴")
    result = search_by_structured_query(structured, top_k=5)
    ids = [hit.part_id for hit in result.hybrid]
    check("TEACH-CAD-001 出现在结果中且排在最前", ids and ids[0] == "TEACH-CAD-001", str(ids))


def test_structured_query_category_filter_narrows_family() -> None:
    print("\n== N3：类别结构化查询把结果限定在对应零件族内 ==")
    structured = StructuredQuery(category="housing", raw_category_label="箱体")
    result = search_by_structured_query(structured, top_k=8)
    check("类别过滤后结果非空", len(result.hybrid) > 0)
    check("families 字段回显了族标签，供 UI 复用现有展示", result.families == ("箱体/支架类零件",), str(result.families))


def test_category_does_not_filter_out_deterministic_hit() -> None:
    """N6 回归：类别推断错误时，确定性命中（属性/图号）不能被静默过滤掉。

    真实缺陷（Q5 黄金集回放首测发现）：TEACH-CAD-001 材料标注 45钢，但几何族
    是 housing（文件名带 "shaft" 不代表几何分类是 shaft）。旧实现先按类别
    （LLM 可能翻成 shaft）硬过滤候选集，再在过滤后的子集里找材料命中——
    类别一旦猜错，正确答案在还没被属性匹配检查到之前就已经被踢出候选集。
    """
    print("\n== N6：类别与属性冲突时，属性命中仍必须置顶（不被类别过滤吞掉） ==")
    conflicting = StructuredQuery(category="shaft", attributes={"material": "45钢"}, raw_category_label="轴类零件")
    result = search_by_structured_query(conflicting, top_k=5)
    ids = [hit.part_id for hit in result.hybrid]
    check(
        "category=shaft 与 material=45钢（TEACH-CAD-001 实际是 housing）冲突时，TEACH-CAD-001 仍置顶",
        ids and ids[0] == "TEACH-CAD-001",
        str(ids),
    )
    check("命中记录带真实 hybrid_retrieve 分数（不是编造的占位分）", result.hybrid[0].score > 0 if result.hybrid else False)

    # 对照组：图号命中同理，不能被类别过滤挡住。
    conflicting_id = StructuredQuery(category="plate", part_id="TEACH-CAD-001", raw_category_label="板件")
    id_result = search_by_structured_query(conflicting_id, top_k=5)
    id_hits = [hit.part_id for hit in id_result.hybrid]
    check(
        "category=plate 与图号=TEACH-CAD-001 冲突时，图号命中仍置顶",
        id_hits and id_hits[0] == "TEACH-CAD-001",
        str(id_hits),
    )


def test_no_regression_in_natural_language_entry() -> None:
    print("\n== 端到端：search_by_natural_language 在无 Key 环境下与普通文字检索结果一致 ==")
    import os

    old_key = os.environ.pop("DEEPSEEK_API_KEY", None)
    original_load_dotenv = nl_search.load_dotenv
    nl_search.load_dotenv = lambda *args, **kwargs: None
    try:
        from machining_unified.services.model_search import search_by_text
        from machining_unified.services.nl_search import search_by_natural_language

        query = "细长轴类零件，用于旋转支承"
        plain = search_by_text(query, top_k=3)
        nl_result, structured, note = search_by_natural_language(query, top_k=3)
        check("未配置 Key 时结构化查询为 None", structured is None)
        check("未配置 Key 时降级说明非空", bool(note))
        check(
            "降级后返回的结果与普通文字检索完全一致（不是另一套逻辑）",
            [hit.part_id for hit in nl_result.hybrid] == [hit.part_id for hit in plain.hybrid],
        )
    finally:
        nl_search.load_dotenv = original_load_dotenv
        if old_key is not None:
            os.environ["DEEPSEEK_API_KEY"] = old_key


def test_nl_checkbox_end_to_end_via_apptest() -> None:
    """真实 AppTest 走通"文字描述 + 勾选自然语言理解"的完整页面路径。

    浏览器自动化工具在这台环境里点不动这个 checkbox（react-aria 的
    Pressable 组件不响应 CDP 合成点击/程序化 dispatchEvent，只有真实
    的用户物理点击才有效，这是自动化工具的已知限制，不是代码缺陷——
    已用 JS 检查过对应的 ``<input>`` 元素确实存在、可聚焦，程序化
    click()/dispatchEvent()/键盘 Space 均无法改变其 checked 状态）。
    改用 Streamlit 官方 AppTest 直接置位 checkbox 并跑真实 app.py，
    这是本项目已经在用的验证方式（test_upload_flows.py /
    test_deepseek_fault_injection.py 同一个模式），能确认的东西比点击
    更多：session_state 写入、UI 渲染分支都在真实页面里跑一遍。

    不在这里假设 DeepSeek Key 是否配置——按这台机器实际的 .env 状态走：
    有 Key 就验证真实翻译路径（成功或该 Key 不支持 structured output
    而失败都算通过，两者都是已处理的分支），没有 Key 就验证降级路径。
    两种分支都必须做到"结果不为空、页面无异常"，这才是这个测试真正要锁的东西。
    """
    print("\n== 端到端：AppTest 勾选“自然语言理解”并提交（按本机真实 .env 状态） ==")
    import sys

    ROOT_LOCAL = Path(__file__).resolve().parents[1]
    APP = ROOT_LOCAL / "app.py"

    from streamlit.testing.v1 import AppTest

    for name in [n for n in sys.modules if n.startswith("machining_unified")]:
        del sys.modules[name]
    at = AppTest.from_file(str(APP), default_timeout=600.0).run(timeout=600.0)

    control = next(item for item in at.segmented_control if item.key == "model_query_mode")
    control.set_value("文字描述")
    at = at.run(timeout=600.0)

    text_area = next(item for item in at.text_area if item.key == "model_text_query")
    text_area.set_value("带法兰的轴承座，45钢材质")
    checkbox = next(item for item in at.checkbox if item.key == "model_nl_enabled")
    checkbox.set_value(True)
    at = at.run(timeout=600.0)

    submit = next(item for item in at.button if "开始模型检索" in (item.label or ""))
    submit.click()
    at = at.run(timeout=600.0)

    messages = [element.value for element in at.exception]
    check("提交后页面无未捕获异常", not messages, "; ".join(messages)[:300])
    state = at.session_state["model_search"]
    check("session_state.model_search 已写入", state is not None)
    if state:
        translated = state.get("nl_structured") is not None
        print(f"    [INFO] 本机翻译结果：{'成功翻译为结构化查询' if translated else '降级为普通文字检索'}")
        if not translated:
            check("降级路径给出了可读说明", bool(state.get("nl_note")), str(state.get("nl_note")))
        check("无论走哪条分支，检索结果都非空", len(state["results"].hybrid) > 0)
    rendered_captions = " ".join(element.value for element in at.caption)
    check(
        "页面渲染出“自然语言”相关提示文案（识别结果或降级说明二选一）",
        "自然语言" in rendered_captions,
        rendered_captions[:200],
    )


def main() -> int:
    test_classification_tree()
    test_translate_degrades_without_key()
    test_translate_empty_query()
    test_translate_failure_degrades()
    test_schema_to_structured_query_mapping()
    test_attribute_matches_against_real_catalog()
    test_family_filter_fallback()
    test_structured_query_pins_identifier_hit()
    test_structured_query_pins_attribute_hit()
    test_structured_query_category_filter_narrows_family()
    test_category_does_not_filter_out_deterministic_hit()
    test_no_regression_in_natural_language_entry()
    test_nl_checkbox_end_to_end_via_apptest()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("自然语言检索回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
