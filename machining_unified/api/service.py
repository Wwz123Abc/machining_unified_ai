"""FastAPI 服务壳（工业化计划 O5）。

包装 ``services/model_search.py`` 的三个检索用例为 HTTP 接口，复用同一套
底层实现——不是重新写一遍检索逻辑，是加一层薄的协议转换。与 ``app.py``
（Streamlit UI）是两个独立入口，可以同时跑在不同端口，共用同一份只读数据。

图片检索单次 14~34 秒，直接同步返回会让调用方长时间挂在一个 HTTP 请求上、
也容易撞反向代理的默认超时；因此走"提交任务 -> 轮询结果"的异步模式：
``POST /search/image`` 立即返回 ``job_id``，``GET /jobs/{job_id}`` 轮询状态。
STEP 与文字检索延迟本身在秒级，维持同步语义更简单，不引入不必要的复杂度。

**任务状态必须落盘，不能只存进程内存**：生产部署是多 worker（见
``scripts/run_api.py`` 的说明），uvicorn 的负载均衡不保证同一个 job_id 的
提交请求和后续轮询请求落在同一个 worker 进程；用进程内 dict 存任务状态时，
轮询如果被分到"没见过这个 job_id"的 worker，会把"正在处理"误判成
"job_id 不存在"（这是实测复现过的真实 bug，不是理论风险）。所以每个任务
写一个文件（``API_JOB_STORE_DIR``），任意 worker 的 GET 都读同一份磁盘状态。
当前没有任务文件的清理机制——长期运行会积累文件，等有真实运维需求时再加
TTL 清理，不在这次范围内提前做。

启动::

    .\\.venv\\Scripts\\python.exe -m uvicorn machining_unified.api.service:app --port 8010

或用 ``scripts/run_api.py``（同样的启动方式，多一层可执行入口）。
"""

from __future__ import annotations

import io
import json
import os
import re
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

import numpy as np
from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field

from machining_unified.cad.retrieval import load_cad_catalog
from machining_unified.cad.visual import _mesh_triangles, cached_thumbnail
from machining_unified.config.logging_setup import configure_logging
from machining_unified.config.paths import API_JOB_STORE_DIR, PROJECT_ROOT, WEB_DIST_DIR
from machining_unified.dto import GeometryHit, HybridHit, SemanticHit, VisualHit
from machining_unified.knowledge.engineering import FAMILY_LABELS as ENGINEERING_FAMILY_LABELS
from machining_unified.knowledge.engineering import ensure_knowledge_graph_ready, expand_part_relations
from machining_unified.knowledge.manifests import KNOWN_PART_FAMILIES, set_part_family_override
from machining_unified.knowledge.part_classification import display_category_options
from machining_unified.knowledge.vendor_classification import vendor_category_options
from machining_unified.observability import health
from machining_unified.observability.feedback import record_feedback
from machining_unified.observability.metrics import evaluate_alerts, record_query, snapshot
from machining_unified.services.model_search import save_step_upload, search_by_image, search_by_step, search_by_text
from machining_unified.services.plm_connector import find_part_by_id, validate_bom
from machining_unified.storage.data_status import FAMILY_LABELS, catalog_rows, collect_data_status
from machining_unified.text_to_cad.router import router as text_to_cad_router

logger = configure_logging()

# 图片检索任务是唯一走异步的分支，用一个有限线程池承接，避免无限制并发
# 拖垮内存/显存；STEP 与文字检索走同步请求，天然受 uvicorn/Starlette 自身
# 的并发模型约束，不需要额外的池。
_IMAGE_JOB_WORKERS = 4
_image_executor = ThreadPoolExecutor(max_workers=_IMAGE_JOB_WORKERS, thread_name_prefix="image-search-job")


_JOB_TTL_SECONDS = 24 * 3600


