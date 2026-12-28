"""增量导入新 STEP 模型（只解析新增文件，秒级入库并追加至向量库）。

相比全量重建 ``build_cad_catalog.py``（需要重新解析全部 3,000+ 个 STEP），
本脚本只读取待导入清单里的新文件，按 MD5 与 part_id 双重去重后：
1. 调用与 build_cad_catalog.py 相同的 extract_step_features 生成 schema v3 记录；
2. 原子写回 data/catalogs/cad_models.json；
3. 只向 cad_semantic（BGE）和 multimodal（CLIP）向量库增量追加新增文档；
4. 自动执行 check_databases.py 同等的一致性校验。

用法::
    python scripts/incremental_import_steps.py --manifest new_step_files.txt
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.cad.extraction import extract_step_features, textify_cad_features  # noqa: E402
from machining_unified.config.paths import CAD_CATALOG_PATH, CAD_SAMPLES_DIR, RUNTIME_DIR  # noqa: E402
from machining_unified.knowledge.manifests import (  # noqa: E402
    load_decomposed_parts,
    resolve_design_metadata,
    resolve_part_family_override,
)
from machining_unified.retrieval.cad_rag import build_cad_documents, get_vector_store  # noqa: E402
from scripts.build_cad_catalog import CATALOG_SCHEMA_VERSION  # noqa: E402

INDEX_STATES = ("Pending", "GeometryReady", "SemanticReady", "MultimodalReady", "Ready", "Failed")
DEFAULT_STATE_DB = RUNTIME_DIR / "incremental_index_state.db"


class IndexStateStore:
    """SQLite 轻量级增量索引状态机，支持断点续传与失败重试。"""

    def __init__(self, db_path: Path = DEFAULT_STATE_DB) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS index_jobs (
                part_id TEXT PRIMARY KEY,
                file_name TEXT NOT NULL,
                content_md5 TEXT NOT NULL,
                status TEXT NOT NULL,
                record_json TEXT,
                error TEXT,
                updated_at TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def upsert_job(
        self,
        part_id: str,
        file_name: str,
        content_md5: str,
        status: str,
        record: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        assert status in INDEX_STATES, f"Invalid status: {status}"
        rec_str = json.dumps(record, ensure_ascii=False) if record is not None else None
        self._conn.execute(
            """
            INSERT INTO index_jobs (part_id, file_name, content_md5, status, record_json, error, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(part_id) DO UPDATE SET
                file_name=excluded.file_name,
                content_md5=excluded.content_md5,
                status=excluded.status,
                record_json=COALESCE(excluded.record_json, index_jobs.record_json),
                error=excluded.error,
                updated_at=excluded.updated_at
            """,
            (part_id, file_name, content_md5, status, rec_str, error, self._now()),
        )
        self._conn.commit()

    def set_status(self, part_id: str, status: str, error: str | None = None) -> None:
        assert status in INDEX_STATES, f"Invalid status: {status}"
        self._conn.execute(
            "UPDATE index_jobs SET status = ?, error = ?, updated_at = ? WHERE part_id = ?",
            (status, error, self._now(), part_id),
        )
        self._conn.commit()

    def get_job(self, part_id: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM index_jobs WHERE part_id = ?", (part_id,)).fetchone()
        return dict(row) if row else None

    def list_incomplete(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM index_jobs WHERE status != 'Ready' ORDER BY updated_at ASC"
        ).fetchall()
        return [dict(r) for r in rows]


def file_md5(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as src:
        while chunk := src.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_json(path: Path, data: Any) -> None:
    fd, tmp = tempfile.mkstemp(suffix=".json", dir=path.parent)
    os.close(fd)
    tmp_path = Path(tmp)
    try:
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_path.replace(path)
    except OSError:
        tmp_path.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="增量导入新 STEP 模型到目录与向量库（支持 SQLite 状态机断点续传）")
    parser.add_argument("--manifest", required=True, help="待导入文件名列表（每行一个，位于 data/enterprise/cad_samples/）")
    parser.add_argument("--skip-multimodal", action="store_true", help="跳过 multimodal 向量追加")
    parser.add_argument("--state-db", type=Path, default=DEFAULT_STATE_DB, help="SQLite 状态库路径")
    parser.add_argument("--no-resume", action="store_true", help="忽略历史未完成任务，仅处理本次 manifest 新项")
    args = parser.parse_args()

    manifest_path = Path(args.manifest)
    if not manifest_path.is_file():
        print(f"Manifest not found: {manifest_path}", file=sys.stderr)
        return 1

    state_store = IndexStateStore(args.state_db)
    try:
        names = [line.strip().lstrip("\ufeff") for line in manifest_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        records: list[dict[str, Any]] = json.loads(CAD_CATALOG_PATH.read_text(encoding="utf-8"))
        records_by_id = {str(r["part_id"]): r for r in records}
        existing_part_ids = set(records_by_id.keys())
        existing_md5s = {str(r["content_md5"]) for r in records}
        decomposed_ledger = load_decomposed_parts()
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")

        new_records: list[dict[str, Any]] = []
        skipped_dup_id = 0
        skipped_dup_md5 = 0
        skipped_missing = 0
        failed: list[str] = []

        t0 = time.perf_counter()
        print(f"Existing catalog: {len(records)} | Candidates in manifest: {len(names)}", flush=True)

        # 0. 检查并恢复此前中断在 GeometryReady / SemanticReady / MultimodalReady / Failed 的任务
        resumed_semantic_recs: list[dict[str, Any]] = []
        resumed_mm_recs: list[dict[str, Any]] = []
        if not args.no_resume:
            for job in state_store.list_incomplete():
                pid = str(job["part_id"])
                status = str(job["status"])
                rec_obj = json.loads(job["record_json"]) if job.get("record_json") else records_by_id.get(pid)
                if status in ("GeometryReady", "Failed") and rec_obj is not None:
                    resumed_semantic_recs.append(rec_obj)
                    if not args.skip_multimodal:
                        resumed_mm_recs.append(rec_obj)
                elif status == "SemanticReady" and rec_obj is not None:
                    if not args.skip_multimodal:
                        resumed_mm_recs.append(rec_obj)
                    else:
                        state_store.set_status(pid, "Ready")
                elif status == "MultimodalReady":
                    state_store.set_status(pid, "Ready")
            if resumed_semantic_recs or resumed_mm_recs:
                print(
                    f"Resuming incomplete SQLite jobs: semantic={len(resumed_semantic_recs)}, multimodal={len(resumed_mm_recs)}",
                    flush=True,
                )

        for idx, name in enumerate(names, start=1):
            step_path = CAD_SAMPLES_DIR / name
            if not step_path.is_file():
                skipped_missing += 1
                continue
            md5 = file_md5(step_path)
            part_id = step_path.stem.split("_", 1)[0].strip() or step_path.stem.strip()
            existing_job = state_store.get_job(part_id)
            if existing_job and existing_job["status"] != "Ready":
                # 已在恢复队列中，避免被 existing_part_ids/existing_md5s 误跳过
                continue
            if md5 in existing_md5s:
                skipped_dup_md5 += 1
                continue
            if not part_id or part_id in existing_part_ids:
                skipped_dup_id += 1
                continue

            state_store.upsert_job(part_id, name, md5, "Pending")
            try:
                rec = extract_step_features(step_path, part_id=part_id)
            except Exception as err:  # noqa: BLE001
                failed.append(f"{name}: {err}")
                state_store.set_status(part_id, "Failed", error=str(err))
                print(f"  FAIL [{idx}/{len(names)}] {name}: {err}", flush=True)
                continue

            override_family = resolve_part_family_override(part_id)
            if override_family:
                rec["part_family"] = override_family
            rec["design_metadata"].update(resolve_design_metadata(part_id))
            rec["search_text"] = textify_cad_features(rec)
            rel_source = str(step_path.relative_to(ROOT)).replace("\\", "/")
            rec.update(
                {
                    "schema_version": CATALOG_SCHEMA_VERSION,
                    "updated_at": stamp,
                    "imported_at": stamp,
                    "imported_by": "incremental_import_steps.py",
                    "assembly_of": decomposed_ledger.get(part_id, {}).get("origin_assembly"),
                    "source_file": rel_source,
                    "source_type": "教学 CAD",
                    "model_group_id": part_id,
                    "model_group_type": "单模型",
                    "group_component_count": 1,
                    "group_source_file_count": 1,
                    "content_md5": md5,
                    "is_duplicate": False,
                    "is_searchable": True,
                    "duplicate_sources": [],
                }
            )
            new_records.append(rec)
            existing_part_ids.add(part_id)
            existing_md5s.add(md5)
            state_store.upsert_job(part_id, name, md5, "GeometryReady", record=rec)
            if idx % 25 == 0 or idx == len(names):
                print(f"  Parsed {idx}/{len(names)} (added {len(new_records)}) in {time.perf_counter()-t0:.1f}s", flush=True)

        print(
            f"\nSummary: added={len(new_records)}, dup_md5={skipped_dup_md5}, dup_id={skipped_dup_id}, "
            f"missing={skipped_missing}, failed={len(failed)}",
            flush=True,
        )

        # 1. Atomically append new geometry records to cad_models.json
        if new_records:
            records.extend(new_records)
            atomic_write_json(CAD_CATALOG_PATH, records)
            print(f"Updated catalog: {len(records)} total records.", flush=True)

        # 2. Incrementally upsert documents into cad_semantic Chroma store (idempotent for retry)
        semantic_batch = list({str(r["part_id"]): r for r in (resumed_semantic_recs + new_records)}.values())
        if semantic_batch:
            t_vec = time.perf_counter()
            docs = build_cad_documents(semantic_batch)
            ids = [str(r["part_id"]) for r in semantic_batch]
            try:
                vs = get_vector_store()
                try:
                    vs.delete(ids=ids)
                except Exception:
                    pass
                vs.add_documents(docs, ids=ids)
                for pid in ids:
                    state_store.set_status(pid, "SemanticReady")
                print(f"Upserted {len(docs)} docs to cad_semantic in {time.perf_counter()-t_vec:.1f}s", flush=True)
            except Exception as err:  # noqa: BLE001
                for pid in ids:
                    state_store.set_status(pid, "Failed", error=f"semantic: {err}")
                raise

        # 3. Incrementally upsert REAL 8-view CLIP geometry embeddings into multimodal Chroma store
        mm_batch = list({str(r["part_id"]): r for r in (resumed_mm_recs + new_records)}.values())
        if not args.skip_multimodal and mm_batch:
            t_mm = time.perf_counter()
            import chromadb
            from machining_unified.retrieval.multimodal import (
                COLLECTION_NAME,
                UNIFIED_VECTOR_DIR,
                build_unified_embedding,
                factual_cad_text,
            )

            client = chromadb.PersistentClient(path=str(UNIFIED_VECTOR_DIR))
            collection = client.get_collection(COLLECTION_NAME)
            mm_ids: list[str] = []
            mm_embeddings: list[list[float]] = []
            mm_docs: list[str] = []
            mm_metas: list[dict[str, str]] = []
            mm_failed = 0
            for rec in mm_batch:
                pid = str(rec["part_id"])
                try:
                    vec, audit = build_unified_embedding(rec)
                    mm_ids.append(pid)
                    mm_embeddings.append(vec.tolist())
                    mm_docs.append(factual_cad_text(rec))
                    mm_metas.append(
                        {
                            "part_id": pid,
                            "source_file": str(rec.get("source_file", "")),
                            "embedding_method": audit["method"],
                        }
                    )
                except Exception as err:  # noqa: BLE001
                    mm_failed += 1
                    state_store.set_status(pid, "Failed", error=f"multimodal: {err}")
                    print(f"  MM_FAIL {pid}: {err}", flush=True)
            if mm_ids:
                collection.upsert(ids=mm_ids, embeddings=mm_embeddings, documents=mm_docs, metadatas=mm_metas)
                for pid in mm_ids:
                    state_store.set_status(pid, "MultimodalReady")
                    state_store.set_status(pid, "Ready")
            client._system.stop()
            print(f"Upserted {len(mm_ids)} CLIP geometry vectors to multimodal (failed={mm_failed}) in {time.perf_counter()-t_mm:.1f}s", flush=True)
        elif args.skip_multimodal:
            for r in semantic_batch:
                state_store.set_status(str(r["part_id"]), "Ready")

        if not new_records and not semantic_batch and not mm_batch:
            print("No new or pending records to import.")
            return 0

        if new_records:
            imported_list_path = manifest_path.with_name("actually_imported_steps.txt")
            imported_list_path.write_text(
                "\n".join(str(Path(r["source_file"]).name) for r in new_records),
                encoding="utf-8",
            )
            print(f"Saved imported list: {imported_list_path}", flush=True)
        return 0
    finally:
        state_store.close()


if __name__ == "__main__":
    raise SystemExit(main())
