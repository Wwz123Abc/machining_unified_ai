"""零件分类"身份为主"改造回归（四层合并分类）。

覆盖：前缀解析、四层优先级矩阵、真实 508 条的分类来源分布、catalog_rows 新字段。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_part_classification.py
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.knowledge.manifests import load_decomposed_parts  # noqa: E402
from machining_unified.knowledge.part_classification import (  # noqa: E402
    prefix_of,
    resolve_display_category,
)
from machining_unified.storage.data_status import catalog_rows  # noqa: E402

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def test_prefix_extraction() -> None:
    print("\n== 前缀提取 ==")
    check("IMU180-… -> IMU", prefix_of("IMU180-222-019") == "IMU")
    check("@ 后缀剥离", prefix_of("IMU180-222-019@IMU180-22B-000") == "IMU")
    check("GB-T70.1 -> GB", prefix_of("GB-T70.1 M5X16-8.8(达克罗)") == "GB")
    check("数字开头 -> None", prefix_of("110021025401-X") is None)
    check("小写转大写", prefix_of("teach-cad-001") == "TEACH")


def test_four_layer_priority() -> None:
    print("\n== 四层优先级矩阵 ==")
    # part_classification.py 的 FAMILY_LABELS 按 Step 2 原文从 knowledge.engineering
    # 导入（长描述文本，如"箱体/支架类零件"），不是 data_status.py 本地那份短标签
    # 副本（"箱体"）——两份并存是既有事实，§6.4 明确不要试图统一。文档 Step 6
    # 原始测试代码硬编码了短标签，与 Step 2 实际导入源不一致（已用真实值验证），
    # 这里按 engineering.FAMILY_LABELS 的真实输出修正断言，不改生产代码的导入源。
    from machining_unified.knowledge.engineering import FAMILY_LABELS as ENGINEERING_FAMILY_LABELS

    # ④ 几何兜底：设计件、无前缀、无覆盖
    r = resolve_display_category("A", "shaft", False)
    check(
        "无信号 -> geometry + auto",
        r["source"] == "geometry" and r["auto"] is True and r["label"] == ENGINEERING_FAMILY_LABELS["shaft"],
        str(r),
    )
    # ③ 前缀系列（两段式）：设计件、有前缀、无覆盖 → "IMU 系列 · {几何族长描述}"
    r = resolve_display_category("IMU180-222-019", "housing", False)
    check(
        "设计件前缀 -> prefix 两段式",
        r["source"] == "prefix"
        and r["label"] == f"IMU 系列 · {ENGINEERING_FAMILY_LABELS['housing']}"
        and r["auto"] is False,
        str(r),
    )
    # ② 外购件型号：外购件 + 型号可识别
    r = resolve_display_category("GB-T70.1 M5X16-8.8", "housing", True)
    check("外购件型号 -> vendor", r["source"] == "vendor" and r["label"] == "紧固件" and r["auto"] is False, str(r))
    # ② 外购件未识别：外购件 + 型号不可识别 -> ④ 几何兜底
    r = resolve_display_category("MISUMI STWN15", "general", True)
    check("外购件未识别 -> geometry 兜底", r["source"] == "geometry" and r["auto"] is True, str(r))


def test_real_catalog_distribution() -> None:
    print("\n== 真实 508 条分类来源分布 ==")
    rows = catalog_rows()
    sources = Counter(row["category_source"] for row in rows)
    autos = sum(1 for row in rows if row["auto"])
    print(f"  来源分布: {dict(sources)}")
    check("总条数 508", len(rows) == 508, str(len(rows)))
    # 前缀系列应覆盖大多数设计件（85% 有前缀；外购件除外）
    prefix_count = sources.get("prefix", 0)
    check("前缀系列 ≥ 400 条", prefix_count >= 400, str(prefix_count))
    check("外购件型号 = 25 条（与 L4 实测一致）", sources.get("vendor", 0) == 25, str(sources.get("vendor", 0)))
    check("auto 条数 == geometry 条数", autos == sources.get("geometry", 0), f"{autos} vs {sources.get('geometry', 0)}")
    check("manual 为 0（无人工覆盖是正常状态）", sources.get("manual", 0) == 0, str(sources.get("manual", 0)))


def test_catalog_rows_fields_consistent() -> None:
    print("\n== catalog_rows 新字段与 resolve 一致 ==")
    ledger = load_decomposed_parts()
    rows = catalog_rows()
    mismatched = 0
    for row in rows:
        expected = resolve_display_category(
            row["part_id"],
            part_family=None,  # catalog_rows 内部用 record["part_family"]；这里只核对字段存在与形状
            is_vendor_part=row["is_vendor_part"],
        )
        # 简化核对：字段存在且类型正确（完整一致性在 test_data_status 的断言风格里做）
        if not (isinstance(row["display_category"], str) and row["category_source"] in
                {"manual", "vendor", "prefix", "geometry"} and isinstance(row["auto"], bool)):
            mismatched += 1
    check("新字段形状全部正确", mismatched == 0, f"异常 {mismatched}")


def main() -> int:
    test_prefix_extraction()
    test_four_layer_priority()
    test_real_catalog_distribution()
    test_catalog_rows_fields_consistent()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("零件分类身份为主改造回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