def _cleanup_expired_jobs(max_age_seconds: int = _JOB_TTL_SECONDS) -> int:
    """清理过期的异步图片检索任务状态文件，避免长期运行磁盘无限增长。"""
    if not API_JOB_STORE_DIR.is_dir():
        return 0
    cutoff = time.time() - max_age_seconds
    removed = 0
    for path in API_JOB_STORE_DIR.glob("*.json"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
                removed += 1
        except OSError:
            logger.warning("清理过期任务文件失败", extra={"path": str(path)}, exc_info=True)
    return removed


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """应用生命周期管理（替代已弃用的 @app.on_event）。"""
    removed_jobs = _cleanup_expired_jobs()
    if removed_jobs:
        logger.info("启动时已清理过期异步任务文件", extra={"removed": removed_jobs})
    try:
        from machining_unified.text_to_cad.service import cleanup_expired_sessions

        t2c_cleanup = cleanup_expired_sessions()
        if t2c_cleanup.get("removed"):
            logger.info("启动时已清理过期 Text-to-CAD 会话", extra=t2c_cleanup)
    except Exception:  # noqa: BLE001
        logger.warning("Text-to-CAD 启动清理跳过", exc_info=True)

    _catalog()
    # 尽早触发知识图谱磁盘缓存预热，理由与 app.py 相同：给它比第一次真实
    # 请求更长的准备时间（见 O6）。
    ensure_knowledge_graph_ready()

    # 后台线程异步预热 BGE 向量模型与 Chroma 连接：
    # 之前同步阻塞在 lifespan 里，会与知识图谱后台构图线程争抢 GIL / 导入锁，
    # 导致 uvicorn 长时间停在 "Waiting for application startup"、无法响应 /healthz。
    # 改为 daemon 线程预热后，服务 1~2 秒内即可就绪并响应请求。
    def _warmup_search() -> None:
        try:
            search_by_text("预热查询", top_k=1)
            logger.info("BGE 向量模型与文字检索后台预热完成")
        except Exception:  # noqa: BLE001 - 预热失败不该阻止服务启动，只留痕
            logger.exception("后台预热失败，服务仍可用，但首个文字请求可能变慢")

    threading.Thread(target=_warmup_search, name="search-warmup", daemon=True).start()

    try:
        yield
    finally:
        _image_executor.shutdown(wait=False)
        _thumbnail_executor.shutdown(wait=False)


app = FastAPI(title="工艺智核检索服务", version="1.0.0", lifespan=_lifespan)
app.include_router(text_to_cad_router)


@app.middleware("http")
async def _enterprise_headers_middleware(request: Request, call_next: Any) -> Response:
    """企业级请求追踪与基础安全响应头。"""
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    started = time.perf_counter()
    response: Response = await call_next(request)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    response.headers.setdefault("X-Request-ID", request_id)
    response.headers.setdefault("X-Process-Time-Ms", f"{elapsed_ms:.1f}")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_MAX_STEP_UPLOAD_BYTES = 50 * 1024 * 1024


def _job_path(job_id: str) -> Path:
    if not _JOB_ID_RE.fullmatch(job_id or ""):
        raise ValueError("非法的 job_id 格式")
    base = API_JOB_STORE_DIR.resolve()
    target = (base / f"{job_id}.json").resolve()
    if target.parent != base:
        raise ValueError("非法的 job_id 路径")
    return target


def _write_job(job_id: str, payload: dict[str, Any]) -> None:
    """原子写任务状态文件；任意 worker 进程都能看到（见模块顶部说明）。"""

    API_JOB_STORE_DIR.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(suffix=".json", dir=API_JOB_STORE_DIR)
    os.close(descriptor)
    temporary_path = Path(temporary)
    try:
        temporary_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temporary_path.replace(_job_path(job_id))
    except OSError:
        temporary_path.unlink(missing_ok=True)
        raise


def _read_job(job_id: str) -> dict[str, Any] | None:
    path = _job_path(job_id)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("任务状态文件不可读", extra={"job_id": job_id}, exc_info=True)
        return None


def _catalog() -> list[dict[str, Any]]:
    # 与 app.py 的 load_cad_catalog() 走同一个带 mtime 失效的进程内缓存，
    # 目录更新后两个入口会同时看到新数据，不需要重启服务同步。
    return load_cad_catalog()


class TextSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=3, ge=1, le=50)
    # N1-N4（自然语言理解、LLM 重排）默认关闭，行为与旧版一致；
    # 显式开启时才会走翻译层/重排层，两者独立可选，对齐 Streamlit 版
    # 两个复选框（app_pages/model_search.py 的 nl_enabled/rerank_enabled）。
    nl_enabled: bool = False
    rerank_enabled: bool = False
    # 用户手动选定的零件族代码（shaft/sleeve/plate/housing/complex/general
    # 之一），可选。这是"半个固定模板"：类别由 LLM 猜测会有真实误判风险
    # （N6 曾修过的 bug：LLM 把"45钢的轴类零件"猜成 shaft，真实几何族却是
    # housing），用户直接选定即可整类消除这个失败模式，且不依赖 DeepSeek
    # 是否配置。材料/表面处理/关键词这类开放词表不适合做成固定选项，
    # 仍交给 NL 翻译层或纯文字检索处理，不在这个字段的范围内。
    category: str | None = Field(default=None, max_length=64)


def _geometry_hit_to_dict(hit: GeometryHit) -> dict[str, Any]:
    return {
        "part_id": hit.part_id,
        "score": hit.score,
        "reasons": list(hit.reasons),
        "file_name": hit.file_name,
        "source_file": hit.source_file,
        "model_group_id": hit.model_group_id,
        "model_group_type": hit.model_group_type,
        "component_count": hit.component_count,
        "volume_mm3": hit.volume_mm3,
        "updated_at": hit.updated_at,
    }


