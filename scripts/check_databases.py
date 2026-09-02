"""Read-only integrity check for catalogs, manifests, and Chroma stores."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import chromadb


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.config.paths import (  # noqa: E402
    CAD_CATALOG_PATH,
    DECOMPOSED_PARTS_PATH,
    MULTIMODAL_MANIFEST_PATH,
    PART_MANIFEST_PATH,
    PROJECT_ROOT,
)
from machining_unified.storage.database_registry import VECTOR_STORES  # noqa: E402


def load_json(path: Path, expected_type: type) -> Any:
    if not path.exists():
        raise FileNotFoundError(f"missing JSON file: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, expected_type):
        raise TypeError(f"unexpected JSON type in {path}: {type(value).__name__}")
    return value


def check_catalog() -> tuple[int, list[str], str | None]:
    records = load_json(CAD_CATALOG_PATH, list)
    errors: list[str] = []
    part_ids = [str(record.get("part_id", "")) for record in records]
    if not all(part_ids):
        errors.append("CAD catalog contains an empty part_id")
    if len(part_ids) != len(set(part_ids)):
        errors.append("CAD catalog contains duplicate part_id values")

    for record in records:
        source_file = record.get("source_file")
        if not source_file or not (PROJECT_ROOT / str(source_file)).is_file():
            errors.append(f"CAD source is missing: {source_file!r}")

    # 只读探测：schema_version 缺失是老记录的正常状态（迁移前写入的），
    # 不阻断门禁，只是提示可以跑 scripts/migrate_catalog_schema.py 补齐。
    versioned = sum(1 for record in records if record.get("schema_version") is not None)
    version_note = None
    if records and versioned < len(records):
        version_note = f"schema_version coverage: {versioned}/{len(records)} (run scripts/migrate_catalog_schema.py to backfill)"

    updated_at_count = sum(1 for record in records if record.get("updated_at"))
    volume_count = sum(1 for record in records if record.get("features", {}).get("volume_mm3") is not None)
    if records and (updated_at_count < len(records) or volume_count < len(records)):
        version_note = (version_note + " | " if version_note else "") + (
            f"updated_at coverage: {updated_at_count}/{len(records)}, "
            f"volume_mm3 coverage: {volume_count}/{len(records)} "
            "(run scripts/backfill_volume_and_timestamp.py to backfill)"
        )

    # imported_at/imported_by 覆盖率一定相等（同一次迁移/构建一起补齐）；
    # assembly_of 天然不是 100%——没被拆解过的教学/单模型本来就没有来源装配，
    # 不计入覆盖率缺口，只统计前两个字段。
    lineage_count = sum(1 for record in records if record.get("imported_at") and record.get("imported_by"))
    if records and lineage_count < len(records):
        version_note = (version_note + " | " if version_note else "") + (
            f"lineage (imported_at/imported_by) coverage: {lineage_count}/{len(records)} "
            "(run scripts/migrate_catalog_schema.py to backfill)"
        )
    return len(records), errors, version_note


def check_manifests(catalog_count: int, *, allow_stale_multimodal: bool = False) -> tuple[list[str], list[str]]:
    """返回 (errors, notes)。multimodal 落后目录只在 allow_stale_multimodal=True 时降级为 note。"""

    errors: list[str] = []
    notes: list[str] = []
    part_manifest = load_json(PART_MANIFEST_PATH, list)
    manifest_ids = [str(item.get("part_id", "")) for item in part_manifest]
    if len(manifest_ids) != len(set(manifest_ids)):
        errors.append("part manifest contains duplicate part_id values")
    for item in part_manifest:
        cad_file = item.get("cad_file")
        if cad_file and not (PROJECT_ROOT / str(cad_file)).is_file():
            errors.append(f"part manifest CAD source is missing: {cad_file!r}")

    multimodal = load_json(MULTIMODAL_MANIFEST_PATH, dict)
    indexed = multimodal.get("searchable_model_count")
    if indexed is not None and int(indexed) != catalog_count:
        message = f"multimodal manifest count ({indexed}) differs from CAD catalog ({catalog_count})"
        if allow_stale_multimodal:
            notes.append(f"[allow-stale-multimodal] {message}（图片检索当前隐藏，未随本次导入重建，预期状态）")
        else:
            errors.append(message)
    return errors, notes


def check_vector_stores(
    catalog_count: int, *, allow_stale_multimodal: bool = False
) -> tuple[dict[str, int], list[str], list[str]]:
    counts: dict[str, int] = {}
    errors: list[str] = []
    notes: list[str] = []
    for spec in VECTOR_STORES:
        if not spec.directory.is_dir():
            errors.append(f"vector store directory is missing: {spec.directory}")
            continue
        try:
            client = chromadb.PersistentClient(path=str(spec.directory))
            collection = client.get_collection(spec.collection)
            count = collection.count()
            counts[spec.key] = count
            if count <= 0:
                errors.append(f"vector collection is empty: {spec.collection}")
            if count != catalog_count:
                message = f"{spec.collection} count ({count}) differs from CAD catalog ({catalog_count})"
                if spec.key == "multimodal" and allow_stale_multimodal:
                    notes.append(f"[allow-stale-multimodal] {message}（图片检索当前隐藏，未随本次导入重建，预期状态）")
                elif spec.key in {"cad_semantic", "multimodal"}:
                    errors.append(message)
        except Exception as error:  # Keep checking the other independent stores.
            errors.append(f"cannot open {spec.collection}: {error}")
    return counts, errors, notes


def check_decomposed_ledger() -> str | None:
    """装配拆解台账的规则版本号只读探测。

    没有台账（成套资料包/单零件部署）是正常状态，不产生任何输出。
    台账存在但缺这个字段，是"旧版脚本写的历史台账"，也是正常状态——
    不能因为历史数据没有这个字段就让门禁失败，只在下次真跑一次
    decompose_assembly_step.py 时才会带上。返回一条提示信息（非错误），
    ``None`` 表示无话可说。
    """

    if not DECOMPOSED_PARTS_PATH.exists():
        return None
    payload = load_json(DECOMPOSED_PARTS_PATH, dict)
    version = payload.get("rule_version")
    if version is None:
        return "decomposed_parts ledger has no rule_version yet (written by an older script run; re-run decompose_assembly_step.py to stamp it)"
    return f"decomposed_parts ledger rule_version: {version}"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--allow-stale-multimodal",
        action="store_true",
        help=(
            "multimodal 向量库/清单落后 CAD 目录时降级为提示而非错误——"
            "图片检索目前在界面隐藏，批量导入零散零件时可以跳过重建这套索引，"
            "省下多视角渲染的耗时；图片检索重新启用前需要补跑一次 build_unified_index.py。"
        ),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    catalog_count, errors, version_note = check_catalog()
    manifest_errors, manifest_notes = check_manifests(
        catalog_count, allow_stale_multimodal=args.allow_stale_multimodal
    )
    errors.extend(manifest_errors)
    counts, vector_errors, vector_notes = check_vector_stores(
        catalog_count, allow_stale_multimodal=args.allow_stale_multimodal
    )
    errors.extend(vector_errors)

    print(f"CAD catalog: {catalog_count}")
    for spec in VECTOR_STORES:
        count = counts.get(spec.key)
        print(f"{spec.key}: {count if count is not None else 'ERROR'}")
    if version_note:
        print(version_note)
    ledger_note = check_decomposed_ledger()
    if ledger_note:
        print(ledger_note)
    for note in manifest_notes + vector_notes:
        print(note)

    if errors:
        print("\nIntegrity check failed:")
        for error in errors:
            print(f"- {error}")
        return 1

    print("\nDatabase integrity check: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
