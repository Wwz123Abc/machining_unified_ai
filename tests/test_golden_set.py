"""黄金集回放骨架回归（工业化计划 Q5）。

覆盖三块：schema 校验（含"空集/文件不存在可正常运行"这条硬性要求）、
回放逻辑的纯计算部分（Recall@K/MRR/负例命中率，构造样例验证公式本身）、
真实样例集端到端回放（``tests/fixtures/nl_golden_set_sample.json``，
6 条覆盖全部 5 种 query_type 的真实可验证样例，不是本骨架的正式黄金集——
正式黄金集由 Q1/N5 的人工标注提供）。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_golden_set.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.services.golden_set import (  # noqa: E402
    GoldenQuery,
    GoldenSet,
    load_golden_set,
    replay_golden_set,
)

SAMPLE_PATH = ROOT / "tests/fixtures/nl_golden_set_sample.json"

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def test_missing_file_is_empty_set_not_error() -> None:
    print("\n== schema：文件不存在 -> 空集，不是错误（骨架的硬性要求） ==")
    golden, error = load_golden_set(ROOT / "data/runtime/_definitely_does_not_exist.json")
    check("不存在的文件不报错", error is None, str(error))
    check("返回空查询列表", golden.queries == [])


def test_invalid_json_reports_error() -> None:
    print("\n== schema：非法 JSON 明确报错，不是静默返回空集 ==")
    tmp_path = ROOT / "data/runtime/_test_golden_set_invalid.json"
    tmp_path.write_text("这不是合法 JSON {{{", encoding="utf-8")
    try:
        golden, error = load_golden_set(tmp_path)
        check("非法 JSON 返回明确错误", error is not None, str(error))
        check("出错时查询列表仍是空的（不是半解析状态）", golden.queries == [])
    finally:
        tmp_path.unlink(missing_ok=True)


def test_schema_violations_reported() -> None:
    print("\n== schema：缺字段/非法 query_type 均被拒绝 ==")
    tmp_path = ROOT / "data/runtime/_test_golden_set_bad_schema.json"
    try:
        tmp_path.write_text(json.dumps({"queries": [{"query": "缺 expected_part_ids"}]}), encoding="utf-8")
        _, error = load_golden_set(tmp_path)
        check("缺必填字段被拒绝", error is not None, str(error))

        tmp_path.write_text(
            json.dumps({"queries": [{"query": "x", "expected_part_ids": ["A"], "query_type": "not-a-real-type"}]}),
            encoding="utf-8",
        )
        _, error = load_golden_set(tmp_path)
        check("query_type 不在五个枚举值内被拒绝", error is not None, str(error))

        tmp_path.write_text(
            json.dumps({"queries": [{"query": "x", "expected_part_ids": [], "query_type": "part_id"}]}),
            encoding="utf-8",
        )
        _, error = load_golden_set(tmp_path)
        check("expected_part_ids 为空列表被拒绝（至少要有一个正确答案）", error is not None, str(error))
    finally:
        tmp_path.unlink(missing_ok=True)


def test_replay_on_empty_set_runs_cleanly() -> None:
    print("\n== 回放：空集可正常运行，输出全零报告（骨架自验证） ==")
    report = replay_golden_set(GoldenSet(queries=[]), top_k=10)
    check("query_count 为 0", report["query_count"] == 0)
    check("三个分支的整体指标都存在且 query_count=0", all(m["query_count"] == 0 for m in report["overall"].values()))
    check("分层报告为空字典（没有任何 query_type 出现过）", report["by_query_type"]["hybrid"] == {})
    check("没有跳过项", report["skipped"] == [])


def test_scoring_formulas_on_constructed_ranking() -> None:
    print("\n== 打分公式：构造排序列表验证 Recall@K / MRR / 负例命中 ==")
    from machining_unified.services.golden_set import _recall_at_k, _reciprocal_rank, _negative_hit

    ranked = ["X", "Y", "A", "Z"]
    check("A 排第 3 位，MRR = 1/3", _reciprocal_rank(ranked, {"A"}) == 1 / 3)
    check("期望列表里的都没出现，MRR = 0", _reciprocal_rank(ranked, {"NOT-THERE"}) == 0.0)
    check("2 个期望里命中 1 个，recall = 0.5", _recall_at_k(ranked, {"A", "NOT-THERE"}) == 0.5)
    check("负例出现在结果里，negative_hit = True", _negative_hit(ranked, {"Y"}) is True)
    check("负例没出现在结果里，negative_hit = False", _negative_hit(ranked, {"NOT-THERE"}) is False)
    check("没有负例时 negative_hit 恒为 False", _negative_hit(ranked, set()) is False)


def test_replay_on_real_sample_set() -> None:
    print("\n== 回放：真实样例集端到端（真实检索引擎，不跳 NL 分支） ==")
    if not check("样例集文件存在", SAMPLE_PATH.is_file(), str(SAMPLE_PATH)):
        return
    golden, error = load_golden_set(SAMPLE_PATH)
    check("样例集 schema 校验通过", error is None, str(error))
    check("样例集含 6 条查询，覆盖 5 种 query_type", len(golden.queries) == 6, str(len(golden.queries)))

    report = replay_golden_set(golden, top_k=10, include_nl_branch=False)
    check("查询总数与样例集一致", report["query_count"] == 6)
    check("没有查询被跳过（检索引擎正常处理了全部样例）", report["skipped"] == [], str(report["skipped"]))
    check("hybrid/semantic 两个分支都有整体指标", set(report["overall"]) == {"hybrid", "semantic"})
    check("NL 分支被跳过时不出现在报告里", "nl" not in report["overall"])

    check("分层报告覆盖全部 5 种 query_type（hybrid 分支）", set(report["by_query_type"]["hybrid"]) == {"part_id", "material", "category", "shape", "function"}, str(set(report["by_query_type"]["hybrid"])))

    part_id_metrics = report["by_query_type"]["hybrid"]["part_id"]
    check(
        "图号快速通道样例（TEACH-CAD-001 精确查图号）hybrid 分支 Recall@10=100%（置顶机制生效）",
        part_id_metrics["recall_at_k"] == 1.0,
        str(part_id_metrics),
    )
    check(
        "图号样例的负例（TEACH-CAD-002/003）未出现在结果里",
        part_id_metrics["negative_hit_rate"] == 0.0,
        str(part_id_metrics),
    )


def test_replay_includes_real_nl_branch() -> None:
    print("\n== 回放：NL 分支真实跑通（真实 DeepSeek 调用，单条查询控制成本） ==")
    single = GoldenSet(
        queries=[
            GoldenQuery(
                query="TEACH-CAD-001",
                expected_part_ids=["TEACH-CAD-001"],
                query_type="part_id",
                negative_part_ids=[],
            )
        ]
    )
    report = replay_golden_set(single, top_k=10, include_nl_branch=True)
    check("三个分支都出现在报告里（含 nl）", set(report["overall"]) == {"hybrid", "semantic", "nl"}, str(set(report["overall"])))
    check("NL 分支没有抛异常被跳过", report["skipped"] == [], str(report["skipped"]))
    check("NL 分支对图号查询也能算出指标（不管翻译是否成功都会返回排序结果）", report["overall"]["nl"]["query_count"] == 1)


def test_cli_runs_on_missing_file() -> None:
    print("\n== CLI：默认路径不存在时可正常运行（骨架的硬性验收要求） ==")
    import subprocess

    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/replay_nl_golden_set.py"), "--path", str(ROOT / "data/runtime/_cli_missing_test.json")],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"},
        timeout=120,
    )
    check("退出码为 0", result.returncode == 0, str(result.returncode))
    check("提示文件不存在、按空集运行", "按空集运行" in result.stdout, result.stdout[-300:])


def main() -> int:
    test_missing_file_is_empty_set_not_error()
    test_invalid_json_reports_error()
    test_schema_violations_reported()
    test_replay_on_empty_set_runs_cleanly()
    test_scoring_formulas_on_constructed_ranking()
    test_replay_on_real_sample_set()
    test_replay_includes_real_nl_branch()
    test_cli_runs_on_missing_file()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("黄金集回放骨架回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