def _semantic_hit_to_dict(hit: SemanticHit) -> dict[str, Any]:
    return {
        "part_id": hit.part_id,
        "score": hit.score,
        "source_file": hit.source_file,
        # 只回摘录，不回整份 Document——原文本已经在目录/来源文件里，
        # HTTP 响应不需要重复携带完整证据文本。
        "document_excerpt": hit.document.page_content[:200],
        "rerank_score": hit.rerank_score,
        "rerank_reasons": list(hit.rerank_reasons),
    }


def _hybrid_hit_to_dict(hit: HybridHit) -> dict[str, Any]:
    return {
        "part_id": hit.part_id,
        "family_label": hit.family_label,
        "score": hit.score,
        "vector_score": hit.vector_score,
        "lexical_score": hit.lexical_score,
        "ensemble_score": hit.ensemble_score,
        "family_prior": hit.family_prior,
        "evidence": list(hit.evidence),
        "functions": list(hit.functions),
        "source_file": hit.source_file,
        "retrieval_warning": hit.retrieval_warning,
    }


def _visual_hit_to_dict(hit: VisualHit) -> dict[str, Any]:
    return {
        "part_id": hit.part_id,
        "score": hit.score,
        "source_file": hit.source_file,
        "method": hit.method,
        # preview 是渲染图（PIL Image），JSON 接口不回原始像素；
        # 需要图像时按 source_file 去 STEP 源文件重新渲染或走 UI。
    }


class _UploadedFileAdapter:
    """让 FastAPI 的 UploadFile 满足 save_step_upload() 期望的接口
    （``.name`` / ``.getvalue()``，源自 Streamlit 的 UploadedFile）。
    两个入口共用同一个保存函数，不重复实现校验逻辑。"""

    def __init__(self, filename: str, content: bytes) -> None:
        self.name = filename
        self._content = content

    def getvalue(self) -> bytes:
        return self._content


@app.get("/healthz")
def healthz() -> JSONResponse:
    result = health.check()
    return JSONResponse(content=result, status_code=200 if result["healthy"] else 503)


@app.get("/metrics")
def metrics_endpoint() -> dict[str, Any]:
    current = snapshot()
    return {**current, "alerts": evaluate_alerts(current)}


def _structured_query_to_dict(structured: Any) -> dict[str, Any]:
    return {
        "part_id": structured.part_id,
        "category": structured.category,
        "attributes": dict(structured.attributes),
        "keywords": structured.keywords,
        "raw_category_label": structured.raw_category_label,
    }


def _reranked_hit_to_dict(item: Any) -> dict[str, Any]:
    hit = _hybrid_hit_to_dict(item.hit)
    hit["reason"] = item.reason
    return hit


def _run_text_search(
    query_text: str, nl_enabled: bool, rerank_enabled: bool, top_k: int, category: str | None = None
) -> dict[str, Any]:
    """文字检索用例编排：可选自然语言翻译（N1/N3）+ 可选 LLM 重排（N4）。

    与 app_pages/model_search.py 的同名函数是同一段编排逻辑的两份独立实现
    （Streamlit 页面文件属于 UI 层，不适合被 API 服务反向 import），行为
    必须保持一致——任何一处改动都要同步到另一处，靠这段注释而不是共享
    函数体来提醒，因为两个入口的调用约定（st.session_state vs HTTP 请求/
    响应）本身就不同，硬拆共享函数收益有限，反而增加间接层。

    ``category`` 非空时，用户手动选定的类别**无条件覆盖** LLM 可能猜出的
    类别，且完全跳过翻译层（不受 ``nl_enabled`` 影响）——这是确定性信号，
    没有理由再经过一次可能出错、可能超时的 LLM 调用。
    """

    from machining_unified.services.nl_search import StructuredQuery, search_by_natural_language, search_by_structured_query
    from machining_unified.services.rerank import rerank_with_llm

    nl_structured = None
    nl_note = None
    reranked = None
    rerank_degraded_reason = None

    def _search(wide_top_k: int) -> tuple[Any, Any, str | None]:
        if category:
            structured = StructuredQuery(
                category=category,
                keywords=query_text or None,
                raw_category_label=ENGINEERING_FAMILY_LABELS.get(category, category),
            )
            return search_by_structured_query(structured, top_k=wide_top_k), structured, "使用手动选择的类别，未调用自然语言翻译"
        if nl_enabled:
            return search_by_natural_language(query_text, top_k=wide_top_k)
        return search_by_text(query_text, top_k=wide_top_k), None, None

    if rerank_enabled:
        wide_top_k = max(20, top_k)
        results, nl_structured, nl_note = _search(wide_top_k)
        rerank_result = rerank_with_llm(query_text, results.hybrid)
        if rerank_result.needs_clarification:
            return {"clarification_pending": True, "clarification_question": rerank_result.clarification_question}
        reranked = rerank_result.ranked[:top_k]
        rerank_degraded_reason = rerank_result.degraded_reason
    else:
        results, nl_structured, nl_note = _search(top_k)

    return {
        "clarification_pending": False,
        "results": results,
        "nl_structured": nl_structured,
        "nl_note": nl_note,
        "reranked": reranked,
        "rerank_degraded_reason": rerank_degraded_reason,
    }


