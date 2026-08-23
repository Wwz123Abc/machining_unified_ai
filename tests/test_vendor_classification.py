"""外购件二级类别识别回归（工业化计划 L4 第一步）。

覆盖：规则表加载、真实 63 个外购件的分类结果与人工核实过的期望值一致、
未识别的记录如实返回 ``None`` 而不是编造类别、`catalog_rows()` 只对
`is_vendor_part=True` 的记录计算这个字段。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_vendor_classification.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.knowledge.vendor_classification import (  # noqa: E402
    classify_vendor_part,
    vendor_category_options,
)
from machining_unified.storage.data_status import catalog_rows  # noqa: E402

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def test_known_patterns_classify_correctly() -> None:
    print("\n== 已核实的品牌/型号特征，分类结果必须匹配 ==")
    cases = [
        ("GB-T70.1 M5X16-8.8(达克罗)-GB-T70.1 M5X16-8.8(达克罗)", "紧固件"),
        ("JIS-B1174 M2.5X6-8.8-Zn", "紧固件"),
        ("SKF-6205-2RSH", "轴承"),
        ("MISUMI B693ZZ", "轴承"),
        ("Hiwin MGN15H2R500Z0CII (E=10)", "直线导轨/滑块"),
        ("MGN15H滑块", "直线导轨/滑块"),
        ("ELATECH ST32HTD5M-25-D12-(NSK-6901ZZ)", "同步带/带轮"),
        ("干涉加长复件 复件 HABASIT T5-S-02AA6x25-366-10", "同步带/带轮"),
        ("R20-10K3-FSC丝杆", "丝杆/螺母"),
        ("R20-10K3-FSC螺母9.119.15", "丝杆/螺母"),
        ("SMC AS1201F-M5-06A", "气动元件"),
    ]
    for part_id, expected in cases:
        actual = classify_vendor_part(part_id)
        check(f"{part_id!r} -> {expected}", actual == expected, f"实际：{actual!r}")


def test_unrecognized_names_stay_unclassified() -> None:
    print("\n== 规则覆盖不到的型号如实返回 None，不瞎猜 ==")
    cases = ["怡合达 DBM61-D39-d16-e20", "MISUMI STWN15", "A", "-HFV02-58-001"]
    for part_id in cases:
        actual = classify_vendor_part(part_id)
        check(f"{part_id!r} -> None（未识别）", actual is None, f"实际：{actual!r}")


def test_vendor_category_options_are_sorted_unique() -> None:
    print("\n== vendor_category_options：规则表里定义的类别去重排序 ==")
    options = vendor_category_options()
    check("非空", len(options) > 0, str(options))
    check("无重复", len(options) == len(set(options)), str(options))
    check("已排序", options == sorted(options), str(options))


def test_real_catalog_classification_coverage() -> None:
    print("\n== 真实目录：外购件分类覆盖率与人工核实过的数字一致 ==")
    rows = catalog_rows()
    vendor_rows = [row for row in rows if row["is_vendor_part"]]
    if not check("目录里存在外购件记录", len(vendor_rows) > 0):
        return
    classified = [row for row in vendor_rows if row["vendor_category"] is not None]
    unclassified = [row for row in vendor_rows if row["vendor_category"] is None]
    check(
        "外购件总数与已知台账一致（63 条，2026-08-21 实测）",
        len(vendor_rows) == 63,
        str(len(vendor_rows)),
    )
    check(
        "已识别类别数与人工核实过的规则表结果一致（25 条：紧固件11+同步带5+轴承4+导轨2+丝杆螺母2+气动1）",
        len(classified) == 25,
        f"实际 {len(classified)} 条：{sorted(row['vendor_category'] for row in classified)}",
    )
    check(
        "未识别记录数量与已知值一致（38 条，主要是缺乏公开型号规律的怡合达/MISUMI 记录）",
        len(unclassified) == 38,
        str(len(unclassified)),
    )
    check(
        "非外购件记录恒为 None（这个维度对设计件不适用，不是漏判）",
        all(row["vendor_category"] is None for row in rows if not row["is_vendor_part"]),
    )


def main() -> int:
    test_known_patterns_classify_correctly()
    test_unrecognized_names_stay_unclassified()
    test_vendor_category_options_are_sorted_unique()
    test_real_catalog_classification_coverage()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("外购件二级类别识别回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
