"""CAD 目录的增量字段迁移：只加字段，不重新解析几何，不改变记录数或顺序。

目录文件本身是裸 JSON 数组，`build_cad_catalog.py` 的 `CATALOG_SCHEMA_VERSION`
决定新记录应该带哪些字段。老记录（版本号缺失或落后）由这里补齐字段，
而不是要求跑一次全量的 STEP 重新解析——那需要几分钟到几十分钟，
新增一个字段不该有这个代价。

用法::

    python scripts/migrate_catalog_schema.py --dry-run   # 只统计，不落盘
    python scripts/migrate_catalog_schema.py              # 落盘

迁移规则会随 ``CATALOG_SCHEMA_VERSION`` 递增而累积，在 ``_migrate_record``
里加一段"记录里没有这个字段就补上默认值"的逻辑即可。**不要**在这里做任何
需要重新读 STEP 文件的迁移——那种改动应该走 ``build_cad_catalog.py`` 全量
重建（或专门脚本，如 ``backfill_volume_and_timestamp.py``），不属于"迁移"
的范畴。

v2 -> v3（数据血缘，工业化计划 D6）：补 ``imported_at``/``imported_by``/
``assembly_of`` 三个字段。``imported_at`` 对已存在的老记录只能诚实地填
"这次迁移运行的时间"（开始追踪的时间），不能编造更早的假历史；
``assembly_of`` 从拆解台账（``knowledge/manifests.load_decomposed_parts()``）
按 part_id 取 ``origin_assembly``，没被拆解过的记录留 ``None``，不用目录
路径分组的启发式猜测顶替事实。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.config.logging_setup import configure_logging  # noqa: E402
from machining_unified.config.paths import CAD_CATALOG_PATH  # noqa: E402
from machining_unified.knowledge.manifests import load_decomposed_parts  # noqa: E402
from scripts.build_cad_catalog import CATALOG_SCHEMA_VERSION  # noqa: E402

logger = configure_logging()


def _migrate_record(record: dict[str, Any], migration_stamp: str, decomposed_ledger: dict[str, Any]) -> bool:
    """就地补齐缺失字段。返回是否实际改动了这条记录。"""

    changed = False
    if record.get("schema_version") != CATALOG_SCHEMA_VERSION:
        record["schema_version"] = CATALOG_SCHEMA_VERSION
        changed = True
    if "imported_at" not in record:
        record["imported_at"] = migration_stamp
        changed = True
    if "imported_by" not in record:
        record["imported_by"] = "build_cad_catalog.py"
        changed = True
    if "assembly_of" not in record:
        part_id = str(record.get("part_id", ""))
        record["assembly_of"] = decomposed_ledger.get(part_id, {}).get("origin_assembly")
        changed = True
    return changed


def migrate(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    migration_stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    decomposed_ledger = load_decomposed_parts()
    migrated_count = 0
    for record in records:
        if _migrate_record(record, migration_stamp, decomposed_ledger):
            migrated_count += 1
    return records, migrated_count


def main() -> int:
    parser = argparse.ArgumentParser(description="CAD 目录增量字段迁移")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不落盘")
    args = parser.parse_args()

    if not CAD_CATALOG_PATH.is_file():
        print(f"目录不存在：{CAD_CATALOG_PATH}", file=sys.stderr)
        return 1

    records = json.loads(CAD_CATALOG_PATH.read_text(encoding="utf-8"))
    if not isinstance(records, list):
        print("目录文件不是预期的 JSON 数组，拒绝迁移", file=sys.stderr)
        return 1
    original_count = len(records)

    migrated, migrated_count = migrate(records)
    if len(migrated) != original_count:
        # 迁移只应该改字段，绝不应该增删记录；不一致说明有 bug，宁可拒绝落盘。
        print("迁移前后记录数不一致，已拒绝落盘", file=sys.stderr)
        return 1

    print(f"目录共 {original_count} 条，{migrated_count} 条需要迁移到 schema_version={CATALOG_SCHEMA_VERSION}")
    if args.dry_run:
        print("试运行结束，未写出任何文件。")
        return 0

    if migrated_count == 0:
        print("全部记录已是目标版本，无需落盘。")
        return 0

    descriptor, temporary = tempfile.mkstemp(
        suffix=".json", dir=CAD_CATALOG_PATH.parent
    )
    os.close(descriptor)
    temporary_path = Path(temporary)
    try:
        temporary_path.write_text(
            json.dumps(migrated, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary_path.replace(CAD_CATALOG_PATH)
    except OSError:
        temporary_path.unlink(missing_ok=True)
        raise
    logger.info(
        "CAD 目录字段迁移完成",
        extra={"migrated_count": migrated_count, "total": original_count, "target_version": CATALOG_SCHEMA_VERSION},
    )
    print(f"已迁移 {migrated_count} 条记录并落盘。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