def _text_search_response(outcome: dict[str, Any]) -> dict[str, Any]:
    if outcome["clarification_pending"]:
        return {"needs_clarification": True, "clarification_question": outcome["clarification_question"]}
    result = outcome["results"]
    reranked = outcome["reranked"]
    return {
        "needs_clarification": False,
        "hybrid": [_hybrid_hit_to_dict(hit) for hit in result.hybrid],
        "families": list(result.families),
        "nl_structured": _structured_query_to_dict(outcome["nl_structured"]) if outcome["nl_structured"] else None,
        "nl_note": outcome["nl_note"],
        "reranked": [_reranked_hit_to_dict(item) for item in reranked] if reranked is not None else None,
        "rerank_degraded_reason": outcome["rerank_degraded_reason"],
    }


@app.post("/search/text")
def search_text(request: TextSearchRequest) -> dict[str, Any]:
    if not request.query.strip():
        raise HTTPException(status_code=400, detail="query 不能为空")
    if request.category and request.category not in ENGINEERING_FAMILY_LABELS:
        raise HTTPException(
            status_code=400, detail=f"未知的类别代码：{request.category!r}，只能是 {tuple(ENGINEERING_FAMILY_LABELS)} 之一"
        )
    started = time.perf_counter()
    try:
        outcome = _run_text_search(
            request.query.strip(), request.nl_enabled, request.rerank_enabled, request.top_k, request.category
        )
    except Exception as error:  # noqa: BLE001 - API 请求边界，同 app.py 的 UI 请求边界说明
        record_query("文字描述", time.perf_counter() - started, success=False)
        logger.exception("文字检索失败", extra={"query_length": len(request.query)})
        raise HTTPException(status_code=500, detail=str(error)) from error
    record_query("文字描述", time.perf_counter() - started, success=True)
    return _text_search_response(outcome)


class TextSearchClarifyRequest(BaseModel):
    original_query: str = Field(..., min_length=1, max_length=2000)
    supplement: str = Field(default="", max_length=1000)
    nl_enabled: bool = False
    top_k: int = Field(default=3, ge=1, le=50)


@app.post("/search/text/clarify")
def search_text_clarify(request: TextSearchClarifyRequest) -> dict[str, Any]:
    """N4 追问补充后重新检索：对齐 Streamlit 版"补充后重新检索"按钮——
    追问只发生在 rerank_enabled=True 的路径里，补充后固定仍走 rerank_enabled=True
    （不是把决定权交还前端，与既有实现同一约定）。
    """

    combined_query = (
        f"{request.original_query}；补充信息：{request.supplement.strip()}"
        if request.supplement.strip()
        else request.original_query
    )
    started = time.perf_counter()
    try:
        outcome = _run_text_search(combined_query, request.nl_enabled, True, request.top_k)
    except Exception as error:  # noqa: BLE001 - API 请求边界，同其它检索端点说明
        record_query("文字描述", time.perf_counter() - started, success=False)
        logger.exception("追问补充检索失败", extra={"combined_query": combined_query})
        raise HTTPException(status_code=500, detail=str(error)) from error
    record_query("文字描述", time.perf_counter() - started, success=True)
    return _text_search_response(outcome)


@app.get("/kg/{part_id}")
def kg_relations(part_id: str) -> dict[str, Any]:
    """零件的知识图谱直接邻域（工业化计划 W5）。冷缓存构图约 55~90s，
    不能让请求在这里干等——`ensure_knowledge_graph_ready()` 未就绪时立即
    返回 `ready=false`（后台线程已在预热，下次请求即可命中磁盘缓存），
    对齐 Streamlit 版 render_graph_relations 的处理方式。facts（导入资料
    事实）与 candidates（几何规则候选）分开返回，前端不得合并展示。
    """

    if not ensure_knowledge_graph_ready():
        return {"ready": False, "facts": [], "candidates": []}
    relations = expand_part_relations(part_id)
    return {"ready": True, "facts": relations["facts"], "candidates": relations["candidates"]}


