"""数据备份与恢复演练（工业化计划 O3）。

打包 CAD 目录、拆解台账、跨模态清单和两套 Chroma 向量库，写成一个带时间戳
的归档；``verify`` 子命令把归档解到临时目录、独立跑一遍完整性检查（不触碰
生产数据），证明这份备份真的能用，而不是"存在但没人验证过能不能恢复"。

用法::

    python scripts/backup_data.py backup                    # 打一份新备份
    python scripts/backup_data.py verify                     # 验证最近一次备份可还原且完整
    python scripts/backup_data.py verify --archive <path>    # 验证指定归档

备份写入 ``data/backups/<timestamp>.zip``，本地专用，已加入 .gitignore，
不提交仓库——归档里包含完整向量库，体积会持续增长，且是运行数据不是源码。

这是季度恢复演练的**自动化部分**：证明"归档解压后数据完整、Chroma 能打开、
数量对得上"。它不能替代真正的灾难恢复演练（把归档部署到一台新机器、
指向生产路径、跑完整应用）——那部分仍需要人工按季度执行一次，
把结果记在 CLAUDE.md 或运维手册里。
"""

from __future__ import annotations

import argparse
import gc
import json
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import chromadb  # noqa: E402

from machining_unified.config.paths import (  # noqa: E402
    CAD_CATALOG_PATH,
    CAD_DUPLICATES_PATH,
    CAD_VECTOR_DIR,
    DATA_ROOT,
    DECOMPOSED_PARTS_PATH,
    MULTIMODAL_MANIFEST_PATH,
    MULTIMODAL_VECTOR_DIR,
    PART_MANIFEST_PATH,
)
from machining_unified.storage.database_registry import VECTOR_STORES  # noqa: E402

BACKUP_DIR = DATA_ROOT / "backups"

# 按项目相对路径记录，备份文件内部结构与恢复时的目标路径直接对应，
# 不需要额外的映射表。
JSON_ARTIFACTS = [CAD_CATALOG_PATH, CAD_DUPLICATES_PATH, PART_MANIFEST_PATH, MULTIMODAL_MANIFEST_PATH]
OPTIONAL_JSON_ARTIFACTS = [DECOMPOSED_PARTS_PATH]  # 只有拆解过资料才存在，缺失是正常状态
VECTOR_DIRS = [CAD_VECTOR_DIR, MULTIMODAL_VECTOR_DIR]


def _relative(path: Path) -> str:
    return str(path.relative_to(ROOT)).replace("\\", "/")


def backup() -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive_path = BACKUP_DIR / f"backup-{stamp}.zip"
    # 先写临时文件再 replace：备份中途失败不能留下一个看似完整、实则半截的归档。
    temporary_path = archive_path.with_suffix(".zip.tmp")

    file_count = 0
    with zipfile.ZipFile(temporary_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in JSON_ARTIFACTS:
            if not path.is_file():
                raise FileNotFoundError(f"required artifact is missing, refusing to back up: {path}")
            archive.write(path, _relative(path))
            file_count += 1
        for path in OPTIONAL_JSON_ARTIFACTS:
            if path.is_file():
                archive.write(path, _relative(path))
                file_count += 1
        for vector_dir in VECTOR_DIRS:
            if not vector_dir.is_dir():
                raise FileNotFoundError(f"vector store directory is missing, refusing to back up: {vector_dir}")
            for file_path in sorted(vector_dir.rglob("*")):
                if file_path.is_file():
                    archive.write(file_path, _relative(file_path))
                    file_count += 1
    temporary_path.replace(archive_path)
    print(f"备份完成：{archive_path.relative_to(ROOT)}（{file_count} 个文件，{archive_path.stat().st_size / 1024 / 1024:.1f} MB）")
    return archive_path


def _latest_archive() -> Path | None:
    if not BACKUP_DIR.is_dir():
        return None
    archives = sorted(BACKUP_DIR.glob("backup-*.zip"))
    return archives[-1] if archives else None


def verify(archive_path: Path) -> bool:
    """把归档解到临时目录，独立验证完整性；不写回任何生产路径。"""

    if not archive_path.is_file():
        print(f"归档不存在：{archive_path}", file=sys.stderr)
        return False

    errors: list[str] = []
    # Windows 下 chromadb.PersistentClient 会保持 sqlite/mmap 句柄，临时目录清理时
    # 若客户端还没被垃圾回收，会拿到 PermissionError（文件被另一进程占用）——
    # 这是清理阶段的问题，不代表验证本身失败，所以用 ignore_cleanup_errors 兜底，
    # 并在拿到需要的数字后立刻显式释放客户端引用、强制 gc，尽量让句柄提前关闭。
    with tempfile.TemporaryDirectory(prefix="backup_verify_", ignore_cleanup_errors=True) as temp_dir:
        temp_root = Path(temp_dir)
        with zipfile.ZipFile(archive_path) as archive:
            archive.extractall(temp_root)

        catalog_path = temp_root / _relative(CAD_CATALOG_PATH)
        if not catalog_path.is_file():
            errors.append("解压结果缺少 CAD 目录文件")
        else:
            records: list[dict[str, Any]] = json.loads(catalog_path.read_text(encoding="utf-8"))
            part_ids = [str(r.get("part_id", "")) for r in records]
            if len(part_ids) != len(set(part_ids)):
                errors.append("解压出的 CAD 目录存在重复 part_id")
            catalog_count = len(records)
            print(f"解压出的 CAD 目录：{catalog_count} 条")

            for spec in VECTOR_STORES:
                extracted_dir = temp_root / _relative(spec.directory)
                if not extracted_dir.is_dir():
                    errors.append(f"解压结果缺少向量库目录：{spec.key}")
                    continue
                client = None
                try:
                    client = chromadb.PersistentClient(path=str(extracted_dir))
                    count = client.get_collection(spec.collection).count()
                except Exception as error:  # noqa: BLE001 - 恢复演练需要报告任何打开失败原因，不收窄
                    errors.append(f"解压出的向量库无法打开：{spec.key}：{error}")
                    continue
                finally:
                    del client
                    gc.collect()
                print(f"解压出的 {spec.key}：{count} 条")
                if count != catalog_count:
                    errors.append(f"解压出的 {spec.key} 数量（{count}）与目录（{catalog_count}）不一致")

    if errors:
        print("\n恢复验证失败：")
        for error in errors:
            print(f"- {error}")
        return False
    print("\n恢复验证通过：归档可以完整解压并通过一致性检查。")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="数据备份与恢复演练")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("backup", help="打一份新备份")
    verify_parser = subparsers.add_parser("verify", help="验证备份可还原且完整")
    verify_parser.add_argument("--archive", type=Path, default=None, help="指定归档路径；默认取最近一次备份")
    args = parser.parse_args()

    if args.command == "backup":
        try:
            backup()
        except (OSError, FileNotFoundError) as error:
            print(f"备份失败：{error}", file=sys.stderr)
            return 1
        return 0

    archive_path = args.archive or _latest_archive()
    if archive_path is None:
        print("没有可验证的备份，先运行：python scripts/backup_data.py backup", file=sys.stderr)
        return 1
    return 0 if verify(archive_path) else 1


if __name__ == "__main__":
    raise SystemExit(main())
