"""Text-to-CAD 会话与业务编排服务（整合 Pillar 1~5 全套工程能力）。

职责：
- 管理会话目录（data/runtime/text_to_cad/{session_id}/），多 worker 进程共享磁盘状态；
- 编排「国标知识库 RAG -> LLM 生成 -> 常驻热核沙箱 -> 语法/隐性断体自愈 -> DFM 体检」闭环；
- 支持参数滑块快速重算、代码直接编辑重跑、版本快照一键回退、会话历史列表与删除；
- 支持 STEP / STL / 按需 DXF / 按需四视图工程图 SVG / .py 导出；
- 联动现有 ``services/model_search.search_by_step`` 零件库查重，以及一键归档 STEP 到样本库。
"""

from __future__ import annotations

import datetime
import hashlib
import io
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

from machining_unified.config.paths import CAD_SAMPLES_DIR, PROJECT_ROOT, TEXT_TO_CAD_DIR
from machining_unified.services.model_search import search_by_step
from machining_unified.text_to_cad.dfm import evaluate_dfm, is_assembly_intent
from machining_unified.text_to_cad.drawing_vision import (
    cleanup_expired_uploads,
    extract_spec_from_drawings,
    get_drawing_vlm_chain,
    load_uploaded_drawings,
    reconcile_extracted_dims_with_text,
    verify_metrics_against_spec,
    verify_metrics_against_spec_detailed,
)
from machining_unified.text_to_cad.generator import (
    generate_cad_code,
    list_available_models,
    repair_cad_code,
    resolve_model_config,
)
from machining_unified.text_to_cad.sandbox import (
    SandboxResult,
    execute_cad_script,
    export_drawing_svg_on_demand,
    export_dxf_on_demand,
    render_inspection_png_on_demand,
)
from machining_unified.text_to_cad.standards_kb import retrieve_modeling_strategies
from machining_unified.text_to_cad.telemetry import record_audit_event, summarize_metrics
from machining_unified.text_to_cad.templates import get_template, list_templates
from machining_unified.text_to_cad.visual_critic import critique_four_view_png, get_vlm_status

logger = logging.getLogger(__name__)

MAX_REPAIR_ATTEMPTS = 2
_MAX_VERSIONS = 30
_MAX_RETAINED_BUILD_DIRS = 5
_SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{4,64}$")
_SAFE_PART_NAME_RE = re.compile(r"[^a-zA-Z0-9_\-\u4e00-\u9fff]+")
_SESSION_LOCKS_GUARD = threading.Lock()
_SESSION_LOCKS: dict[str, threading.RLock] = {}


def _get_session_lock(session_id: str) -> threading.RLock:
    """获取单会话级细粒度互斥锁，保证同一会话的元数据写回与版本指针切换串行执行。"""
    with _SESSION_LOCKS_GUARD:
        lock = _SESSION_LOCKS.get(session_id)
        if lock is None:
            lock = threading.RLock()
            _SESSION_LOCKS[session_id] = lock
        return lock


def _artifact_dir(session_id: str, session: dict[str, Any] | None = None) -> Path:
    """返回当前已验收构建的不可变产物目录；对历史旧会话无 artifact_dir 字段时自动兼容回退至会话根目录。"""
    sdir = _session_dir(session_id)
    rel = str((session or {}).get("artifact_dir") or "").strip()
    if rel:
        candidate = (sdir / rel).resolve()
        try:
            candidate.relative_to(sdir.resolve())
            if candidate.is_dir():
                return candidate
        except ValueError:
            pass
    return sdir


def _session_dir(session_id: str) -> Path:
    if not _SESSION_ID_RE.match(session_id):
        raise ValueError(f"非法的会话 ID：{session_id!r}")
    return TEXT_TO_CAD_DIR / session_id