@app.post("/search/step")
def search_step(file: UploadFile = File(...), top_k: int = Query(default=3, ge=1, le=50)) -> dict[str, Any]:
    started = time.perf_counter()
    query_path: Path | None = None
    query_mesh: dict[str, Any] | None = None
    try:
        chunks: list[bytes] = []
        total_bytes = 0
        while True:
            chunk = file.file.read(256 * 1024)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > _MAX_STEP_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="STEP 文件过大（最大支持 50MB）")
            chunks.append(chunk)
        content = b"".join(chunks)
        adapter = _UploadedFileAdapter(file.filename or "query.step", content)
        query_path = save_step_upload(adapter)
        result = search_by_step(query_path, top_k=top_k)
        try:
            # 查询文件用完即删，使用非缓存路径现算三角网格，避免污染 _mesh_triangles LRU 与 VISUAL_CACHE_DIR
            from machining_unified.cad.visual import extract_step_triangles_uncached

            query_mesh = _prepare_mesh_payload(extract_step_triangles_uncached(str(query_path.resolve())), _MESH_MAX_TRIANGLES)
        except Exception:  # noqa: BLE001 - 网格解析失败模式同 get_mesh，不可枚举
            logger.exception("查询文件三维预览生成失败，不影响检索结果", extra={"file_name": file.filename})
    except HTTPException:
        record_query("STEP 模型", time.perf_counter() - started, success=False)
        raise
    except ValueError as error:
        record_query("STEP 模型", time.perf_counter() - started, success=False)
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:  # noqa: BLE001 - API 请求边界，同 app.py 的 UI 请求边界说明
        record_query("STEP 模型", time.perf_counter() - started, success=False)
        logger.exception("STEP 检索失败", extra={"file_name": file.filename})
        raise HTTPException(status_code=500, detail=str(error)) from error
    finally:
        if query_path is not None:
            query_path.unlink(missing_ok=True)
    record_query("STEP 模型", time.perf_counter() - started, success=True)
    return {
        "identical": [_geometry_hit_to_dict(hit) for hit in result.identical],
        "geometry": [_geometry_hit_to_dict(hit) for hit in result.geometry],
        "semantic": [_semantic_hit_to_dict(hit) for hit in result.semantic],
        "query_mesh": query_mesh,
    }


def _run_image_job(job_id: str, image: Image.Image, top_k: int) -> None:
    started = time.perf_counter()
    try:
        result = search_by_image(image, _catalog(), top_k=top_k)
        record_query("零件图片", time.perf_counter() - started, success=True)
        _write_job(job_id, {
            "status": "done",
            "result": [_visual_hit_to_dict(hit) for hit in result.visual],
        })
    except Exception as error:  # noqa: BLE001 - 后台任务边界，异常必须落在任务状态里而不是让线程默默退出
        record_query("零件图片", time.perf_counter() - started, success=False)
        logger.exception("图片检索任务失败", extra={"job_id": job_id})
        _write_job(job_id, {"status": "error", "error": str(error)})


