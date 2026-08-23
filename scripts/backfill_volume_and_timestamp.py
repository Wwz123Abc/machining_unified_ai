"""D4 一次性回填：给现有 CAD 目录补 ``features.volume_mm3`` 与顶层 ``updated_at``。

与 ``migrate_catalog_schema.py`` 的通用字段迁移不同，体积需要重新读一遍
STEP 文件、跑一次 OCP 体积计算——不是纯 JSON 字段搬运，因此单独成脚本，
不进通用迁移逻辑。``updated_at`` 不需要几何，任何记录都能直接盖时间戳。

用法::

    python scripts/backfill_volume_and_timestamp.py --dry-run          # 只统计
    python scripts/backfill_volume_and_timestamp.py --limit 5          # 只处理前 5 条，冒烟测试
    python scripts/backfill_volume_and_timestamp.py                    # 全量回填

只对 ``geometry_confidence == "high"``（真实 OCP 解析过）的记录计算体积；
文本降级路径的记录没有可信几何，体积保持 ``None``，但仍会补上 ``updated_at``
和 ``schema_version``。单个文件解析失败不影响其它记录——记成 warning，
体积留空，继续处理下一条，最后汇总失败清单。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.cad.extraction import compute_volume_mm3  # noqa: E402
from machining_unified.config.logging_setup import configure_logging  # noqa: E402
from machining_unified.config.paths import CAD_CATALOG_PATH, PROJECT_ROOT  # noqa: E402
from scripts.build_cad_catalog import CATALOG_SCHEMA_VERSION  # noqa: E402

logger = configure_logging()

# noinspection PyUnresolvedReferences,PyPackageRequirements
from OCP.IFSelect import IFSelect_RetDone  # noqa: E402
# noinspection PyUnresolvedReferences,PyPackageRequirements
from OCP.STEPControl import STEPControl_Reader  # noqa: E402
# noinspection PyUnresolvedReferences,PyPackageRequirements
from OCP.Standard import Standard_Failure  # noqa: E402


def _read_volume(source_file: str) -> float | None:
    path = PROJECT_ROOT / source_file
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone or reader.TransferRoots() == 0:
        raise ValueError(f"STEP 读取失败：{source_file}")
    shape = reader.OneShape()
    if shape.IsNull():
        raise ValueError(f"STEP 转换后为空几何体：{source_file}")
    return compute_volume_mm3(shape)


def main() -> int:
    parser = argparse.ArgumentParser(description="回填 CAD 目录的体积与更新时间字段")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不落盘")
    parser.add_argument("--limit", type=int, default=None, help="只处理前 N 条（冒烟测试用）")
    args = parser.parse_args()

    if not CAD_CATALOG_PATH.is_file():
        print(f"目录不存在：{CAD_CATALOG_PATH}", file=sys.stderr)
        return 1

    records: list[dict[str, Any]] = json.loads(CAD_CATALOG_PATH.read_text(encoding="utf-8"))
    original_count = len(records)
    targets = records[: args.limit] if args.limit is not None else records

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    computed = 0
    skipped_low_confidence = 0
    failures: list[str] = []
    started = time.perf_counter()

    for index, record in enumerate(targets, start=1):
        part_id = str(record.get("part_id", "?"))
        features = record.get("features", {})
        if features.get("geometry_confidence") == "high":
            try:
                volume = _read_volume(str(record["source_file"]))
                features["volume_mm3"] = volume
                computed += 1
            except (OSError, ValueError, RuntimeError, Standard_Failure) as error:
                # 故障模式可枚举：文件 I/O、OCCT 转换失败。单条失败不能拖垮整批。
                failures.append(part_id)
                logger.warning("体积回填失败，保留原值", extra={"part_id": part_id, "error": str(error)})
        else:
            features.setdefault("volume_mm3", None)
            skipped_low_confidence += 1
        record["features"] = features
        record["updated_at"] = now
        record["schema_version"] = CATALOG_SCHEMA_VERSION
        if index % 50 == 0 or index == len(targets):
            print(f"  处理进度 {index}/{len(targets)}")

    elapsed = time.perf_counter() - started
    print(
        f"\n共处理 {len(targets)}/{original_count} 条：体积计算成功 {computed}，"
        f"低置信度跳过（无几何）{skipped_low_confidence}，失败 {len(failures)}，耗时 {elapsed:.1f}s"
    )
    if failures:
        print(f"失败清单：{failures}")

    if args.dry_run:
        print("试运行结束，未写出任何文件。")
        return 0

    descriptor, temporary = tempfile.mkstemp(suffix=".json", dir=CAD_CATALOG_PATH.parent)
    os.close(descriptor)
    temporary_path = Path(temporary)
    try:
        temporary_path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary_path.replace(CAD_CATALOG_PATH)
    except OSError:
        temporary_path.unlink(missing_ok=True)
        raise
    logger.info(
        "体积/更新时间回填完成",
        extra={"computed": computed, "skipped_low_confidence": skipped_low_confidence, "failed": len(failures), "elapsed_seconds": round(elapsed, 1)},
    )
    print(f"已落盘 {CAD_CATALOG_PATH.relative_to(ROOT)}。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
