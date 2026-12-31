"""Text-to-CAD FastAPI 路由（独立挂载于 /api/text-to-cad）。"""

from __future__ import annotations

import asyncio
import json
import logging
import queue
import threading
from typing import Any, Iterator
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from machining_unified.text_to_cad import concept_3d
from machining_unified.text_to_cad import service as t2c_service
from machining_unified.text_to_cad.drawing_vision import (
    MAX_UPLOAD_FILE_BYTES,
    extract_spec_from_drawings,
    load_uploaded_drawings,
    normalize_uploaded_drawings_with_report,
)
from machining_unified.text_to_cad.sandbox import SandboxBusyError
from machining_unified.text_to_cad.telemetry import GENERATE_RATE_LIMITER
from machining_unified.text_to_cad.templates import list_templates

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/text-to-cad", tags=["text-to-cad"])


class GenerateRequest(BaseModel):
    prompt: str = Field(default="", max_length=12000, description="零件的自然语言描述或修改指令（附图时可留空）")
    session_id: str | None = Field(default=None, description="已有会话 ID；留空则新建会话")
    model_id: str | None = Field(
        default=None,
        description="可选模型 ID（如 deepseek-chat / deepseek-flash / deepseek-v4-pro / gemini-4-hydrogen）",
    )
    reference_image_ids: list[str] | None = Field(
        default=None,
        max_length=4,
        description="可选：已通过 /upload-drawings 上传的参考工程图 ID 列表（最多 4 张）",
    )
    extracted_dims: dict[str, Any] | None = Field(
        default=None,
        description="可选：已由 /extract-drawing-spec 提取并经用户确认的结构化几何规格（传入可跳过重复识图）",
    )


class ExtractDrawingSpecRequest(BaseModel):
    image_ids: list[str] = Field(..., min_length=1, max_length=4, description="已上传的参考工程图 ID 列表")
    user_text: str = Field(default="", max_length=4000, description="可选：用户补充或覆盖图纸尺寸的文字说明")
    session_id: str | None = Field(default=None, description="可选：当前会话 ID")


class RebuildRequest(BaseModel):
    params: dict[str, Any] | None = Field(default=None, description="更新后的参数值字典")
    code: str | None = Field(default=None, description="手工修改后的完整 Python 建模脚本")
    preview_only: bool = Field(default=False, description="为 True 时仅算 3D 预览网格，跳过 STEP/STL 落盘以加速滑块调参")


class ArchiveRequest(BaseModel):
    part_name: str | None = Field(default=None, max_length=80, description="归档零件名称/图号")


class ConceptGenerateRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=2000, description="外观/自由曲面 3D 概念描述")
    provider: str | None = Field(default=None, description="概念 3D 引擎 ID（tripo3d / meshy / hunyuan3d）")
    style: str = Field(default="", max_length=100, description="材质/风格提示词")


@router.get("/status")
def get_status() -> dict[str, Any]:
    return t2c_service.get_engine_status()


@router.get("/templates")
def get_templates() -> dict[str, Any]:
    return {"templates": list_templates()}