@app.post("/search/image", status_code=202)
def search_image(file: UploadFile = File(...), top_k: int = 3) -> dict[str, str]:
    if not (1 <= top_k <= 50):
        raise HTTPException(status_code=400, detail="top_k 必须在 1 到 50 之间")
    max_img_bytes = 20 * 1024 * 1024
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = file.file.read(256 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_img_bytes:
            raise HTTPException(status_code=413, detail="图片文件过大（最大支持 20MB）")
        chunks.append(chunk)
    try:
        image = Image.open(io.BytesIO(b"".join(chunks))).convert("RGB")
    except Exception as error:  # noqa: BLE001 - 上传内容不可信，任何解码失败都要转成 400 而不是 500
        raise HTTPException(status_code=400, detail=f"图片解析失败：{error}") from error

    job_id = str(uuid.uuid4())
    _write_job(job_id, {"status": "pending"})
    _image_executor.submit(_run_image_job, job_id, image, top_k)
    return {"job_id": job_id, "status": "pending"}


@app.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    try:
        job = _read_job(job_id)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if job is None:
        raise HTTPException(status_code=404, detail="job_id 不存在")
    return {"job_id": job_id, **job}


class BomValidateRequest(BaseModel):
    part_ids: list[str]


@app.get("/parts/{part_id}")
def get_part(part_id: str) -> dict[str, Any]:
    """图号反查（工业化计划 M2）：外部 PLM/ERP 按图号问"这个零件在库里吗"。"""

    record = find_part_by_id(part_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"图号 {part_id!r} 未在 CAD 目录中找到")
    return record


@app.post("/bom/validate")
def bom_validate(request: BomValidateRequest) -> dict[str, Any]:
    """BOM 校验（工业化计划 M2）：批量图号反查，供外部系统按图号对账。"""

    if not request.part_ids:
        raise HTTPException(status_code=400, detail="part_ids 不能为空")
    return validate_bom(request.part_ids)


class FeedbackRequest(BaseModel):
    part_id: str
    query: str
    result_snapshot: dict[str, Any]
    reason: str = ""


@app.post("/feedback")
def submit_feedback(request: FeedbackRequest) -> dict[str, Any]:
    """结果反馈闭环（数据补齐与试运行实施方案 D5）：结果卡片"标记这条不对"
    按钮的落盘入口。不做审批/统计面板，D6 试运行阶段人工翻 feedback.json 即可。
    """

    if not request.part_id.strip():
        raise HTTPException(status_code=400, detail="part_id 不能为空")
    record_feedback(
        part_id=request.part_id,
        query=request.query,
        result_snapshot=request.result_snapshot,
        reason=request.reason,
    )
    return {"status": "ok"}


# ---- 网格导出（W4，见 WEB_FRONTEND_MIGRATION.md）----
# 复用 cad/visual._mesh_triangles，不是 cad/viewer.step_mesh_payload：后者在
# 模块顶部以 st.components.v2.component(...) 注册 Streamlit 自定义组件，
# import 它会把这个纯 API 进程绑死在 Streamlit 运行时上；_mesh_triangles
# 是纯 numpy/OCP，且已经有磁盘缓存（VISUAL_CACHE_DIR，键=文件内容 MD5），
# 满足"不重新网格化"这条验收要求，不需要重新实现一遍缓存。
#
# _mesh_triangles 返回的是未归一化、未限量的三角面数组（形状 (N, 3, 3)），
# 供图片检索做像素比较用；这里在其基础上做浏览器画布需要的两件事：
# 按上限抽样三角面数量（多结果卡片同屏渲染的性能约束），以及
# 居中 + 按最大跨度缩放到单位坐标——两者都不会写回缓存，每次请求现算，
# 计算量在封顶后的三角面规模上是毫秒级，不值得为此再加一层缓存。
# 2026-09-15 实测真实故障：装配级大文件（IMU180-22B-000 等，实测单条
# 40 万+ 三角面）在 1800 这个上限（原为与 cad/viewer.py 的 MAX_TRIANGLES
# 对齐，那条注释成立的前提是"单个零件、预览框分辨不出三千面与一千八百
# 面的差别"，装配级大文件不满足这个前提）下，抽样后只剩不到 0.5% 的
# 三角面，前端渲染出来是互相不挨着的散点/线段碎片，不是可辨认的实体
# 形状——不是崩溃，是"能跑但结果看不懂"。调到 30000：装配级大文件仍会
# 抽样（不会传几十万个顶点拖垮浏览器），但抽样后的密度足以在预览框里
# 呈现出可辨认的整体轮廓；普通零件三角面数远低于这个上限，本来就不会
# 被抽样，不受影响。
_MESH_MAX_TRIANGLES = 30000
# 固定随机种子：同一个文件重复请求预览时抽样结果一致，不会同一个零件
# 每次刷新都换一批三角面、让人以为形状在变。
_MESH_SAMPLE_SEED = 20260915


def _prepare_mesh_payload(triangles: np.ndarray, max_triangles: int) -> dict[str, Any]:
    if len(triangles) > max_triangles:
        # 按固定步长抽样（原实现）在装配级大文件上会系统性地漏掉某些区域——
        # OCCT 按面遍历三角化结果，各面的三角面数量差异很大，固定步长容易
        # 连续落在同一批面里、跳过其余面，实测正是"上传的查询文件"预览格
        # 渲染成稀疏散点的根因。改成无放回随机抽样，统计上更接近对整个
        # 形状的均匀覆盖，不会系统性地漏掉任何区域。
        rng = np.random.default_rng(_MESH_SAMPLE_SEED)
        indices_pool = rng.choice(len(triangles), size=max_triangles, replace=False)
        triangles = triangles[indices_pool]
    points = triangles.reshape(-1, 3)
    mins, maxs = points.min(axis=0), points.max(axis=0)
    center = (mins + maxs) / 2
    span = max(float((maxs - mins).max()), 1e-6)
    normalized = (points - center) / span
    vertices = normalized.astype(np.float32).ravel().tolist()
    # 三角面数组本就是逐面独立的顶点（不共享），因此索引就是顺序自然数——
    # 不做顶点去重合并：那需要额外的哈希/合并步骤换来的顶点数收益，在
    # 封顶后的规模（至多 1800 面 = 5400 个顶点）上不值得，前端用
    # computeVertexNormals() 在未共享顶点上算出的正是每面法线，效果等同于
    # 平面着色（flat shading），与目录缩略图的 VTK 渲染观感一致。
    indices = list(range(len(points)))
    return {"vertices": vertices, "indices": indices, "triangle_count": int(len(triangles))}


_FAMILY_OPTIONS = tuple(FAMILY_LABELS.values())


# ---- 零件库（W3，见 WEB_FRONTEND_MIGRATION.md）----
@app.get("/catalog/overview")
def catalog_overview() -> dict[str, Any]:
    """包装 storage/data_status.collect_data_status()，供零件库页顶部状态卡片使用。"""

    status = collect_data_status()
    return {
        "catalog_count": status["catalog_count"],
        "catalog_mtime": status["catalog_mtime"],
        "attributed_count": status["attributed_count"],
        "stores": [
            {"key": s.key, "purpose": s.purpose, "count": s.count, "mtime": s.mtime, "error": s.error}
            for s in status["stores"]
        ],
        "ledger": status["ledger"],
        "multimodal_manifest": status["multimodal_manifest"],
        "healthy": status["healthy"],
        "issues": status["issues"],
        "family_options": list(_FAMILY_OPTIONS),
        "vendor_category_options": vendor_category_options(),
        # 四层合并"分类"筛选选项（身份为主分类，见《零件分类身份为主改造实施
        # 文档.md》）：(code, label) 元组列表——前端按 label 展示、按 code 过滤，
        # 不受"（自动）"徽标或前缀两段式展示文本影响。
        "category_options": display_category_options(),
    }


@app.get("/catalog/rows")
def catalog_rows_endpoint() -> list[dict[str, Any]]:
    """目录浏览表格数据。508 条全量返回，分页/筛选交给前端 el-table 本地处理——
    这个规模（对照 CLAUDE.md 的 ANN 索引门槛：<5000 时线性扫描是毫秒级）不值得
    为分页/筛选另起一套服务端查询参数协议，客户端过滤响应更快、实现也更简单。
    """

    return catalog_rows()


# cached_thumbnail() 底层的 VTK 离屏渲染管线（cad/visual._thumbnail_render_pipeline）
# 按设计跨整个目录复用同一个离屏 OpenGL 上下文（省去每条记录重开上下文的
# ~0.2~0.3s 固定开销）。这个设计在 Streamlit 里是安全的——一次脚本重跑内
# 缩略图是在同一个线程里逐条 for 循环渲染，从不并发。HTTP 场景不一样：
# 一页表格渲染会让浏览器同时发出约 20 个并发缩略图请求，FastAPI 对同步
# def 端点默认丢进线程池执行。**只加一把锁不够**：真实复现过——WGL 上下文
# 有线程亲和性，`wglMakeCurrent` 把上下文绑定到"当前调用它的那个线程"，
# 用完不会自动解绑；锁只保证不并发执行，不保证每次执行都在同一个线程上，
# 而 FastAPI 线程池会在多个 worker 线程间轮转。第一个请求把上下文绑定到
# 线程 A 后，后续请求即使被锁串行化到线程 B/C/D，`wglMakeCurrent` 依然会
# 失败（日志刷屏 "wglMakeCurrent failed... error 170"，此后这一进程里的
# 缩略图全部 500，永久性的，不是偶发）。真正的修法是保证每次渲染都发生在
# 同一个操作系统线程上——用一个只有 1 个 worker 的专属线程池承接所有
# VTK 渲染调用，而不是让它落在 FastAPI 的通用线程池里。
_thumbnail_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vtk-thumbnail")


@app.get("/catalog/thumbnail/{part_id}")
def catalog_thumbnail(part_id: str) -> Response:
    """目录浏览表格的缩略图列。只读磁盘网格缓存命中才出图（cached_thumbnail
    的既有语义：不在这里触发任何 STEP 重新解析），未命中返回一张空白占位图，
    与 Streamlit 版 status_components.py 的 _BLANK_THUMBNAIL 同一处理方式——
    避免把"还没被检索碰过、没有网格缓存"误读成"渲染失败"。
    """

    record = find_part_by_id(part_id)
    image = _thumbnail_executor.submit(cached_thumbnail, record, 180).result() if record is not None else None
    if image is None:
        image = Image.new("RGB", (180, 180), "white")
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=85)
    return Response(content=buffer.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})


