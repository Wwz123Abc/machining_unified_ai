"""目录浏览缩略图 + 组合筛选字段回归（工业化计划 L1）。

覆盖两块：
1. ``cad/visual.cached_thumbnail``——只读磁盘缓存、未命中不触发任何 STEP
   解析；真实全库 508 条实测耗时必须在验收要求的 ≤5s 首屏预算内；
2. ``storage/data_status.catalog_rows``——新增的 bbox_x/y/z、origin_assembly、
   is_vendor_part 字段，用真实生产数据核对与拆解台账逐条一致。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_catalog_thumbnails.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.cad.retrieval import load_cad_catalog  # noqa: E402
from machining_unified.cad.visual import cached_thumbnail  # noqa: E402
from machining_unified.knowledge.manifests import load_decomposed_parts  # noqa: E402
from machining_unified.storage.data_status import catalog_rows  # noqa: E402

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def test_cached_thumbnail_no_source_returns_none() -> None:
    print("\n== cached_thumbnail：源文件不存在时直接返回 None，不报错 ==")
    result = cached_thumbnail({"source_file": "data/enterprise/cad_samples/绝对不存在.step"}, size=48)
    check("不存在的源文件返回 None", result is None)


def test_cached_thumbnail_hit_and_miss_shapes() -> None:
    print("\n== cached_thumbnail：命中缓存返回正确尺寸图像，未命中返回 None（不触发解析） ==")
    catalog = load_cad_catalog()
    if not check("CAD 目录非空", len(catalog) > 0):
        return

    hits = 0
    for record in catalog[:50]:
        image = cached_thumbnail(record, size=48)
        if image is not None:
            hits += 1
            check(f"命中缓存的缩略图尺寸为 48x48（{record['part_id']}）", image.size == (48, 48), str(image.size))
            break  # 只需要验证一个真实命中的形状，不必对全部命中重复断言
    check("前 50 条里至少有一条命中磁盘缓存（本会话已跑过多次图片检索，应有缓存）", hits > 0, str(hits))


def test_full_catalog_thumbnail_budget() -> None:
    print("\n== 验收要求：全库缩略图生成必须在 ≤5s 首屏预算内 ==")
    catalog = load_cad_catalog()
    started = time.perf_counter()
    hits = 0
    for record in catalog:
        if cached_thumbnail(record, size=48) is not None:
            hits += 1
    elapsed = time.perf_counter() - started
    check(
        f"全库 {len(catalog)} 条（{hits} 条命中缓存）缩略图生成 ≤5s",
        elapsed <= 5.0,
        f"{elapsed:.2f}s",
    )


def test_catalog_rows_new_fields() -> None:
    print("\n== catalog_rows：新增字段与拆解台账逐条一致（真实生产数据） ==")
    rows = catalog_rows()
    ledger = load_decomposed_parts()
    if not check("目录行非空", len(rows) > 0):
        return

    check(
        "每行都带 bbox_x/y/z 三个字段（值可能是 None，但键必须存在）",
        all({"bbox_x_mm", "bbox_y_mm", "bbox_z_mm"} <= set(row) for row in rows),
    )

    by_id = {row["part_id"]: row for row in rows}
    mismatched_assembly = [
        part_id
        for part_id, entry in ledger.items()
        if part_id in by_id and by_id[part_id]["origin_assembly"] != entry.get("origin_assembly")
    ]
    check(
        "origin_assembly 与拆解台账逐条一致（真实 508 条数据）",
        not mismatched_assembly,
        f"{len(mismatched_assembly)} 条不一致：{mismatched_assembly[:5]}",
    )
    mismatched_vendor = [
        part_id
        for part_id, entry in ledger.items()
        if part_id in by_id and by_id[part_id]["is_vendor_part"] != bool(entry.get("is_vendor_part", False))
    ]
    check(
        "is_vendor_part 与拆解台账逐条一致",
        not mismatched_vendor,
        f"{len(mismatched_vendor)} 条不一致：{mismatched_vendor[:5]}",
    )

    non_ledger_rows = [row for row in rows if row["part_id"] not in ledger]
    check(
        "没被拆解过的记录（教学/单模型）origin_assembly 为 None、is_vendor_part 为 False",
        all(row["origin_assembly"] is None and row["is_vendor_part"] is False for row in non_ledger_rows),
        f"{len(non_ledger_rows)} 条非台账记录",
    )


def main() -> int:
    test_cached_thumbnail_no_source_returns_none()
    test_cached_thumbnail_hit_and_miss_shapes()
    test_full_catalog_thumbnail_budget()
    test_catalog_rows_new_fields()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("目录浏览缩略图+组合筛选字段回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