@router.post("/templates/{template_id}")
def load_template(template_id: str) -> dict[str, Any]:
    try:
        return t2c_service.create_from_template(template_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - API 请求边界
        logger.exception("加载 Text-to-CAD 模板失败", extra={"template_id": template_id})
        raise HTTPException(status_code=500, detail=f"模板编译失败：{exc}") from exc


@router.get("/metrics")
def get_metrics(window_days: int = Query(default=30, ge=1, le=365)) -> dict[str, Any]:
    """企业级建模成功率、自愈率、Token 消耗与磁盘占用指标。"""
    return t2c_service.get_enterprise_metrics(window_days=window_days)


@router.post("/maintenance/cleanup")
def run_cleanup(
    max_age_days: int = Query(default=30, ge=1, le=365),
    max_sessions: int = Query(default=200, ge=10, le=5000),
) -> dict[str, int]:
    """清理过期或超出配额的建模会话目录，保障磁盘健康。"""
    return t2c_service.cleanup_expired_sessions(max_age_days=max_age_days, max_sessions=max_sessions)


@router.post("/refine-prompt")
def refine_prompt_endpoint(req: GenerateRequest) -> dict[str, Any]:
    """将用户口语化描述一键润色为结构化 5 段式工业级 CAD 提示词（自动补全基准、正反面与国标参数）。"""
    from machining_unified.text_to_cad.generator import refine_cad_prompt

    has_existing = False
    current_title: str | None = None
    if req.session_id:
        try:
            sess = t2c_service.get_session(req.session_id)
            has_existing = bool(str(sess.get("code") or "").strip())
            current_title = str(sess.get("title") or "") or None
        except Exception:
            has_existing = False
    try:
        refined, used_model, kb_tags = refine_cad_prompt(
            req.prompt,
            model_id=req.model_id,
            has_existing_model=has_existing,
            current_title=current_title,
        )
        return {
            "refined_prompt": refined,
            "model_id": used_model,
            "kb_tags": kb_tags,
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("Text-to-CAD 提示词润色失败")
        raise HTTPException(status_code=500, detail=f"提示词润色失败：{exc}") from exc


_MAX_UPLOAD_TOTAL_BYTES = 32 * 1024 * 1024  # 单次请求累计最多 32 MB
_UPLOAD_CHUNK_BYTES = 256 * 1024
_UPLOAD_RENDER_SEMAPHORE = threading.Semaphore(4)


def _normalize_drawings_bounded(
    payloads: list[tuple[str, bytes]],
    existing_count: int,
) -> dict[str, Any]:
    with _UPLOAD_RENDER_SEMAPHORE:
        return normalize_uploaded_drawings_with_report(payloads, existing_count=existing_count)


@router.post("/upload-drawings")
async def upload_drawings_endpoint(
    files: list[UploadFile] = File(...),
    existing_count: int = Form(default=0),
) -> dict[str, Any]:
    """上传 2D 工程图 / 三视图 / 剖视图（分块限流读取，支持 PNG/JPG/WebP/PDF，合计最多 4 张）。"""
    payloads: list[tuple[str, bytes]] = []
    total_read = 0
    for f in files:
        fname = f.filename or "drawing.png"
        chunks: list[bytes] = []
        file_read = 0
        try:
            while True:
                chunk = await f.read(_UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                file_read += len(chunk)
                total_read += len(chunk)
                if file_read > MAX_UPLOAD_FILE_BYTES:
                    raise HTTPException(
                        status_code=400,
                        detail=f"文件「{fname}」超过 15 MB 上限，请压缩或裁剪后重试",
                    )
                if total_read > _MAX_UPLOAD_TOTAL_BYTES:
                    raise HTTPException(
                        status_code=400,
                        detail="单次上传文件总大小超过 32 MB 上限，请分批上传或压缩后重试",
                    )
                chunks.append(chunk)
        finally:
            await f.close()
        payloads.append((fname, b"".join(chunks)))
    try:
        return await asyncio.to_thread(_normalize_drawings_bounded, payloads, existing_count)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("上传工程图失败")
        raise HTTPException(status_code=500, detail=f"工程图上传处理失败：{exc}") from exc


@router.post("/extract-drawing-spec")
def extract_drawing_spec_endpoint(req: ExtractDrawingSpecRequest) -> dict[str, Any]:
    """调用多模态视觉模型精读已上传工程图并与文字融合，返回可编辑 5 段式提示词 + 结构化几何规格。"""
    has_existing = False
    current_title: str | None = None
    if req.session_id:
        try:
            sess = t2c_service.get_session(req.session_id)
            has_existing = bool(str(sess.get("code") or "").strip())
            current_title = str(sess.get("title") or "") or None
        except Exception:
            has_existing = False
    try:
        records = load_uploaded_drawings(req.image_ids)
        return extract_spec_from_drawings(
            records,
            user_text=req.user_text,
            has_existing_model=has_existing,
            current_title=current_title,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("工程图识图融合失败")
        raise HTTPException(status_code=500, detail=f"工程图识图融合失败：{exc}") from exc


@router.post("/generate")
def generate_model(req: GenerateRequest, request: Request) -> dict[str, Any]:
    client_ip = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or (
        request.client.host if request.client else "unknown"
    )
    allowed, retry_after = GENERATE_RATE_LIMITER.allow(client_ip)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"请求过于频繁，请在 {retry_after} 秒后再试",
            headers={"Retry-After": str(int(retry_after))},
        )
    try:
        return t2c_service.generate_or_refine(
            prompt=req.prompt,
            session_id=req.session_id,
            model_id=req.model_id,
            reference_image_ids=req.reference_image_ids,
            extracted_dims=req.extracted_dims,
        )
    except SandboxBusyError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - API 请求边界
        logger.exception("Text-to-CAD 生成失败")
        raise HTTPException(status_code=500, detail=f"模型生成失败：{exc}") from exc


@router.post("/generate-stream")
def generate_model_stream(req: GenerateRequest, request: Request) -> StreamingResponse:
    """SSE 实时流式推送建模进度（工程图识图 -> 国标检索 -> LLM 流式生成字数 -> 热核编译 -> 自动纠错 -> 完成）。"""
    client_ip = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or (
        request.client.host if request.client else "unknown"
    )
    allowed, retry_after = GENERATE_RATE_LIMITER.allow(client_ip)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"请求过于频繁，请在 {retry_after} 秒后再试",
            headers={"Retry-After": str(int(retry_after))},
        )

    event_q: queue.Queue[dict[str, Any] | None] = queue.Queue()

    def _run_bg() -> None:
        try:
            result = t2c_service.generate_or_refine(
                prompt=req.prompt,
                session_id=req.session_id,
                model_id=req.model_id,
                emit=lambda ev: event_q.put(ev),
                reference_image_ids=req.reference_image_ids,
                extracted_dims=req.extracted_dims,
            )
            event_q.put({"stage": "done", "session": result})
        except Exception as exc:  # noqa: BLE001
            logger.exception("Text-to-CAD 流式生成失败")
            event_q.put({"stage": "error", "error": str(exc)})
        finally:
            event_q.put(None)

    threading.Thread(target=_run_bg, name="t2c-sse-gen", daemon=True).start()

    def _iter_sse() -> Iterator[str]:
        while True:
            item = event_q.get()
            if item is None:
                break
            yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        _iter_sse(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/sessions")
def list_sessions(limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
    return {"sessions": t2c_service.list_sessions(limit=limit)}


@router.get("/sessions/{session_id}")
def get_session(session_id: str) -> dict[str, Any]:
    try:
        return t2c_service.get_session(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/sessions/{session_id}")
def delete_session(session_id: str) -> dict[str, Any]:
    try:
        t2c_service.delete_session(session_id)
        return {"deleted": True, "session_id": session_id}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/sessions/{session_id}/rebuild")
def rebuild_model(session_id: str, req: RebuildRequest) -> dict[str, Any]:
    try:
        return t2c_service.rebuild_session(
            session_id=session_id,
            params=req.params,
            code=req.code,
            preview_only=req.preview_only,
        )
    except SandboxBusyError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - API 请求边界
        logger.exception("Text-to-CAD 重算失败", extra={"session_id": session_id})
        raise HTTPException(status_code=500, detail=f"重算失败：{exc}") from exc


@router.get("/sessions/{session_id}/download-package")
def download_delivery_package(session_id: str) -> Response:
    """一键下载企业级工程交付 ZIP 包（STEP + STL + DXF + 四视图 SVG + .py + 工程规格书）。"""
    try:
        zip_bytes, filename = t2c_service.build_delivery_zip(session_id)
    except SandboxBusyError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("打包工程交付包失败", extra={"session_id": session_id})
        raise HTTPException(status_code=500, detail=f"打包交付包失败：{exc}") from exc
    encoded = quote(filename)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename=\"cad_{session_id}.zip\"; filename*=UTF-8''{encoded}"},
    )


@router.post("/sessions/{session_id}/revert/{version}")
def revert_version(session_id: str, version: int) -> dict[str, Any]:
    try:
        return t2c_service.revert_session_version(session_id=session_id, version=version)
    except SandboxBusyError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/sessions/{session_id}/drawing.svg")
def preview_drawing_svg(session_id: str) -> Response:
    """内联返回四视图工程图 SVG，供页面弹窗预览。"""
    try:
        path, _, media_type = t2c_service.get_export_file(session_id, "svg")
    except SandboxBusyError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("生成四视图工程图失败", extra={"session_id": session_id})
        raise HTTPException(status_code=500, detail=f"四视图生成失败：{exc}") from exc
    return Response(content=path.read_bytes(), media_type=media_type)


@router.get("/sessions/{session_id}/inspection.png")
def preview_inspection_png(session_id: str) -> Response:
    """返回供 VLM 视觉审图使用的无头四视图 PNG（正/左/俯/等轴测 + 外包尺寸）。"""
    try:
        path = t2c_service.get_inspection_png_path(session_id)
    except SandboxBusyError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("渲染四视图审图 PNG 失败", extra={"session_id": session_id})
        raise HTTPException(status_code=500, detail=f"四视图审图渲染失败：{exc}") from exc
    return Response(content=path.read_bytes(), media_type="image/png")


@router.post("/sessions/{session_id}/visual-audit")
def trigger_visual_audit(session_id: str) -> dict[str, Any]:
    """手动触发当前会话的四视图无头渲染 + VLM 多模态视觉审图验收。"""
    try:
        return t2c_service.run_visual_audit_for_session(session_id)
    except SandboxBusyError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("触发四视图视觉审图失败", extra={"session_id": session_id})
        raise HTTPException(status_code=500, detail=f"视觉审图失败：{exc}") from exc


@router.get("/sessions/{session_id}/download/{fmt}")
def download_artifact(session_id: str, fmt: str) -> FileResponse:
    try:
        path, download_name, media_type = t2c_service.get_export_file(session_id, fmt)
    except SandboxBusyError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("导出文件失败", extra={"session_id": session_id, "fmt": fmt})
        raise HTTPException(status_code=500, detail=f"导出失败：{exc}") from exc
    return FileResponse(path=path, filename=download_name, media_type=media_type)


@router.post("/sessions/{session_id}/archive")
def archive_session(session_id: str, req: ArchiveRequest | None = None) -> dict[str, Any]:
    try:
        return t2c_service.archive_to_samples(session_id=session_id, part_name=req.part_name if req else None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("归档模型失败", extra={"session_id": session_id})
        raise HTTPException(status_code=500, detail=f"归档失败：{exc}") from exc


@router.post("/sessions/{session_id}/search-similar")
def search_similar(session_id: str, top_k: int = Query(default=8, ge=1, le=30)) -> dict[str, Any]:
    try:
        return t2c_service.search_similar_in_catalog(session_id=session_id, top_k=top_k)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - API 请求边界
        logger.exception("Text-to-CAD 零件库相似检索失败", extra={"session_id": session_id})
        raise HTTPException(status_code=500, detail=f"零件库相似检索失败：{exc}") from exc


# ---- 外观概念 3D（自由曲面 / PBR GLB）双引擎接口 ----


@router.get("/concept/providers")
def get_concept_providers() -> dict[str, Any]:
    return {"providers": concept_3d.list_concept_providers()}


@router.post("/concept/generate")
def generate_concept_3d(req: ConceptGenerateRequest, request: Request) -> dict[str, Any]:
    client_ip = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or (
        request.client.host if request.client else "unknown"
    )
    allowed, retry_after = GENERATE_RATE_LIMITER.allow(client_ip)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"请求过于频繁，请在 {retry_after} 秒后再试",
            headers={"Retry-After": str(int(retry_after))},
        )
    try:
        return concept_3d.submit_concept_job(prompt=req.prompt, provider_id=req.provider, style=req.style)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("提交外观概念 3D 任务失败")
        raise HTTPException(status_code=500, detail=f"提交任务失败：{exc}") from exc


@router.get("/concept/jobs")
def list_concept_jobs(limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
    return {"jobs": concept_3d.list_concept_jobs(limit=limit)}


@router.get("/concept/jobs/{job_id}")
def get_concept_job(job_id: str) -> dict[str, Any]:
    try:
        return concept_3d.get_concept_job(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/concept/jobs/{job_id}")
def delete_concept_job(job_id: str) -> dict[str, Any]:
    try:
        concept_3d.delete_concept_job(job_id)
        return {"deleted": True, "job_id": job_id}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/concept/jobs/{job_id}/model.glb")
def download_concept_glb(job_id: str) -> FileResponse:
    try:
        path = concept_3d.get_concept_glb_path(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(path=path, filename=f"concept_{job_id}.glb", media_type="model/gltf-binary")