def _session_meta_path(session_id: str) -> Path:
    return _session_dir(session_id) / "session.json"


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(suffix=".json", dir=path.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_path.replace(path)
    except OSError:
        tmp_path.unlink(missing_ok=True)
        raise


def _persist_session_references(
    session_id: str,
    image_records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """将本次上传的参考工程图隔离持久化到当前会话 references/ 目录，避免临时上传过期或跨会话污染。"""
    refs_dir = _session_dir(session_id) / "references"
    refs_dir.mkdir(parents=True, exist_ok=True)
    persisted: list[dict[str, Any]] = []
    for rec in image_records:
        src = Path(rec["path"])
        if not src.is_file():
            continue
        iid = str(rec.get("image_id") or uuid.uuid4().hex[:12])
        rel_name = f"{iid}.png"
        dst = refs_dir / rel_name
        if not dst.is_file():
            shutil.copy2(src, dst)
        persisted.append(
            {
                "image_id": iid,
                "filename": str(rec.get("filename") or rel_name),
                "stored_name": rel_name,
                "width": rec.get("width"),
                "height": rec.get("height"),
                "source_type": rec.get("source_type") or "image",
                "page_number": rec.get("page_number"),
            }
        )
    return persisted


def _resolve_session_reference_paths(session_id: str, ref_items: Any) -> list[Path]:
    """安全解析会话已持久化的参考工程图磁盘路径列表。"""
    if not isinstance(ref_items, list) or not ref_items:
        return []
    refs_dir = (_session_dir(session_id) / "references").resolve()
    if not refs_dir.is_dir():
        return []
    paths: list[Path] = []
    for item in ref_items:
        if not isinstance(item, dict):
            continue
        stored = str(item.get("stored_name") or "").strip()
        if not stored:
            continue
        candidate = (refs_dir / stored).resolve()
        try:
            candidate.relative_to(refs_dir)
        except ValueError:
            continue
        if candidate.is_file():
            paths.append(candidate)
    return paths


def _record_version(session: dict[str, Any], note: str) -> None:
    """记录一次成功编译的版本快照，支持后续一键回退（Pillar 5）。"""
    versions: list[dict[str, Any]] = list(session.get("versions") or [])
    next_ver = (versions[-1]["version"] + 1) if versions else 1
    versions.append(
        {
            "version": next_ver,
            "timestamp": time.time(),
            "note": note[:80],
            "code": session.get("code") or "",
            "resolved_params": dict(session.get("resolved_params") or {}),
            "bbox_mm": dict((session.get("metrics") or {}).get("bbox_mm") or {}),
            "model_id": session.get("model_id"),
            "dfm_score": (session.get("dfm") or {}).get("score"),
            "effective_prompt": session.get("effective_prompt"),
            "extracted_dims": json.loads(json.dumps(session.get("extracted_dims")))
            if isinstance(session.get("extracted_dims"), dict)
            else None,
            "reference_images": [dict(r) for r in (session.get("reference_images") or []) if isinstance(r, dict)],
        }
    )
    session["versions"] = versions[-_MAX_VERSIONS:]
    session["current_version"] = next_ver


def _write_build_manifest(
    session_id: str,
    session: dict[str, Any],
    build_key: str = "",
    cache_hit: bool = False,
) -> dict[str, Any]:
    """生成工业级可追溯 build_manifest.json（第 6 层：参数、脚本 SHA-256、物性、BRepCheck 与 DFM）。"""
    code = str(session.get("code") or "")
    metrics = dict(session.get("metrics") or {})
    vol_cm3 = float(metrics.get("volume_mm3") or 0.0) / 1000.0
    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "session_id": session_id,
        "part_name": str(session.get("title") or f"cad_{session_id}"),
        "current_version": session.get("current_version", 1),
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "script_sha256": hashlib.sha256(code.encode("utf-8")).hexdigest(),
        "build_key": build_key,
        "cache_hit": cache_hit,
        "model_id": session.get("model_id"),
        "kb_tags": list(session.get("kb_tags") or []),
        "attempts": session.get("attempts", 1),
        "resolved_params": dict(session.get("resolved_params") or {}),
        "geometry_verification": {
            "unit": metrics.get("unit", "MM"),
            "part_label": metrics.get("part_label"),
            "brep_valid": bool(metrics.get("is_valid", False)),
            "unified_same_domain": bool(metrics.get("unified_same_domain", False)),
            "faces_before_clean": metrics.get("faces_before_clean"),
            "faces_after_clean": metrics.get("faces"),
            "solids": metrics.get("solids"),
            "edges": metrics.get("edges"),
            "bbox_mm": metrics.get("bbox_mm"),
            "volume_mm3": metrics.get("volume_mm3"),
            "surface_area_mm2": metrics.get("surface_area_mm2"),
            "center_of_mass_mm": metrics.get("center_of_mass_mm"),
        },
        "mass_estimates_g": {
            "steel_45": round(vol_cm3 * 7.85, 2),
            "al_6061": round(vol_cm3 * 2.70, 2),
            "ss_304": round(vol_cm3 * 7.93, 2),
        },
        "build_id": session.get("build_id"),
        "confirmed_build_id": session.get("confirmed_build_id"),
        "dfm_report": session.get("dfm"),
        "visual_audit": session.get("visual_audit"),
    }
    adir = _artifact_dir(session_id, session)
    _write_json_atomic(adir / "build_manifest.json", manifest)
    sdir = _session_dir(session_id)
    if adir != sdir:
        _write_json_atomic(sdir / "build_manifest.json", manifest)
    return manifest


def get_engine_status() -> dict[str, Any]:
    """返回 Text-to-CAD 引擎与可选多模型状态（仅查包元数据，不在主进程加载 nanocct 原生库）。"""
    import importlib.metadata as importlib_metadata

    try:
        build123d_version: str | None = importlib_metadata.version("build123d")
    except importlib_metadata.PackageNotFoundError:
        build123d_version = None

    default_cfg = resolve_model_config(None)
    models = list_available_models()
    vlm = get_vlm_status()
    drawing_chain = get_drawing_vlm_chain()
    return {
        "build123d_ready": build123d_version is not None,
        "build123d_version": build123d_version,
        "warm_worker": True,
        "vlm_visual_critic": vlm["configured"],
        "vlm_model": vlm["model"],
        "drawing_vision_ready": bool(drawing_chain),
        "drawing_vlm_model": drawing_chain[0]["model"] if drawing_chain else None,
        "industrial_pipeline": {
            "unify_same_domain": True,
            "xcaf_step_unit": "MM",
            "brep_cache": True,
            "build_manifest": True,
        },
        "llm_configured": any(m["configured"] for m in models),
        "llm_model": default_cfg.id if default_cfg.configured else None,
        "models": models,
        "template_count": len(list_templates()),
    }


def _load_session(session_id: str) -> dict[str, Any]:
    meta_path = _session_meta_path(session_id)
    if not meta_path.is_file():
        raise FileNotFoundError(f"未找到建模会话：{session_id}")
    return json.loads(meta_path.read_text(encoding="utf-8"))


def _save_session(session_id: str, session: dict[str, Any]) -> None:
    sdir = _session_dir(session_id)
    sdir.mkdir(parents=True, exist_ok=True)
    if session.get("code"):
        (sdir / "model.py").write_text(str(session["code"]), encoding="utf-8")
    session["updated_at"] = time.time()
    _write_json_atomic(_session_meta_path(session_id), session)


def _attach_mesh(session_id: str, session: dict[str, Any], mesh: dict[str, Any] | None = None) -> dict[str, Any]:
    out = dict(session)
    # 过滤旧版历史会话中残留的模板自动引导话术
    if isinstance(out.get("history"), list):
        out["history"] = [
            h
            for h in out["history"]
            if not (
                h.get("role") == "assistant"
                and str(h.get("content") or "").startswith("已加载内置参数化模板「")
            )
        ]
    # 版本列表对外只返回轻量摘要（不含全量代码），减少响应体积
    raw_versions = list(session.get("versions") or [])
    out["versions"] = [
        {
            "version": v["version"],
            "timestamp": v.get("timestamp"),
            "note": v.get("note", ""),
            "bbox_mm": v.get("bbox_mm") or {},
            "model_id": v.get("model_id"),
            "dfm_score": v.get("dfm_score"),
        }
        for v in raw_versions
    ]
    if mesh is not None:
        out["mesh"] = mesh
    elif not str(session.get("code") or "").strip():
        # 从未验收成功的会话（首次生成失败）不读取任何残留 mesh.json，返回空预览
        out["mesh"] = None
    else:
        mesh_path = _artifact_dir(session_id, session) / "mesh.json"
        out["mesh"] = json.loads(mesh_path.read_text(encoding="utf-8")) if mesh_path.is_file() else None
    return out


def list_sessions(limit: int = 30) -> list[dict[str, Any]]:
    """按最近更新时间倒序列出历史建模会话摘要（Pillar 5）。"""
    if not TEXT_TO_CAD_DIR.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for meta_path in TEXT_TO_CAD_DIR.glob("*/session.json"):
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            items.append(
                {
                    "session_id": data.get("session_id") or meta_path.parent.name,
                    "title": data.get("title") or "未命名模型",
                    "model_id": data.get("model_id"),
                    "bbox_mm": (data.get("metrics") or {}).get("bbox_mm"),
                    "dfm_score": (data.get("dfm") or {}).get("score"),
                    "version_count": len(data.get("versions") or []),
                    "updated_at": float(data.get("updated_at") or meta_path.stat().st_mtime),
                }
            )
        except Exception:
            continue
    items.sort(key=lambda x: x["updated_at"], reverse=True)
    return items[:limit]


def delete_session(session_id: str) -> bool:
    """删除指定建模会话及其产物目录（带会话锁并清理锁表键，避免并发读写竞态）。"""
    lock = _get_session_lock(session_id)
    with lock:
        sdir = _session_dir(session_id)
        if not sdir.is_dir():
            raise FileNotFoundError(f"未找到建模会话：{session_id}")
        shutil.rmtree(sdir, ignore_errors=True)
    with _SESSION_LOCKS_GUARD:
        _SESSION_LOCKS.pop(session_id, None)
    return True


def get_session(session_id: str) -> dict[str, Any]:
    session = _load_session(session_id)
    if not session.get("dfm") and session.get("metrics"):
        session["dfm"] = evaluate_dfm(session["metrics"], prompt=session.get("title"))
    return _attach_mesh(session_id, session)


def create_from_template(template_id: str) -> dict[str, Any]:
    """从内置参数化模板创建会话并立即在常驻热核沙箱中编译出 3D 模型与 DFM 体检。"""
    tpl = get_template(template_id)
    if tpl is None:
        raise FileNotFoundError(f"未找到模板：{template_id}")

    session_id = uuid.uuid4().hex[:12]
    sdir = _session_dir(session_id)
    with tempfile.TemporaryDirectory(prefix="t2c_tpl_stage_") as stage_tmp:
        staging_dir = Path(stage_tmp)
        run = execute_cad_script(tpl.code, output_dir=staging_dir, part_name=tpl.name)
        if not run.ok:
            raise RuntimeError(f"模板 {tpl.name} 编译失败：{run.error}")
        build_id = f"b1_{(run.build_key or session_id)[:8]}"
        rel_artifact_dir = _commit_candidate_artifacts(
            staging_dir,
            sdir,
            build_id=build_id,
            code=tpl.code,
            preview_only=False,
            cache_hit=run.cache_hit,
        )

    dfm = evaluate_dfm(run.metrics, prompt=tpl.name)
    session: dict[str, Any] = {
        "session_id": session_id,
        "title": tpl.name,
        "code": tpl.code,
        "draft_code": tpl.code,
        "build_id": build_id,
        "build_key": run.build_key,
        "materialized_build_key": run.build_key,
        "artifact_dir": rel_artifact_dir,
        "confirmed_build_id": None,
        "preview_synced": True,
        "params_schema": run.params_schema,
        "resolved_params": run.resolved_params,
        "metrics": run.metrics,
        "dfm": dfm,
        "kb_tags": [],
        "exports": run.exports,
        "build_ms": round(run.elapsed_ms, 1),
        "cache_hit": run.cache_hit,
        "attempts": 1,
        "error": None,
        "versions": [],
        "history": [],
        "created_at": time.time(),
        "updated_at": time.time(),
    }
    _record_version(session, f"加载模板：{tpl.name}")
    _save_session(session_id, session)
    _write_build_manifest(session_id, session, build_key=run.build_key, cache_hit=run.cache_hit)
    record_audit_event("template", session_id=session_id, ok=True, build_ms=run.elapsed_ms, dfm_score=dfm["score"])
    return _attach_mesh(session_id, session, mesh=run.mesh)


def _format_interference_defect(res: SandboxResult) -> str | None:
    """将装配体严重穿模干涉（含精确重叠坐标区间）格式化为可直接指导 AI 修复的诊断文本。"""
    if not res.ok:
        return None
    solids = int((res.metrics or {}).get("solids") or 0)
    if solids <= 1:
        return None
    interferences = [
        c
        for c in ((res.metrics or {}).get("interferences") or [])
        if float(c.get("volume_mm3") or 0.0) >= 10.0
    ]
    if not interferences:
        return None
    desc_items: list[str] = []
    for c in interferences[:4]:
        item = f"{c.get('part_a')} 与 {c.get('part_b')} 重叠 {float(c.get('volume_mm3') or 0.0):.1f} mm³"
        cbb = c.get("clash_bbox_mm")
        if isinstance(cbb, dict) and cbb.get("x") and cbb.get("y") and cbb.get("z"):
            item += f"（重叠区 X:{cbb['x']} Y:{cbb['y']} Z:{cbb['z']} mm）"
        desc_items.append(item)
    return (
        f"检测到装配体存在 {len(interferences)} 处实体穿模干涉：{'；'.join(desc_items)}。"
        "请直接对被插入零件在对应重叠坐标处执行 Mode.SUBTRACT 补开避让孔/槽（留 0.1~0.2mm 间隙），"
        "或调整其中一个零件的空间坐标使其错开，彻底消除实体重叠。"
    )


def _check_geometry_integrity(
    res: SandboxResult,
    *,
    allow_multi_solid: bool = True,
) -> str | None:
    """工业级硬几何门禁：拦截执行失败、空实体、非装配体悬空分离实体与无效 B-Rep 拓扑。"""
    if not res.ok:
        return res.error or "建模脚本执行失败"
    solids = int((res.metrics or {}).get("solids") or 0)
    if solids == 0:
        return "生成的几何体不包含有效封闭实体（solids=0），请确保返回完整 3D Solid/Part。"
    if solids > 1 and not allow_multi_solid:
        return (
            f"检测到生成的模型包含 {solids} 个分离的悬空实体，但需求是单个零件。"
            "请确保所有加强筋、凸台或子特征与主体有至少 0.5mm 重叠融合，"
            "同时检查是否因孔径/槽宽大于立板或主体壁宽而把实体切穿断开（例如轴承座立板宽度必须大于轴承孔外径 + 2×壁厚），最终合并为单一实体（solids=1）。"
        )
    if not bool((res.metrics or {}).get("is_valid", True)):
        return "生成的 B-Rep 实体未通过 OpenCASCADE 有效性检验（可能存在自相交或非法倒角），请简化倒角/布尔运算。"
    return None


def _tag_inspection_png(sdir: Path, build_key: str | None) -> None:
    """记录当前四视图审图 PNG 所属的 build_key，防止缓存切换或重算后误用旧图。"""
    key_file = sdir / ".inspection_4view.key"
    if build_key:
        try:
            key_file.write_text(str(build_key), encoding="utf-8")
        except OSError:
            pass
    else:
        key_file.unlink(missing_ok=True)


def _read_inspection_png_key(sdir: Path) -> str | None:
    key_file = sdir / ".inspection_4view.key"
    if not key_file.is_file():
        return None
    try:
        return key_file.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _prune_old_build_dirs(session_dir: Path, *, keep_rel: str, max_keep: int = _MAX_RETAINED_BUILD_DIRS) -> None:
    """清理过旧的不可变构建目录，保留当前指针目录及最近若干历史构建以防并发读取失效。"""
    builds_root = session_dir / "builds"
    if not builds_root.is_dir():
        return
    keep_name = Path(keep_rel).name
    dirs = [d for d in builds_root.iterdir() if d.is_dir() and not d.name.startswith(".tmp_")]
    if len(dirs) <= max_keep:
        return
    dirs.sort(key=lambda d: d.stat().st_mtime, reverse=True)
    for old in dirs[max_keep:]:
        if old.name == keep_name:
            continue
        shutil.rmtree(old, ignore_errors=True)


def _commit_candidate_artifacts(
    staging_dir: Path,
    target_dir: Path,
    *,
    build_id: str,
    code: str = "",
    preview_only: bool = False,
    cache_hit: bool = False,
) -> str:
    """将验收通过的候选产物完整写入独立不可变版本目录，全部成功后再原子重命名；中途中断绝不产生混合版本。"""
    builds_root = target_dir / "builds"
    builds_root.mkdir(parents=True, exist_ok=True)
    safe_bid = _SAFE_PART_NAME_RE.sub("_", str(build_id or "build")).strip("_")[:32] or "build"
    token = uuid.uuid4().hex[:8]
    tmp_dir = builds_root / f".tmp_{safe_bid}_{token}"
    final_dir = builds_root / f"{safe_bid}_{token}"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        copy_names = ["mesh.json", "inspection_4view.png", ".inspection_4view.key"]
        if not preview_only or cache_hit:
            copy_names = ["model.step", "model.stl", "model.brep"] + copy_names
        for fname in copy_names:
            src = staging_dir / fname
            if src.is_file():
                shutil.copy2(src, tmp_dir / fname)
        if code:
            (tmp_dir / "model.py").write_text(str(code), encoding="utf-8")
        tmp_dir.rename(final_dir)
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    rel_dir = f"builds/{final_dir.name}"
    _prune_old_build_dirs(target_dir, keep_rel=rel_dir)
    return rel_dir


def _compute_visual_context_digest(session: dict[str, Any]) -> str:
    """计算当前构建版本的视觉审图上下文摘要（涵盖 build_id / build_key / 参考图列表 / 有效规格）。"""
    refs = [
        (str(r.get("image_id") or ""), str(r.get("stored_name") or ""))
        for r in (session.get("reference_images") or [])
        if isinstance(r, dict)
    ]
    payload = {
        "build_id": session.get("build_id"),
        "build_key": session.get("build_key"),
        "reference_images": refs,
        "effective_prompt": session.get("effective_prompt"),
        "extracted_dims": session.get("extracted_dims"),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _bind_visual_audit_key(
    visual_audit: dict[str, Any] | None,
    build_key: str | None,
    *,
    build_id: str | None = None,
    context_digest: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any] | None:
    if not isinstance(visual_audit, dict):
        return None
    out = dict(visual_audit)
    if build_key:
        out["build_key"] = build_key
    if build_id:
        out["build_id"] = build_id
    if context_digest:
        out["context_digest"] = context_digest
    if request_id:
        out["request_id"] = request_id
    return out


def _keep_matching_visual_audit(
    existing_audit: Any,
    build_key: str | None,
    *,
    build_id: str | None = None,
    context_digest: str | None = None,
) -> dict[str, Any] | None:
    """仅当已有审图结论明确归属当前 build_key / build_id / 上下文摘要时保留，避免换图或重建沿用旧分数。"""
    if not isinstance(existing_audit, dict):
        return None
    if not (build_key and existing_audit.get("build_key") == build_key):
        return None
    if build_id and existing_audit.get("build_id") and existing_audit.get("build_id") != build_id:
        return None
    if context_digest and existing_audit.get("context_digest") and existing_audit.get("context_digest") != context_digest:
        return None
    return existing_audit


def classify_cad_error(error: str, tb: str = "") -> dict[str, str]:
    """对建模/核验失败进行根因分类，指导第一次局部修复与第二次备用策略切换。"""
    combined = f"{error or ''}\n{tb or ''}".lower()
    if any(k in combined for k in ("syntaxerror", "语法错误", "was never closed", "indentationerror", "invalid character")):
        return {
            "category": "syntax_error",
            "label": "Python 语法错误",
            "guidance": "修正括号闭合、缩进或全角标点语法错误，确保代码精简完整（建议 120 行以内）。",
        }
    if any(k in combined for k in ("attributeerror", "typeerror", "nameerror", "no attribute", "unexpected keyword", "workplane")):
        return {
            "category": "api_error",
            "label": "build123d API 错误",
            "guidance": "修正错误的 API 名称或参数签名（严禁混用 CadQuery 语法，优先使用 build123d 0.15 标准原语或 machining_cad 函数）。",
        }
    if any(k in combined for k in ("fillet", "chamfer", "倒角", "圆角", "chfi3d")):
        return {
            "category": "fillet_error",
            "label": "圆角/倒角失败",
            "guidance": "严格按「主体 → 布尔开孔 → 最后倒角」顺序，用空间坐标/几何类型筛选边，避免对相切退化边倒圆角。",
        }
    if any(k in combined for k in ("sweep", "loft", "pipe", "扫掠", "放样", "helix")):
        return {
            "category": "sweep_error",
            "label": "扫掠/放样失败",
            "guidance": "检查扫掠路径连续性与截面法平面方向；若仍失败，改用分段基础实体融合（如直杆+圆环体切片或 machining_cad.l_bent_rod）。",
        }
    if any(k in combined for k in ("solids=0", "零体积", "null shape", "empty", "不包含有效封闭实体")):
        return {
            "category": "zero_volume_error",
            "label": "零体积实体",
            "guidance": "检查草图闭合性、旋转平面与布尔切除顺序，避免切空主体；开口卷筒/卡环请改用扇形圆柱布尔切除或 machining_cad.split_sleeve。",
        }
    if any(k in combined for k in ("分离的悬空实体", "缺失", "零件数量不足")):
        return {
            "category": "detached_or_missing_part",
            "label": "实体分离/零件缺失",
            "guidance": "确保单零件各子特征至少重叠 0.5mm 融合（优先整块拉伸再切槽）；装配体请核对是否遗漏零件。",
        }
    if any(k in combined for k in ("弯头", "切点", "中心高度", "穿模干涉", "重叠", "坐标")):
        return {
            "category": "coordinate_error",
            "label": "空间坐标/连接关系错误",
            "guidance": "重新核对基准原点、弯头圆心与切点高度公式（水平段中心 = 直段高 + 弯半径），装配干涉处调用 cut_clearance 扣除避让。",
        }
    if any(k in combined for k in ("外包尺寸", "总高度", "孔数量", "沉孔", "盲孔深度", "平台高度", "直径", "图纸结构化尺寸")):
        return {
            "category": "dimension_error",
            "label": "尺寸/特征核验偏差",
            "guidance": "逐项核对 PARAMS 默认值与 Z 基准拉伸高度，确保最终 OCCT 实测尺寸、台阶高度与孔特征严格匹配图纸目标。",
        }
    if any(k in combined for k in ("std_fail", "stdfail_notdone", "brep", "boolean", "有效性检验", "布尔")):
        return {
            "category": "boolean_error",
            "label": "布尔运算失败",
            "guidance": "调整布尔顺序，通孔/切槽工具体上下各多伸 1.0mm 避开共面奇异，或切换备用几何构造方法。",
        }
    return {
        "category": "visual_structure_error",
        "label": "局部结构/视觉审图偏差",
        "guidance": "对照参考工程图与 OCCT 实测差异，仅定向修正存在结构偏差的特征或子零件函数。",
    }


def _decide_repair_strategy(
    *,
    attempt: int,
    err_cat: str,
    target_feature_id: str | None,
    measured_delta: float | None,
    current_failed_feature_ids: list[str],
    prev_attempt: dict[str, Any] | None,
) -> tuple[bool, str]:
    """根据连续两轮修复的 (error_category, target_feature_id, measured_delta) 决定是否切换备用建模策略。"""
    hard_switch_categories = {
        "boolean_error",
        "zero_volume_error",
        "sweep_error",
        "detached_or_missing_part",
        "fillet_error",
        "coordinate_error",
    }
    severe_geometry_categories = {
        "boolean_error",
        "zero_volume_error",
        "sweep_error",
        "detached_or_missing_part",
    }
    if attempt < 2 or not isinstance(prev_attempt, dict):
        return False, ""

    prev_cat = prev_attempt.get("error_category")
    prev_fid = prev_attempt.get("target_feature_id")
    prev_delta = prev_attempt.get("measured_delta")

    # 1. 连续两轮指向同一特征：依据实测偏差是否显著收敛决定继续局部微调还是切换备用策略
    if target_feature_id and prev_fid and target_feature_id == prev_fid:
        if (
            measured_delta is not None
            and prev_delta is not None
            and float(prev_delta) > 0
            and float(measured_delta) < float(prev_delta) * 0.7
            and err_cat not in severe_geometry_categories
        ):
            return (
                False,
                f"上一次局部修复已显著改善特征 {target_feature_id}（偏差由 {float(prev_delta):g} 收敛至 {float(measured_delta):g}），"
                "请沿当前构造思路继续局部微调以彻底消除残余偏差。",
            )
        delta_desc = (
            f"（偏差由 {float(prev_delta):g} 变为 {float(measured_delta):g}）"
            if (prev_delta is not None and measured_delta is not None)
            else ""
        )
        return (
            True,
            f"上一次局部修复未能有效改善特征 {target_feature_id}{delta_desc}，已切换为备用建模策略。",
        )

    # 2. 上一轮故障特征已被修复且本轮出现新特征非严重几何错误：保持局部定向修复
    if prev_fid and target_feature_id and target_feature_id != prev_fid:
        if prev_fid not in current_failed_feature_ids and err_cat not in severe_geometry_categories:
            return (
                False,
                f"上一次修复已解决特征 {prev_fid}，本轮转向新故障特征 {target_feature_id} 进行局部定向修复。",
            )
        return (
            True,
            f"故障未收敛或涉及结构性几何错误（{err_cat}），已切换为备用建模策略。",
        )

    # 3. 无结构化特征 ID（如语法/API/纯布尔/视觉错误）：沿用根因分类回退判定
    use_switch = (err_cat == prev_cat) or (err_cat in hard_switch_categories)
    note = f"同类错误（{err_cat}）持续出现，已切换为备用建模策略。" if use_switch else ""
    return use_switch, note


def _run_generate_repair_loop(
    *,
    session_id: str,
    part_title: str,
    clean_prompt: str,
    used_model_id: str,
    initial_code: str,
    sdir: Path,
    vlm_enabled: bool,
    vlm_model_name: str,
    assembly_expected: bool,
    notify: Any,
    extracted_dims: dict[str, Any] | None = None,
    reference_image_paths: list[Path] | None = None,
) -> tuple[str, SandboxResult, int, list[str], dict[str, Any] | None, str | None]:
    """统一「执行 -> 确定性图纸尺寸校验 -> 几何与双图视觉验收 -> 自动纠错」闭环：保证末轮结果必过验收，且修复保留完整融合规格。"""
    code = initial_code
    attempts = 1
    run: SandboxResult = execute_cad_script(
        code,
        output_dir=sdir,
        part_name=part_title,
        render_inspection_png=vlm_enabled,
    )
    repair_notes: list[str] = []
    visual_audit: dict[str, Any] | None = None
    final_defect: str | None = None
    attempt_history: list[dict[str, Any]] = []

    while True:
        visual_audit = None
        hard_defect = _check_geometry_integrity(run, allow_multi_solid=assembly_expected)
        # 装配体穿模属于可自愈软门禁：有修复额度时带上精确重叠坐标让 AI 自动修复；
        # 若修复额度已用尽且所有 B-Rep 实体合法有效，则放行交付模型并在 DFM 面板醒目标红告警，绝不让用户空手报错
        clash_defect = _format_interference_defect(run) if (hard_defect is None and assembly_expected) else None
        # P0 硬门禁：每轮（包含最后一轮）都必须核对已确认的图纸结构化尺寸，绝不允许修复耗尽后静默放行尺寸错误模型
        spec_report = (
            verify_metrics_against_spec_detailed(run.metrics, extracted_dims)
            if (run.ok and hard_defect is None and extracted_dims)
            else None
        )
        spec_issues = (spec_report or {}).get("issues") or []
        spec_failed_diags = [
            d
            for d in ((spec_report or {}).get("diagnostics") or [])
            if isinstance(d, dict) and d.get("status") == "fail"
        ]
        spec_defect = f"图纸结构化尺寸核验未通过：{'；'.join(spec_issues)}" if spec_issues else None
        defect = hard_defect or (clash_defect if attempts <= MAX_REPAIR_ATTEMPTS else None) or spec_defect
        if run.ok and defect is None and vlm_enabled:
            ref_hint = f"（双图对照 {len(reference_image_paths)} 张参考工程图）" if reference_image_paths else ""
            notify("vlm", f"编译通过，正在调用视觉大模型（{vlm_model_name}）进行四视图看图验收{ref_hint}...")
            png_path = sdir / "inspection_4view.png"
            if not png_path.is_file():
                try:
                    render_inspection_png_on_demand(
                        code,
                        output_dir=sdir,
                        params=run.resolved_params,
                        part_name=part_title,
                    )
                except Exception:
                    logger.warning("按需渲染四视图审图 PNG 失败", exc_info=True)
            if png_path.is_file():
                _tag_inspection_png(sdir, run.build_key)
            visual_audit = critique_four_view_png(
                png_path,
                clean_prompt,
                run.metrics,
                reference_image_paths=reference_image_paths,
                extracted_dims=extracted_dims,
            )
            if visual_audit.get("enabled") and visual_audit.get("approved") is False:
                issues_list = [str(x).strip() for x in (visual_audit.get("issues") or []) if str(x).strip()]
                reason = (
                    "；".join(issues_list)
                    if issues_list
                    else str(visual_audit.get("summary") or "视觉模型判定模型与需求不符")
                )
                defect = f"视觉审图未通过：{reason}"

        final_defect = defect
        if run.ok and final_defect is None:
            break
        if attempts > MAX_REPAIR_ATTEMPTS:
            break

        err_reason = final_defect or run.error or "未知几何错误"
        tb_text = run.traceback or err_reason
        err_diag = classify_cad_error(err_reason, tb_text)
        err_cat = err_diag["category"]

        # 追踪本轮主故障特征 (error_category, target_feature_id, measured_delta)
        primary_diag = spec_failed_diags[0] if spec_failed_diags else None
        target_feature_id = str(primary_diag.get("feature_id")) if primary_diag and primary_diag.get("feature_id") else None
        measured_delta = primary_diag.get("delta") if primary_diag else None
        current_failed_fids = [str(d["feature_id"]) for d in spec_failed_diags if d.get("feature_id")]

        prev_attempt = attempt_history[-1] if attempt_history else None
        use_switch, improvement_note = _decide_repair_strategy(
            attempt=attempts,
            err_cat=err_cat,
            target_feature_id=target_feature_id,
            measured_delta=measured_delta,
            current_failed_feature_ids=current_failed_fids,
            prev_attempt=prev_attempt,
        )
        repair_mode = "switch_strategy" if use_switch else "local_fix"
        strategy_ctx = ""
        if use_switch:
            strategy_ctx, _ = retrieve_modeling_strategies(
                clean_prompt,
                extracted_dims=extracted_dims,
                prefer_fallback=True,
                failed_diagnostics=spec_failed_diags or None,
            )
        attempt_history.append(
            {
                "attempt": attempts,
                "error_category": err_cat,
                "target_feature_id": target_feature_id,
                "measured_delta": measured_delta,
                "failed_feature_ids": current_failed_fids,
            }
        )

        logger.info(
            "Text-to-CAD 触发自动几何纠错",
            extra={
                "session_id": session_id,
                "attempt": attempts,
                "model_id": used_model_id,
                "error_category": err_cat,
                "target_feature_id": target_feature_id,
                "measured_delta": measured_delta,
                "repair_mode": repair_mode,
                "error": err_reason,
            },
        )
        mode_label = "切换备用建模策略" if use_switch else "局部定向修复"
        notify("repair", f"检测到{err_diag['label']}，正在进行第 {attempts} 次自动纠错（{mode_label}）...")
        attempts += 1
        try:
            fix_summary, fixed_code = repair_cad_code(
                original_prompt=clean_prompt,
                failed_code=code,
                error=err_reason,
                tb=tb_text,
                model_id=used_model_id,
                extracted_dims=extracted_dims,
                error_category=f"{err_cat} ({err_diag['label']})",
                repair_mode=repair_mode,
                repair_guidance=err_diag["guidance"],
                strategy_context=strategy_ctx,
                target_feature_id=target_feature_id,
                failed_diagnostics=spec_failed_diags or None,
                improvement_note=improvement_note,
            )
            code = fixed_code
            repair_notes.append(fix_summary)
            run = execute_cad_script(
                code,
                output_dir=sdir,
                part_name=part_title,
                render_inspection_png=vlm_enabled,
            )
        except Exception as repair_exc:  # noqa: BLE001 - LLM 外部边界
            logger.exception("Text-to-CAD 自动修复调用失败")
            repair_notes.append(f"自动修复失败：{repair_exc}")
            final_defect = f"{err_reason}（自动修复调用失败：{repair_exc}）"
            break

    return code, run, attempts, repair_notes, visual_audit, final_defect


def generate_or_refine(
    prompt: str = "",
    session_id: str | None = None,
    model_id: str | None = None,
    emit: Any = None,
    reference_image_ids: list[str] | None = None,
    extracted_dims: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """自然语言 / 2D 工程图多模态生成新模型，或在已有会话基础上多轮迭代修改（支持 SSE 进度回调、国标 RAG 与三层自愈）。"""
    def _notify(stage: str, message: str, **extra: Any) -> None:
        if callable(emit):
            emit({"stage": stage, "message": message, **extra})

    clean_prompt = (prompt or "").strip()
    ref_ids = [str(x).strip() for x in (reference_image_ids or []) if str(x).strip()]
    if not clean_prompt and not ref_ids:
        raise ValueError("请输入零件建模描述或上传 2D 工程图")

    uploaded_records = load_uploaded_drawings(ref_ids) if ref_ids else []

    if session_id:
        session = _load_session(session_id)
    else:
        session_id = uuid.uuid4().hex[:12]
        default_title = clean_prompt[:28] if clean_prompt else (
            f"工程图：{Path(uploaded_records[0].get('filename', '零件')).stem[:20]}" if uploaded_records else "新建零件"
        )
        session = {
            "session_id": session_id,
            "title": default_title,
            "code": "",
            "params_schema": [],
            "resolved_params": {},
            "metrics": {},
            "dfm": None,
            "kb_tags": [],
            "exports": {},
            "build_ms": 0.0,
            "attempts": 0,
            "error": None,
            "versions": [],
            "history": [],
            "reference_images": [],
            "extracted_dims": None,
            "effective_prompt": None,
            "created_at": time.time(),
            "updated_at": time.time(),
        }

    sdir = _session_dir(session_id)
    effective_prompt = clean_prompt
    active_extracted_dims: dict[str, Any] | None = (
        dict(extracted_dims) if isinstance(extracted_dims, dict) and extracted_dims else None
    )
    drawing_warnings: list[str] = []
    drawing_vlm_used: str | None = None

    if uploaded_records:
        if active_extracted_dims and clean_prompt:
            # 用户已通过「✨ 识图融合」预提取规格；同步把本次文字中的显式尺寸修改合并进去，避免旧值冲突
            effective_prompt = clean_prompt
            active_extracted_dims = reconcile_extracted_dims_with_text(active_extracted_dims, clean_prompt)
        else:
            _notify("drawing", f"正在用多模态视觉模型精读 {len(uploaded_records)} 张工程图并提取尺寸规格...")
            try:
                spec_res = extract_spec_from_drawings(
                    uploaded_records,
                    user_text=clean_prompt,
                    has_existing_model=bool(str(session.get("code") or "").strip()),
                    current_title=str(session.get("title") or "") or None,
                )
                effective_prompt = str(spec_res.get("spec_prompt") or clean_prompt).strip()
                active_extracted_dims = spec_res.get("extracted_dims") or None
                drawing_warnings = list(spec_res.get("warnings") or [])
                drawing_vlm_used = str(spec_res.get("model") or "") or None
            except Exception as exc:  # noqa: BLE001
                if clean_prompt:
                    logger.warning("工程图自动识图失败，清除旧图约束并回退至纯文字提示词：%s", exc)
                    drawing_warnings.append(f"工程图识图暂不可用，已清除旧图约束并仅按本次文字描述继续建模：{exc}")
                    effective_prompt = clean_prompt
                    # 换图识图失败时绝不继承上一张图的旧尺寸约束
                    active_extracted_dims = None
                else:
                    raise RuntimeError(f"工程图识别失败且未提供文字描述：{exc}") from exc
        active_ref_paths = [Path(r["path"]) for r in uploaded_records if Path(r["path"]).is_file()]
    else:
        if active_extracted_dims is None and isinstance(session.get("extracted_dims"), dict):
            # 纯文字多轮追改：先按本次文字更新/覆盖明确修改的尺寸字段，避免旧高度与新需求打架
            active_extracted_dims = reconcile_extracted_dims_with_text(session.get("extracted_dims"), clean_prompt)
        elif active_extracted_dims is not None:
            active_extracted_dims = reconcile_extracted_dims_with_text(active_extracted_dims, clean_prompt)
        active_ref_paths = _resolve_session_reference_paths(session_id, session.get("reference_images"))

    _notify("kb", "正在检索国标工程知识库与高阶特征库...")
    llm_started = time.perf_counter()

    def _on_llm_progress(code_chars: int, reasoning_chars: int) -> None:
        if reasoning_chars > 0 and code_chars == 0:
            _notify("llm", f"推理模型深度空间推演中（已思考 {reasoning_chars} 字）...", chars=reasoning_chars)
        else:
            _notify("llm", f"正在生成参数化 build123d 代码（已输出 {code_chars} 字）...", chars=code_chars)

    gen_kwargs: dict[str, Any] = {
        "prompt": effective_prompt,
        "history": session.get("history") or [],
        "current_code": session.get("code") or None,
        "current_params": session.get("resolved_params") or None,
        "model_id": model_id,
    }
    if active_extracted_dims:
        gen_kwargs["extracted_dims"] = active_extracted_dims
    if callable(emit):
        gen_kwargs["on_progress"] = _on_llm_progress
    summary, code, used_model_id, kb_tags, token_usage = generate_cad_code(**gen_kwargs)
    llm_ms = (time.perf_counter() - llm_started) * 1000.0
    _notify("compile", "代码已生成，正在热核沙箱编译与拓扑清洗（UnifySameDomain + ShapeFix）...")

    vlm_cfg = get_vlm_status()
    vlm_enabled = bool(vlm_cfg.get("configured"))
    vlm_model_name = str(vlm_cfg.get("model") or "VLM")
    part_title = str(session.get("title") or effective_prompt[:28])
    assembly_expected = is_assembly_intent(effective_prompt) or is_assembly_intent(session.get("title"))
    with tempfile.TemporaryDirectory(prefix="t2c_gen_stage_") as stage_tmp:
        staging_dir = Path(stage_tmp)
        code, run, attempts, repair_notes, visual_audit, final_defect = _run_generate_repair_loop(
            session_id=session_id,
            part_title=part_title,
            clean_prompt=effective_prompt,
            used_model_id=used_model_id,
            initial_code=code,
            sdir=staging_dir,
            vlm_enabled=vlm_enabled,
            vlm_model_name=vlm_model_name,
            assembly_expected=assembly_expected,
            notify=_notify,
            extracted_dims=active_extracted_dims,
            reference_image_paths=active_ref_paths or None,
        )

        now = time.time()
        history: list[dict[str, Any]] = list(session.get("history") or [])
        user_history_text = clean_prompt or f"【附 {len(uploaded_records)} 张工程图直接建模】"
        if uploaded_records and clean_prompt:
            user_history_text = f"{clean_prompt}\n（附 {len(uploaded_records)} 张参考工程图）"
        history.append({"role": "user", "content": user_history_text, "timestamp": now})

        if run.ok and final_defect is None:
            dfm = evaluate_dfm(run.metrics, prompt=f"{session.get('title', '')} {effective_prompt}")
            assistant_msg = summary
            if drawing_vlm_used:
                assistant_msg += f"\n（已由 {drawing_vlm_used} 识图融合 {len(uploaded_records)} 张参考工程图）"
            if drawing_warnings:
                assistant_msg += f"\n⚠️ 识图提醒：{'；'.join(drawing_warnings[:3])}"
            if kb_tags:
                assistant_msg += f"\n（已参考国标/模板知识：{'、'.join(kb_tags)}）"
            bound_audit = _bind_visual_audit_key(visual_audit, run.build_key)
            if bound_audit and bound_audit.get("enabled") and bound_audit.get("score") is not None:
                ref_cnt = int(bound_audit.get("reference_count") or 0)
                audit_tag = f"双图对照验收({ref_cnt}张原图)" if ref_cnt > 0 else "四视图视觉验收"
                assistant_msg += f"\n（{audit_tag}：{bound_audit['score']} 分 · {bound_audit.get('summary', '')}）"
            if attempts > 1:
                assistant_msg += f"\n（经过 {attempts - 1} 次自动几何纠错后已通过编译与体检）"
            rem_clashes = [
                c
                for c in ((run.metrics or {}).get("interferences") or [])
                if float(c.get("volume_mm3") or 0.0) >= 10.0
            ]
            if rem_clashes:
                clash_summary = "、".join(
                    f"{c.get('part_a')}↔{c.get('part_b')}({float(c.get('volume_mm3') or 0.0):.1f}mm³)"
                    for c in rem_clashes[:3]
                )
                assistant_msg += (
                    f"\n⚠️ 已完成几何生成并尝试自动消除干涉，但仍残留 {len(rem_clashes)} 处装配穿模"
                    f"（{clash_summary}），详见右侧 DFM 面板，可点击「完全炸开」排查或继续对话微调。"
                )
            history.append({"role": "assistant", "content": assistant_msg, "timestamp": time.time()})
            with _get_session_lock(session_id):
                latest = _load_session(session_id) if _session_meta_path(session_id).is_file() else session
                next_ver_num = len(latest.get("versions") or []) + 1
                build_id = f"b{next_ver_num}_{(run.build_key or session_id)[:8]}"
                if (staging_dir / "inspection_4view.png").is_file():
                    _tag_inspection_png(staging_dir, run.build_key)
                rel_artifact_dir = _commit_candidate_artifacts(
                    staging_dir,
                    sdir,
                    build_id=build_id,
                    code=code,
                    preview_only=False,
                    cache_hit=run.cache_hit,
                )
                persisted_refs = (
                    _persist_session_references(session_id, uploaded_records)
                    if uploaded_records
                    else list(latest.get("reference_images") or [])
                )
                latest.update(
                    {
                        "code": code,
                        "draft_code": code,
                        "build_id": build_id,
                        "build_key": run.build_key,
                        "materialized_build_key": run.build_key,
                        "artifact_dir": rel_artifact_dir,
                        "preview_synced": True,
                        "model_id": used_model_id,
                        "kb_tags": kb_tags,
                        "params_schema": run.params_schema,
                        "resolved_params": run.resolved_params,
                        "metrics": run.metrics,
                        "dfm": dfm,
                        "visual_audit": bound_audit,
                        "exports": run.exports,
                        "build_ms": round(run.elapsed_ms, 1),
                        "cache_hit": run.cache_hit,
                        "attempts": attempts,
                        "error": None,
                        "history": history,
                        "effective_prompt": effective_prompt,
                        "extracted_dims": active_extracted_dims,
                        "reference_images": persisted_refs,
                    }
                )
                ctx_digest = _compute_visual_context_digest(latest)
                latest["visual_audit"] = _bind_visual_audit_key(
                    visual_audit,
                    run.build_key,
                    build_id=build_id,
                    context_digest=ctx_digest,
                )
                note_prefix = "图纸建模：" if uploaded_records else "对话："
                _record_version(latest, f"{note_prefix}{(clean_prompt or part_title)[:32]}")
                _save_session(session_id, latest)
                _write_build_manifest(session_id, latest, build_key=run.build_key, cache_hit=run.cache_hit)
                session = latest
            record_audit_event(
                "generate",
                session_id=session_id,
                model_id=used_model_id,
                ok=True,
                attempts=attempts,
                build_ms=run.elapsed_ms,
                llm_ms=llm_ms,
                prompt_tokens=token_usage.get("prompt", 0),
                completion_tokens=token_usage.get("completion", 0),
                dfm_score=dfm["score"],
            )
            return _attach_mesh(session_id, session, mesh=run.mesh)

    err_msg = final_defect or run.error or "建模脚本执行失败"
    history.append(
        {
            "role": "assistant",
            "content": f"生成的代码经过 {attempts} 次尝试仍未通过几何编译：{err_msg}\n您可以简化描述重试，或在右侧「参数化代码」标签页手动修改后点击运行。",
            "timestamp": time.time(),
            "is_error": True,
        }
    )
    # 候选目录已自动丢弃，原 artifact_dir 中的 mesh.json/model.step/model.stl 完好无损；
    # 仅更新 draft_code 与 error，绝不覆盖上一次成功构建的 code/metrics/build_id/build_key/artifact_dir
    with _get_session_lock(session_id):
        latest = _load_session(session_id) if _session_meta_path(session_id).is_file() else session
        latest.update(
            {
                "draft_code": code,
                "model_id": used_model_id,
                "kb_tags": kb_tags,
                "build_ms": round(run.elapsed_ms, 1),
                "attempts": attempts,
                "error": err_msg,
                "history": history,
            }
        )
        _save_session(session_id, latest)
        session = latest
    record_audit_event(
        "generate",
        session_id=session_id,
        model_id=used_model_id,
        ok=False,
        attempts=attempts,
        build_ms=run.elapsed_ms,
        llm_ms=llm_ms,
        prompt_tokens=token_usage.get("prompt", 0),
        completion_tokens=token_usage.get("completion", 0),
        error=err_msg,
    )
    return _attach_mesh(session_id, session)


def rebuild_session(
    session_id: str,
    params: dict[str, Any] | None = None,
    code: str | None = None,
    preview_only: bool = False,
) -> dict[str, Any]:
    """不调用 LLM，直接按新参数或手工修改后的代码在常驻热核沙箱中重新编译模型（支持预览/精算分离）。"""
    session = _load_session(session_id)
    code_changed = bool(code is not None and code.strip() and code.strip() != str(session.get("code") or "").strip())
    target_code = code if (code is not None and code.strip()) else str(session.get("code") or "")
    if not target_code.strip():
        raise ValueError("当前会话没有可执行的建模代码")

    sdir = _session_dir(session_id)
    target_params = params if params is not None else dict(session.get("resolved_params") or {})
    with tempfile.TemporaryDirectory(prefix="t2c_rebuild_stage_") as stage_tmp:
        staging_dir = Path(stage_tmp)
        run = execute_cad_script(
            target_code,
            output_dir=staging_dir,
            params=target_params,
            part_name=str(session.get("title") or f"cad_{session_id}"),
            preview_only=preview_only,
        )

        geo_err = _check_geometry_integrity(run, allow_multi_solid=True)
        if geo_err is not None:
            # 候选目录直接丢弃，原 artifact_dir 中上一次成功构建的网格与导出文件完好无损
            with _get_session_lock(session_id):
                latest = _load_session(session_id)
                latest["draft_code"] = target_code
                latest["error"] = geo_err
                latest["build_ms"] = round(run.elapsed_ms, 1)
                _save_session(session_id, latest)
            raise RuntimeError(geo_err)

        dfm = evaluate_dfm(run.metrics, prompt=session.get("title"))
        exports_state = dict(run.exports)
        if preview_only:
            # 预览模式跳过磁盘 STEP/STL 写出，但点击下载/归档/找相似时会自动按需补算，保持前端按钮可点击
            exports_state["step"] = True
            exports_state["stl"] = True
            exports_state["deferred"] = True

        with _get_session_lock(session_id):
            latest = _load_session(session_id)
            ver_num = int(latest.get("current_version") or len(latest.get("versions") or []) or 1) + (
                1 if code_changed else 0
            )
            build_id = f"b{ver_num}_{(run.build_key or session_id)[:8]}"
            rel_artifact_dir = _commit_candidate_artifacts(
                staging_dir,
                sdir,
                build_id=build_id,
                code=target_code,
                preview_only=preview_only,
                cache_hit=run.cache_hit,
            )
            materialized_key = None if preview_only and not run.cache_hit else run.build_key
            latest.update(
                {
                    "code": target_code,
                    "draft_code": target_code,
                    "build_id": build_id,
                    "build_key": run.build_key,
                    "materialized_build_key": materialized_key,
                    "artifact_dir": rel_artifact_dir,
                    "preview_synced": not preview_only or run.cache_hit,
                    "params_schema": run.params_schema,
                    "resolved_params": run.resolved_params,
                    "metrics": run.metrics,
                    "dfm": dfm,
                    "visual_audit": _keep_matching_visual_audit(latest.get("visual_audit"), run.build_key),
                    "exports": exports_state,
                    "build_ms": round(run.elapsed_ms, 1),
                    "cache_hit": run.cache_hit,
                    "error": None,
                }
            )
            if code_changed:
                _record_version(latest, "手工编辑代码运行")
            _save_session(session_id, latest)
            _write_build_manifest(session_id, latest, build_key=run.build_key, cache_hit=run.cache_hit)
            session = latest

    record_audit_event("rebuild", session_id=session_id, ok=True, build_ms=run.elapsed_ms, dfm_score=dfm["score"])
    return _attach_mesh(session_id, session, mesh=run.mesh)


def revert_session_version(session_id: str, version: int) -> dict[str, Any]:
    """一键回退到指定历史版本并重新编译（Pillar 5）。"""
    session = _load_session(session_id)
    versions = list(session.get("versions") or [])
    target = next((v for v in versions if int(v.get("version", -1)) == int(version)), None)
    if target is None:
        raise FileNotFoundError(f"未找到版本 v{version}")

    target_code = str(target.get("code") or "")
    target_params = dict(target.get("resolved_params") or {})
    sdir = _session_dir(session_id)
    with tempfile.TemporaryDirectory(prefix="t2c_revert_stage_") as stage_tmp:
        staging_dir = Path(stage_tmp)
        run = execute_cad_script(
            target_code,
            output_dir=staging_dir,
            params=target_params,
            part_name=str(session.get("title") or f"cad_{session_id}"),
        )
        geo_err = _check_geometry_integrity(run, allow_multi_solid=True)
        if geo_err is not None:
            raise RuntimeError(f"回退版本 v{version} 编译失败：{geo_err}")

        dfm = evaluate_dfm(run.metrics, prompt=session.get("title"))
        build_id = f"b{int(version)}_{(run.build_key or session_id)[:8]}"
        with _get_session_lock(session_id):
            latest = _load_session(session_id)
            rel_artifact_dir = _commit_candidate_artifacts(
                staging_dir,
                sdir,
                build_id=build_id,
                code=target_code,
                preview_only=False,
                cache_hit=run.cache_hit,
            )
            latest.update(
                {
                    "code": target_code,
                    "draft_code": target_code,
                    "build_id": build_id,
                    "build_key": run.build_key,
                    "materialized_build_key": run.build_key,
                    "artifact_dir": rel_artifact_dir,
                    "preview_synced": True,
                    "params_schema": run.params_schema,
                    "resolved_params": run.resolved_params,
                    "metrics": run.metrics,
                    "dfm": dfm,
                    "visual_audit": _keep_matching_visual_audit(latest.get("visual_audit"), run.build_key),
                    "exports": run.exports,
                    "build_ms": round(run.elapsed_ms, 1),
                    "cache_hit": run.cache_hit,
                    "error": None,
                    "current_version": int(version),
                }
            )
            if "effective_prompt" in target:
                latest["effective_prompt"] = target.get("effective_prompt")
            if "extracted_dims" in target:
                latest["extracted_dims"] = target.get("extracted_dims")
            if "reference_images" in target:
                latest["reference_images"] = list(target.get("reference_images") or [])
            _save_session(session_id, latest)
            _write_build_manifest(session_id, latest, build_key=run.build_key, cache_hit=run.cache_hit)
            session = latest

    return _attach_mesh(session_id, session, mesh=run.mesh)


def _ensure_materialized_exports(session_id: str, session: dict[str, Any]) -> Path:
    """核对会话已通过验收且当前产物目录的 STEP/STL 归属当前成功 build_key；无成功版本时明确拒绝导出。"""
    code = str(session.get("code") or "")
    if not code.strip():
        raise FileNotFoundError(f"会话 {session_id} 尚未通过验收，无法导出或归档模型文件")

    adir = _artifact_dir(session_id, session)
    expected_key = session.get("build_key")
    materialized_key = session.get("materialized_build_key")
    files_exist = (adir / "model.step").is_file() and (adir / "model.stl").is_file()
    # 兼容历史有效旧会话（有成功 code 但缺少 build_key 字段时，若磁盘文件存在则放行）
    key_matches = bool(expected_key and materialized_key == expected_key) or (expected_key is None and files_exist)
    if files_exist and key_matches:
        return adir

    params = dict(session.get("resolved_params") or {})
    sdir = _session_dir(session_id)
    with tempfile.TemporaryDirectory(prefix="t2c_mat_stage_") as stage_tmp:
        staging_dir = Path(stage_tmp)
        run = execute_cad_script(
            code,
            output_dir=staging_dir,
            params=params,
            part_name=str(session.get("title") or f"cad_{session_id}"),
            preview_only=False,
        )
        geo_err = _check_geometry_integrity(run, allow_multi_solid=True)
        if geo_err is not None:
            raise RuntimeError(f"导出精确 STEP/STL 失败：{geo_err}")

        with _get_session_lock(session_id):
            latest = _load_session(session_id)
            if expected_key and latest.get("build_key") != expected_key:
                # 导出补算期间并发重建已切换到新模型，避免把旧构建写回 session
                return _artifact_dir(session_id, latest)
            build_id = str(latest.get("build_id") or f"b1_{(run.build_key or session_id)[:8]}")
            rel_artifact_dir = _commit_candidate_artifacts(
                staging_dir,
                sdir,
                build_id=build_id,
                code=code,
                preview_only=False,
                cache_hit=run.cache_hit,
            )
            latest["build_key"] = run.build_key
            latest["materialized_build_key"] = run.build_key
            latest["artifact_dir"] = rel_artifact_dir
            latest["preview_synced"] = True
            _save_session(session_id, latest)
            _write_build_manifest(session_id, latest, build_key=run.build_key, cache_hit=run.cache_hit)
            session.update(latest)
            return _artifact_dir(session_id, latest)


def get_export_file(session_id: str, fmt: str) -> tuple[Path, str, str]:
    """返回 (文件路径, 下载文件名, media_type)；STEP/STL/DXF/四视图 SVG 均支持按需补算。"""
    fmt_lower = fmt.lower().strip()
    mapping = {
        "step": ("model.step", f"cad_{session_id}.step", "application/step"),
        "stl": ("model.stl", f"cad_{session_id}.stl", "model/stl"),
        "dxf": ("model.dxf", f"cad_{session_id}.dxf", "application/dxf"),
        "svg": ("drawing.svg", f"drawing_{session_id}.svg", "image/svg+xml"),
        "py": ("model.py", f"cad_{session_id}.py", "text/x-python; charset=utf-8"),
    }
    if fmt_lower not in mapping:
        raise ValueError(f"不支持的导出格式：{fmt!r}（支持 step / stl / dxf / svg / py）")

    filename, download_name, media_type = mapping[fmt_lower]
    session = _load_session(session_id)
    adir = _artifact_dir(session_id, session)
    if fmt_lower in ("step", "stl"):
        adir = _ensure_materialized_exports(session_id, session)
        path = adir / filename
    elif fmt_lower in ("dxf", "svg"):
        path = adir / filename
        if not path.is_file():
            code = str(session.get("code") or "")
            if not code.strip():
                raise FileNotFoundError(f"会话 {session_id} 尚未生成可导出代码")
            params = dict(session.get("resolved_params") or {})
            if fmt_lower == "dxf":
                path = export_dxf_on_demand(code, output_dir=adir, params=params)
            else:
                path = export_drawing_svg_on_demand(
                    code,
                    output_dir=adir,
                    params=params,
                    title=str(session.get("title") or f"零件 {session_id}"),
                )
    else:
        path = adir / filename
        if not path.is_file():
            path = _session_dir(session_id) / filename
    if not path.is_file():
        raise FileNotFoundError(f"会话 {session_id} 尚未生成 {fmt_lower.upper()} 文件")
    return path, download_name, media_type


def archive_to_samples(session_id: str, part_name: str | None = None) -> dict[str, Any]:
    """一键归档当前生成的 STEP 与参数化源码到企业样本库独立子目录（Pillar 5）。"""
    session = _load_session(session_id)
    adir = _ensure_materialized_exports(session_id, session)
    sdir = _session_dir(session_id)
    step_src = adir / "model.step"
    if not step_src.is_file():
        raise FileNotFoundError("当前会话尚未生成 STEP 文件，无法归档")

    raw_name = (part_name or session.get("title") or f"part-{session_id}").strip()
    # 使用无下划线的唯一 ID 前缀（T2C-<sid>-<YYYYMMDDHHMMSS>），确保按首个 "_" 拆分 part_id 时全局唯一零冲突
    safe_label = _SAFE_PART_NAME_RE.sub("-", raw_name).strip("-")[:36] or "part"
    ts_compact = time.strftime("%Y%m%d%H%M%S")
    part_uid = f"T2C-{session_id[:8]}-{ts_compact}"
    stem = f"{part_uid}_{safe_label}"

    archive_dir = CAD_SAMPLES_DIR / "text_to_cad"
    archive_dir.mkdir(parents=True, exist_ok=True)
    step_dst = archive_dir / f"{stem}.step"
    py_dst = archive_dir / f"{stem}.py"

    shutil.copy2(step_src, step_dst)
    py_src = (adir / "model.py") if (adir / "model.py").is_file() else (sdir / "model.py")
    if py_src.is_file():
        shutil.copy2(py_src, py_dst)
    manifest_src = (adir / "build_manifest.json") if (adir / "build_manifest.json").is_file() else (sdir / "build_manifest.json")
    if manifest_src.is_file():
        shutil.copy2(manifest_src, archive_dir / f"{stem}_manifest.json")

    if session.get("build_id"):
        with _get_session_lock(session_id):
            latest = _load_session(session_id)
            if latest.get("build_id") == session.get("build_id"):
                latest["confirmed_build_id"] = session["build_id"]
                _save_session(session_id, latest)

    rel_step = str(step_dst.relative_to(PROJECT_ROOT)).replace("\\", "/")
    logger.info("Text-to-CAD 模型已归档到企业样本库", extra={"session_id": session_id, "part_id": part_uid, "path": rel_step})
    record_audit_event("archive", session_id=session_id, ok=True, extra={"part_id": part_uid, "path": rel_step})
    return {
        "archived": True,
        "part_id": part_uid,
        "part_name": stem,
        "build_id": session.get("build_id"),
        "step_path": rel_step,
        "size_bytes": step_dst.stat().st_size,
        "message": f"已归档至 {rel_step}（唯一零件编号 {part_uid}，可直接增量入库检索）",
    }


def get_storage_stats() -> dict[str, Any]:
    """统计 Text-to-CAD 运行目录（含精密 CAD 会话与概念 3D 任务）的会话数与磁盘占用（MB）。"""
    if not TEXT_TO_CAD_DIR.is_dir():
        return {"session_count": 0, "disk_usage_mb": 0.0}
    session_count = 0
    total_bytes = 0
    for child in TEXT_TO_CAD_DIR.iterdir():
        if child.is_dir() and ((child / "session.json").is_file() or (child / "concept_job.json").is_file()):
            session_count += 1
            for f in child.rglob("*"):
                if f.is_file():
                    try:
                        total_bytes += f.stat().st_size
                    except OSError:
                        pass
    return {"session_count": session_count, "disk_usage_mb": round(total_bytes / (1024 * 1024), 2)}


def cleanup_expired_sessions(max_age_days: int = 30, max_sessions: int = 200) -> dict[str, int]:
    """清理过期或超出上限的会话与概念 3D 目录，防止服务器磁盘无限增长（Enterprise TTL Governance）。"""
    if not TEXT_TO_CAD_DIR.is_dir():
        return {"removed": 0, "remaining": 0}
    cutoff = time.time() - max_age_days * 86400
    entries: list[tuple[float, Path]] = []
    for child in TEXT_TO_CAD_DIR.iterdir():
        if not child.is_dir():
            continue
        meta = child / "session.json"
        if not meta.is_file():
            meta = child / "concept_job.json"
        if meta.is_file():
            try:
                mtime = meta.stat().st_mtime
                entries.append((mtime, child))
            except OSError:
                continue

    entries.sort(key=lambda x: x[0], reverse=True)
    removed = 0
    for idx, (mtime, folder) in enumerate(entries):
        if mtime < cutoff or idx >= max_sessions:
            shutil.rmtree(folder, ignore_errors=True)
            removed += 1
    uploads_removed = cleanup_expired_uploads(max_age_hours=24)
    return {"removed": removed, "remaining": len(entries) - removed, "uploads_removed": uploads_removed}


def get_enterprise_metrics(window_days: int = 30) -> dict[str, Any]:
    """汇总建模成功率、自愈率、Token 消耗与磁盘占用指标。"""
    metrics = summarize_metrics(window_days=window_days)
    metrics["storage"] = get_storage_stats()
    return metrics


def build_delivery_zip(session_id: str) -> tuple[bytes, str]:
    """一键打包企业级工程交付包（STEP + STL + DXF + 四视图 SVG + .py + build_manifest.json + 工程规格与 DFM 报告）。"""
    session = _load_session(session_id)
    adir = _ensure_materialized_exports(session_id, session)
    sdir = _session_dir(session_id)
    if not (adir / "model.step").is_file():
        raise FileNotFoundError("当前会话尚未生成 STEP 文件，无法打包交付")

    code = str(session.get("code") or "")
    params = dict(session.get("resolved_params") or {})
    title = str(session.get("title") or f"cad_{session_id}")
    safe_stem = _SAFE_PART_NAME_RE.sub("_", title).strip("_")[:40] or f"cad_{session_id}"

    # 按需补齐 DXF 与四视图 SVG（容错：单个衍生格式失败不阻断整体打包）
    try:
        export_dxf_on_demand(code, output_dir=adir, params=params)
    except Exception:
        logger.warning("打包交付包时 DXF 生成失败，已跳过", exc_info=True)
    try:
        export_drawing_svg_on_demand(code, output_dir=adir, params=params, title=title)
    except Exception:
        logger.warning("打包交付包时四视图 SVG 生成失败，已跳过", exc_info=True)

    # 生成工程规格说明书 & DFM 体检报告
    metrics = session.get("metrics") or {}
    bbox = metrics.get("bbox_mm") or {}
    vol_cm3 = float(metrics.get("volume_mm3") or 0.0) / 1000.0
    area_cm2 = float(metrics.get("surface_area_mm2") or 0.0) / 100.0
    dfm = session.get("dfm") or evaluate_dfm(metrics, prompt=title)

    spec_lines = [
        f"工艺智核 Text-to-CAD 工程交付规格书",
        "=" * 48,
        f"零件名称：{title}",
        f"会话编号：{session_id}",
        f"生成模型：{session.get('model_id') or '内置参数化模板'}",
        f"导出时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        "【一、几何与质量估算】",
        f"- 外包尺寸 (X×Y×Z)：{bbox.get('x', '-')} × {bbox.get('y', '-')} × {bbox.get('z', '-')} mm",
        f"- 净体积：{vol_cm3:.2f} cm³",
        f"- 表面积：{area_cm2:.2f} cm²",
        f"- 拓扑统计：{metrics.get('solids', 0)} 实体 / {metrics.get('faces', 0)} 面 / {metrics.get('edges', 0)} 边",
        f"- 45号钢参考净重 (7.85 g/cm³)：{vol_cm3 * 7.85:.1f} g",
        f"- 6061铝合金参考净重 (2.70 g/cm³)：{vol_cm3 * 2.70:.1f} g",
        f"- 304不锈钢参考净重 (7.93 g/cm³)：{vol_cm3 * 7.93:.1f} g",
        "",
        "【二、当前参数清单】",
    ]
    for item in session.get("params_schema") or []:
        spec_lines.append(f"- {item.get('label')} ({item.get('name')}): {item.get('value')} {item.get('unit', '')}")
    if not (session.get("params_schema") or []):
        spec_lines.append("- （无声明式参数）")

    spec_lines.extend(
        [
            "",
            f"【三、DFM 可制造性预检报告（综合评分：{dfm.get('score', '-')} / 100）】",
        ]
    )
    for chk in dfm.get("checks") or []:
        spec_lines.append(f"- [{str(chk.get('level', '')).upper()}] {chk.get('title')}：{chk.get('detail')}")

    if not (adir / "build_manifest.json").is_file():
        _write_build_manifest(session_id, session)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for src_name, arc_name in (
            ("model.step", f"{safe_stem}.step"),
            ("model.stl", f"{safe_stem}.stl"),
            ("model.dxf", f"{safe_stem}.dxf"),
            ("drawing.svg", f"{safe_stem}_4view.svg"),
            ("model.py", f"{safe_stem}.py"),
            ("build_manifest.json", "build_manifest.json"),
        ):
            fp = (adir / src_name) if (adir / src_name).is_file() else (sdir / src_name)
            if fp.is_file():
                zf.write(fp, arcname=arc_name)
        zf.writestr(f"{safe_stem}_工程规格与DFM报告.txt", "\n".join(spec_lines).encode("utf-8"))

    return buf.getvalue(), f"{safe_stem}_delivery_pack.zip"


def get_inspection_png_path(session_id: str) -> Path:
    """获取或按需渲染四视图视觉审图 PNG（核对所属 build_key，防止缓存切换或调参后误用旧图）。"""
    session = _load_session(session_id)
    adir = _artifact_dir(session_id, session)
    png_path = adir / "inspection_4view.png"
    expected_key = session.get("build_key")
    recorded_key = _read_inspection_png_key(adir)
    if png_path.is_file() and (expected_key is None or recorded_key == expected_key):
        return png_path

    # 过期或缺失时强制清除旧图并按当前成功构建重新渲染
    png_path.unlink(missing_ok=True)
    code = str(session.get("code") or "")
    if not code.strip():
        raise FileNotFoundError(f"会话 {session_id} 尚未生成可渲染代码")
    png_path = render_inspection_png_on_demand(
        code,
        output_dir=adir,
        params=dict(session.get("resolved_params") or {}),
        part_name=str(session.get("title") or f"cad_{session_id}"),
    )
    _tag_inspection_png(adir, expected_key)
    return png_path


def run_visual_audit_for_session(session_id: str, prompt_override: str | None = None) -> dict[str, Any]:
    """对当前会话模型执行一次实时四视图无头渲染 + VLM 视觉审图验收，并并发安全地持久化结果。"""
    session = _load_session(session_id)
    expected_build_key = session.get("build_key")
    expected_build_id = session.get("build_id")
    expected_context_digest = _compute_visual_context_digest(session)
    audit_request_id = uuid.uuid4().hex[:12]
    snapshot_metrics = dict(session.get("metrics") or {})
    png_path = get_inspection_png_path(session_id)
    history = list(session.get("history") or [])
    last_user_prompt = next(
        (str(h.get("content") or "") for h in reversed(history) if h.get("role") == "user"),
        "",
    )
    target_prompt = (
        prompt_override
        or str(session.get("effective_prompt") or "")
        or last_user_prompt
        or str(session.get("title") or "机械零件")
    ).strip()
    ref_paths = _resolve_session_reference_paths(session_id, session.get("reference_images"))
    session_dims = session.get("extracted_dims") if isinstance(session.get("extracted_dims"), dict) else None
    # 锁外执行耗时的 VLM 网络请求，不阻塞并发滑块调参
    visual_audit = critique_four_view_png(
        png_path,
        target_prompt,
        snapshot_metrics,
        reference_image_paths=ref_paths or None,
        extracted_dims=session_dims,
    )

    # 写回前在会话锁内重读最新状态：核对 build_key、build_id 与完整上下文摘要（含参考图与有效规格），
    # 即使新旧版本几何 build_key 相同但更换了参考图或规格，也绝不把旧审图结果写入新版本
    with _get_session_lock(session_id):
        latest = _load_session(session_id)
        latest_digest = _compute_visual_context_digest(latest)
        if (
            (expected_build_key and latest.get("build_key") != expected_build_key)
            or (expected_build_id and latest.get("build_id") != expected_build_id)
            or (latest_digest != expected_context_digest)
        ):
            logger.info(
                "忽略过期视觉审图结果（期间模型、参考图或规格已更新）",
                extra={
                    "session_id": session_id,
                    "audit_request_id": audit_request_id,
                    "audit_build_id": expected_build_id,
                    "current_build_id": latest.get("build_id"),
                    "audit_context_digest": expected_context_digest,
                    "current_context_digest": latest_digest,
                },
            )
            return _attach_mesh(session_id, latest)
        latest["visual_audit"] = _bind_visual_audit_key(
            visual_audit,
            latest.get("build_key"),
            build_id=latest.get("build_id"),
            context_digest=latest_digest,
            request_id=audit_request_id,
        )
        _save_session(session_id, latest)
        return _attach_mesh(session_id, latest)


def search_similar_in_catalog(session_id: str, top_k: int = 8) -> dict[str, Any]:
    """用当前会话生成的 STEP 模型直接调用现有 search_by_step，去企业零件库查重/找相似件。"""
    session = _load_session(session_id)
    adir = _ensure_materialized_exports(session_id, session)
    step_path = adir / "model.step"
    if not step_path.is_file():
        raise FileNotFoundError("当前会话尚未生成 STEP 文件，请先生成或编译模型")

    result = search_by_step(step_path, top_k=top_k)
    hits: list[dict[str, Any]] = []
    # search_by_step 会把 L0+L1 完全一致件放入 result.identical 并从 result.geometry 排除；
    # 查重展示时必须优先合并 identical（标记完全一致），避免已有同款标准件被静默丢弃。
    combined = list(getattr(result, "identical", None) or []) + list(getattr(result, "geometry", None) or [])
    for idx, hit in enumerate(combined[:top_k], start=1):
        hits.append(
            {
                "rank": idx,
                "part_id": str(getattr(hit, "part_id", "")),
                "source_file": str(getattr(hit, "source_file", "")),
                "file_name": str(getattr(hit, "file_name", "")),
                "score": float(getattr(hit, "score", 0.0) or 0.0),
                "reasons": list(getattr(hit, "reasons", None) or []),
                "part_family": str(
                    getattr(hit, "part_family", "")
                    or getattr(hit, "model_group_type", "")
                    or "机械零件"
                ),
                "bounding_box": dict(getattr(hit, "bounding_box", None) or {}),
                "volume_mm3": getattr(hit, "volume_mm3", None),
                "design_metadata": dict(getattr(hit, "design_metadata", None) or {}),
                "summary": str(getattr(hit, "summary", "") or getattr(hit, "file_name", "")),
            }
        )
    return {
        "session_id": session_id,
        "query_summary": str(getattr(result, "query_summary", "") or f"共检索到 {len(hits)} 个几何相似零件"),
        "geometry": hits,
    }