@app.get("/catalog/{part_id}/similar")
def catalog_similar(part_id: str, top_k: int = Query(default=5, ge=1, le=50)) -> dict[str, Any]:
    """零件库"以此零件发起检索"：对已在目录里的零件重新跑一次几何相似检索，
    只读、不写任何数据——直接复用 search_by_step，不重新实现一遍算法。
    与 Streamlit 版 status_components._run_search_from_row 行为一致：只展示
    geometry 区，不展示 identical/semantic（选中的零件本来就是目录里的记录，
    identical 区找到的只会是它自己或指纹碰撞的干扰项，对这个场景没有信息量）。
    """

    record = find_part_by_id(part_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"图号 {part_id!r} 未在 CAD 目录中找到")
    source = PROJECT_ROOT / str(record.get("source_file") or "")
    if not source.is_file():
        raise HTTPException(status_code=404, detail=f"源文件不存在：{record.get('source_file')}")
    try:
        result = search_by_step(source, top_k=top_k)
    except Exception as error:  # noqa: BLE001 - API 请求边界，同其它检索端点说明
        logger.exception("以目录零件发起检索失败", extra={"part_id": part_id})
        raise HTTPException(status_code=500, detail=f"检索失败：{error}") from error
    return {"geometry": [_geometry_hit_to_dict(hit) for hit in result.geometry]}


