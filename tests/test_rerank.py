"""LLM 重排与追问回归（工业化计划 N4）。

覆盖：降级三条路径（无 Key/空查询/候选为空/调用异常）+ 故障注入、
防幻觉兜底（丢弃候选之外的 part_id、丢弃重复引用、遗漏的候选按原序补回）、
追问路径拒绝空问题、真实 DeepSeek 调用（有把握时给出排序理由、
信息不足时真实追问）。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_rerank.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.dto import HybridHit  # noqa: E402
from machining_unified.services import rerank as rerank_module  # noqa: E402
from machining_unified.services.rerank import (  # noqa: E402
    _RerankResponseSchema,
    _RerankedItemSchema,
    rerank_with_llm,
)

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def _fake_hit(part_id: str, score: float = 0.5) -> HybridHit:
    return HybridHit(
        part_id=part_id,
        family_label="轴类零件",
        score=score,
        vector_score=score,
        lexical_score=score,
        ensemble_score=score,
        family_prior=score,
        evidence=("Chroma 向量",),
        functions=("传递转矩",),
        source_file=f"data/enterprise/cad_samples/{part_id}.step",
        retrieval_warning=None,
    )


def test_empty_candidates_degrades() -> None:
    print("\n== 降级：候选为空直接返回，不发起任何调用 ==")
    result = rerank_with_llm("随便什么查询", ())
    check("候选为空时不需要澄清", result.needs_clarification is False)
    check("候选为空时 ranked 为空", result.ranked == ())
    check("候选为空给出说明", bool(result.degraded_reason), str(result.degraded_reason))


def test_no_key_degrades_to_identity_order() -> None:
    print("\n== 降级：无 DeepSeek Key 时退回原始顺序 ==")
    import os

    old_key = os.environ.pop("DEEPSEEK_API_KEY", None)
    original_load_dotenv = rerank_module.load_dotenv
    rerank_module.load_dotenv = lambda *args, **kwargs: None
    try:
        hits = (_fake_hit("A", 0.9), _fake_hit("B", 0.5))
        result = rerank_with_llm("查询", hits)
        check("无 Key 时不需要澄清", result.needs_clarification is False)
        check("无 Key 时保持原始顺序", tuple(item.part_id for item in result.ranked) == ("A", "B"))
        check("无 Key 时理由为空字符串（不编造理由）", all(item.reason == "" for item in result.ranked))
        check("无 Key 给出降级说明", bool(result.degraded_reason) and "Key" in result.degraded_reason, str(result.degraded_reason))
    finally:
        rerank_module.load_dotenv = original_load_dotenv
        if old_key is not None:
            os.environ["DEEPSEEK_API_KEY"] = old_key


def test_empty_query_degrades() -> None:
    print("\n== 降级：空查询直接退回原始顺序，不发起调用 ==")
    import os

    old_key = os.environ.get("DEEPSEEK_API_KEY")
    os.environ["DEEPSEEK_API_KEY"] = "test-fake-key-for-empty-query"
    try:
        hits = (_fake_hit("A"),)
        result = rerank_with_llm("   ", hits)
        check("空查询不需要澄清", result.needs_clarification is False)
        check("空查询给出降级说明", bool(result.degraded_reason))
    finally:
        if old_key is None:
            os.environ.pop("DEEPSEEK_API_KEY", None)
        else:
            os.environ["DEEPSEEK_API_KEY"] = old_key


def test_llm_failure_degrades() -> None:
    print("\n== 降级：LLM 调用异常时退回原始顺序（故障注入） ==")
    import os

    old_key = os.environ.get("DEEPSEEK_API_KEY")
    os.environ["DEEPSEEK_API_KEY"] = "test-fake-key-for-fault-injection"
    original = rerank_module._invoke_rerank_llm

    def failing(query, candidates_text, api_key):
        raise TimeoutError("simulated DeepSeek timeout")

    rerank_module._invoke_rerank_llm = failing
    try:
        hits = (_fake_hit("A"), _fake_hit("B"))
        result = rerank_with_llm("查询", hits)
        check("调用异常时不需要澄清（直接降级）", result.needs_clarification is False)
        check("调用异常时保持原始顺序", tuple(item.part_id for item in result.ranked) == ("A", "B"))
        check("调用异常给出降级说明", bool(result.degraded_reason) and "重排失败" in result.degraded_reason, str(result.degraded_reason))
    finally:
        rerank_module._invoke_rerank_llm = original
        if old_key is None:
            os.environ.pop("DEEPSEEK_API_KEY", None)
        else:
            os.environ["DEEPSEEK_API_KEY"] = old_key


def test_anti_hallucination_guards() -> None:
    print("\n== 防幻觉兜底：丢弃候选外的 part_id / 重复引用 / 补回遗漏候选 ==")
    import os

    old_key = os.environ.get("DEEPSEEK_API_KEY")
    os.environ["DEEPSEEK_API_KEY"] = "test-fake-key-for-hallucination-guard"
    original = rerank_module._invoke_rerank_llm

    def fake_response(query, candidates_text, api_key):
        return _RerankResponseSchema(
            needs_clarification=False,
            clarification_question=None,
            ranked=[
                _RerankedItemSchema(part_id="B", reason="真实候选，理由真实"),
                _RerankedItemSchema(part_id="不存在的幻觉零件", reason="编造的候选，应被丢弃"),
                _RerankedItemSchema(part_id="B", reason="重复引用同一个，应被丢弃"),
                # "A" 完全没被提到，应该按原始顺序补回到末尾。
            ],
        )

    rerank_module._invoke_rerank_llm = fake_response
    try:
        hits = (_fake_hit("A"), _fake_hit("B"), _fake_hit("C"))
        result = rerank_with_llm("查询", hits)
        ids = [item.part_id for item in result.ranked]
        check("幻觉出的 part_id 被丢弃，不出现在结果里", "不存在的幻觉零件" not in ids, str(ids))
        check("重复引用只保留一次", ids.count("B") == 1, str(ids))
        check("被 LLM 提到的候选排在前面", ids[0] == "B", str(ids))
        check("遗漏的候选（A、C）按原始顺序补回，不丢失真实候选", set(ids) == {"A", "B", "C"}, str(ids))
        b_item = next(item for item in result.ranked if item.part_id == "B")
        check("真实引用的候选带上了 LLM 给出的理由", b_item.reason == "真实候选，理由真实")
        missing_item = next(item for item in result.ranked if item.part_id == "A")
        check("补回的候选理由注明未获得 LLM 排序", "未获得" in missing_item.reason, missing_item.reason)
    finally:
        rerank_module._invoke_rerank_llm = original
        if old_key is None:
            os.environ.pop("DEEPSEEK_API_KEY", None)
        else:
            os.environ["DEEPSEEK_API_KEY"] = old_key


def test_clarification_without_question_degrades() -> None:
    print("\n== 追问路径：needs_clarification=True 但问题为空时，视为重排失败降级 ==")
    import os

    old_key = os.environ.get("DEEPSEEK_API_KEY")
    os.environ["DEEPSEEK_API_KEY"] = "test-fake-key-for-empty-clarification"
    original = rerank_module._invoke_rerank_llm

    def fake_response(query, candidates_text, api_key):
        return _RerankResponseSchema(needs_clarification=True, clarification_question="   ", ranked=[])

    rerank_module._invoke_rerank_llm = fake_response
    try:
        hits = (_fake_hit("A"),)
        result = rerank_with_llm("查询", hits)
        check("空问题的追问被当作降级，不是真的挂起追问", result.needs_clarification is False)
        check("降级到原始顺序", tuple(item.part_id for item in result.ranked) == ("A",))
    finally:
        rerank_module._invoke_rerank_llm = original
        if old_key is None:
            os.environ.pop("DEEPSEEK_API_KEY", None)
        else:
            os.environ["DEEPSEEK_API_KEY"] = old_key


def test_real_llm_ranks_direct_part_id_query() -> None:
    print("\n== 真实调用：图号精确查询有把握排序，给出真实理由 ==")
    from machining_unified.services.model_search import search_by_text

    results = search_by_text("TEACH-CAD-001", top_k=5)
    if not check("真实检索返回候选", len(results.hybrid) > 0, str(len(results.hybrid))):
        return
    result = rerank_with_llm("TEACH-CAD-001", results.hybrid)
    check("图号精确查询不需要追问", result.needs_clarification is False, str(result.clarification_question))
    check("真实重排未降级", result.degraded_reason is None, str(result.degraded_reason))
    if result.ranked:
        check("查询目标本身排在第一位", result.ranked[0].part_id == "TEACH-CAD-001", result.ranked[0].part_id)
        check("每条结果都带非空理由", all(item.reason.strip() for item in result.ranked), str([item.reason for item in result.ranked]))
        check(
            "结果里的分数是真实 hybrid_retrieve 分数（未被 LLM 篡改）",
            all(item.hit.score == next(h.score for h in results.hybrid if h.part_id == item.part_id) for item in result.ranked),
        )


def test_real_llm_handles_underspecified_query_without_degrading() -> None:
    print("\n== 真实调用：候选缺乏区分信息（材料/尺寸未标注）时不降级——追问或诚实排序二选一 ==")
    from machining_unified.services.model_search import search_by_text

    # 这台环境的目录里材料/尺寸标注覆盖率只有 0.6%（见 CLAUDE.md），对大多数
    # 候选而言查询里点名的区分信息确实拿不到。真实 LLM 在这种情况下走哪条
    # 分支（追问，或者干脆基于能拿到的证据诚实排序）不是这条测试该锁死的
    # 行为——同一次真实调用在温度=0 下也不保证逐字复现，锁死某一个具体分支
    # 只会做出一个偶发失败的测试。真正该守住的不变量是"两条分支都必须是
    # 真实结果，不能是因为调用失败/无 Key 而悄悄退化成的原始顺序"。
    query = "45钢材质的传动轴，直径大约30mm"
    results = search_by_text(query, top_k=5)
    if not check("真实检索返回候选", len(results.hybrid) > 0, str(len(results.hybrid))):
        return
    result = rerank_with_llm(query, results.hybrid)
    check("真实调用没有降级（无 Key/调用失败等）", result.degraded_reason is None, str(result.degraded_reason))
    if result.needs_clarification:
        check("走追问分支时给出了具体问题", bool(result.clarification_question) and len(result.clarification_question) > 5, str(result.clarification_question))
        check("追问状态下 ranked 为空（不同时给一个可能不可靠的排序）", result.ranked == ())
    else:
        check("走排序分支时确实给出了候选", len(result.ranked) > 0)
        check("走排序分支时每条结果都带非空理由", all(item.reason.strip() for item in result.ranked), str([item.reason for item in result.ranked]))


def main() -> int:
    test_empty_candidates_degrades()
    test_no_key_degrades_to_identity_order()
    test_empty_query_degrades()
    test_llm_failure_degrades()
    test_anti_hallucination_guards()
    test_clarification_without_question_degrades()
    test_real_llm_ranks_direct_part_id_query()
    test_real_llm_handles_underspecified_query_without_degrading()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("LLM 重排与追问回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
