"""目录数据血缘回归（工业化计划 D6）：imported_at 延续、imported_by 标注、
assembly_of 事实来源。

用真实 STEP 文件（教学样本，体积小、解析快）在临时目录里跑两次
``build_catalog()``，证明"重建目录不会刷新已存在记录的首次导入时间"——
这是 imported_at 与 updated_at 的核心区别，也是这条门禁要守住的不变量。
不在生产 508 条数据上跑（那需要完整重新解析，耗时到分钟级，验证一个
字段延续逻辑不值得这个代价）。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_catalog_lineage.py
"""

from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.build_cad_catalog import build_catalog  # noqa: E402

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def main() -> int:
    source_a = ROOT / "data/enterprise/cad_samples/TEACH-CAD-001_shaft_keyway.step"
    source_b = ROOT / "data/enterprise/cad_samples/TEACH-CAD-002_thin_wall_sleeve.step"
    if not check("测试用教学样本存在", source_a.is_file() and source_b.is_file()):
        return 1

    # build_cad_catalog.py 要求样本目录在项目根之下（source_file 存的是
    # 项目相对路径），不能用 OS 临时目录；测试结束在 finally 里清理干净。
    sample_dir = ROOT / "data/enterprise/cad_samples/_test_lineage_tmp"
    if sample_dir.exists():
        shutil.rmtree(sample_dir)
    sample_dir.mkdir(parents=True)
    try:
        shutil.copy(source_a, sample_dir / source_a.name)

        print("\n== 1. 首次构建：没有历史记录，全部盖当前时间 ==")
        records_first, _ = build_catalog(sample_dir=sample_dir, previous_imported_at=None)
        check("构建出 1 条记录", len(records_first) == 1, str(len(records_first)))
        first_record = records_first[0]
        check("imported_at 已填充", bool(first_record.get("imported_at")))
        check("imported_by 标注为 build_cad_catalog.py", first_record.get("imported_by") == "build_cad_catalog.py")
        check("非拆解件 assembly_of 为 None", first_record.get("assembly_of") is None)
        first_imported_at = first_record["imported_at"]

        # 真实系统里两次构建之间通常隔着分钟到小时；这里睡一秒制造可观测的
        # 时间差，用来证明"延续"不是恰好时间戳撞车导致的假阳性。
        time.sleep(1.1)

        print("\n== 2. 第二次构建：同一个 part_id 应延续 imported_at，不刷新 ==")
        previous_map = {str(r["part_id"]): str(r["imported_at"]) for r in records_first}
        records_second, _ = build_catalog(sample_dir=sample_dir, previous_imported_at=previous_map)
        second_record = records_second[0]
        check(
            "imported_at 与首次构建完全一致（没有被刷新成现在）",
            second_record["imported_at"] == first_imported_at,
            f"{second_record['imported_at']} vs {first_imported_at}",
        )
        check(
            "updated_at 确实往前走了（对照组：这个字段就该每次都刷新）",
            second_record["updated_at"] != first_record["updated_at"],
            f"{second_record['updated_at']} vs {first_record['updated_at']}",
        )

        print("\n== 3. 第二次构建同时新增一个文件：新 part_id 应该盖当前时间，不是 None/复用旧值 ==")
        shutil.copy(source_b, sample_dir / source_b.name)
        records_third, _ = build_catalog(sample_dir=sample_dir, previous_imported_at=previous_map)
        check("构建出 2 条记录", len(records_third) == 2, str(len(records_third)))
        by_part_id = {str(r["part_id"]): r for r in records_third}
        original_part_id = first_record["part_id"]
        new_records = [r for pid, r in by_part_id.items() if pid != original_part_id]
        check("新增了 1 条新记录", len(new_records) == 1, str(len(new_records)))
        if new_records:
            check(
                "新记录的 imported_at 不等于老记录（不是误延续）",
                new_records[0]["imported_at"] != first_imported_at,
                f"{new_records[0]['imported_at']} vs {first_imported_at}",
            )
        check(
            "老记录在第三次构建里仍然延续原始 imported_at",
            by_part_id[original_part_id]["imported_at"] == first_imported_at,
        )
    finally:
        shutil.rmtree(sample_dir, ignore_errors=True)

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("目录数据血缘回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