class ClassificationOverrideRequest(BaseModel):
    part_id: str
    part_family: str


@app.post("/catalog/classifications")
def save_classification_override(request: ClassificationOverrideRequest) -> dict[str, Any]:
    """人工复核零件族分类回写（工业化计划 L2）。O5 第一个写接口——校验族白名单，
    原子落盘（复用 knowledge/manifests.set_part_family_override，不重新实现）。
    """

    if not request.part_id.strip():
        raise HTTPException(status_code=400, detail="part_id 不能为空")
    if request.part_family not in KNOWN_PART_FAMILIES:
        raise HTTPException(
            status_code=400, detail=f"未知的零件族代码：{request.part_family!r}，只能是 {KNOWN_PART_FAMILIES} 之一"
        )
    set_part_family_override(request.part_id, request.part_family, updated_by="Web 面板人工复核")
    logger.info("零件族人工复核已保存", extra={"part_id": request.part_id, "part_family": request.part_family})
    return {"saved": True, "part_id": request.part_id, "part_family": request.part_family}


@app.get("/mesh/{part_id}")
def get_mesh(part_id: str) -> JSONResponse:
    """导出归一化三角网格供 Three.js 查看器渲染（工业化计划 W4）。"""

    record = find_part_by_id(part_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"图号 {part_id!r} 未在 CAD 目录中找到")
    source = PROJECT_ROOT / str(record.get("source_file") or "")
    if not source.is_file():
        raise HTTPException(status_code=404, detail=f"源文件不存在：{record.get('source_file')}")
    try:
        triangles = _mesh_triangles(str(source.resolve()))
    except Exception as error:  # noqa: BLE001 - API 请求边界，同其它检索端点说明
        logger.exception("网格导出失败", extra={"part_id": part_id})
        raise HTTPException(status_code=500, detail=f"网格解析失败：{error}") from error
    payload = _prepare_mesh_payload(triangles, _MESH_MAX_TRIANGLES)
    # 网格随源文件内容确定性生成（_mesh_triangles 已按文件 MD5 缓存），
    # 允许浏览器/CDN 缓存一天；源文件几乎不会在没有重建目录的情况下原地变化。
    return JSONResponse(content=payload, headers={"Cache-Control": "public, max-age=86400"})


# ---- 前端静态托管（W1，见 WEB_FRONTEND_MIGRATION.md）----
_API_PREFIXES = ("/api", "/search", "/parts", "/jobs", "/healthz", "/metrics", "/bom", "/catalog", "/kg", "/trend", "/mesh", "/feedback")
# "/catalog" 同时是零件库页面的前端路由（router/index.ts）和 W3 计划新增的
# API 前缀（GET /catalog/rows 等），裸路径 "/catalog" 必须走 SPA 而不是 404——
# 只有 "/catalog/xxx" 这种带子路径的才是 API。用一个显式白名单处理这个交叉，
# 比把 "/catalog" 从 _API_PREFIXES 里删掉更安全：后者会让 "/catalogfoo" 这类
# 路径也被误判成 SPA 页面。
_FRONTEND_EXACT_ROUTES = ("/model-search", "/catalog", "/text-to-cad")


def _mount_frontend() -> None:
    assets_dir = WEB_DIST_DIR / "assets"
    index_file = WEB_DIST_DIR / "index.html"
    if not assets_dir.is_dir() or not index_file.is_file():
        logger.info("前端产物未找到（%s），API 以纯接口模式启动", WEB_DIST_DIR)
        return
    app.mount("/assets", StaticFiles(directory=assets_dir), name="web-assets")

    # 关键：response_model=None 必须写，否则 FastAPI 把返回注解当 response model
    # 解析，抛 FastAPIError: Invalid args for response field。
    @app.get("/{full_path:path}", include_in_schema=False, response_model=None)
    def spa_fallback(full_path: str):
        # full_path 来自 FastAPI 的 path 转换器，不带开头的 "/"；
        # _API_PREFIXES 里的条目带 "/"，直接 startswith 永远不匹配，
        # 会把本该 404 的 API 路径误当成 SPA 页面返回 index.html。
        full = "/" + full_path
        if full in _FRONTEND_EXACT_ROUTES:
            return HTMLResponse(index_file.read_bytes(), media_type="text/html")
        if full.startswith(_API_PREFIXES):
            raise HTTPException(status_code=404, detail="接口不存在")
        candidate = (WEB_DIST_DIR / full_path).resolve()
        if WEB_DIST_DIR.resolve() in candidate.parents and candidate.is_file():
            return FileResponse(candidate)
        return HTMLResponse(index_file.read_bytes(), media_type="text/html")


_mount_frontend()
