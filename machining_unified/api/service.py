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

import json
import logging
import os
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel

from machining_unified.cad.retrieval import load_cad_catalog
from machining_unified.cad.visual import _mesh_triangles
from machining_unified.config.logging_setup import configure_logging
from machining_unified.config.paths import API_JOB_STORE_DIR, PROJECT_ROOT, WEB_DIST_DIR
from machining_unified.dto import GeometryHit, HybridHit, SemanticHit, VisualHit
from machining_unified.knowledge.engineering import ensure_knowledge_graph_ready
from machining_unified.observability import health
from machining_unified.observability.metrics import evaluate_alerts, record_query, snapshot
from machining_unified.services.model_search import save_step_upload, search_by_image, search_by_step, search_by_text
from machining_unified.services.plm_connector import find_part_by_id, validate_bom

logger = configure_logging()
app = FastAPI(title="工艺智核检索服务", version="1.0.0")

# 图片检索任务是唯一走异步的分支，用一个有限线程池承接，避免无限制并发
# 拖垮内存/显存；STEP 与文字检索走同步请求，天然受 uvicorn/Starlette 自身
# 的并发模型约束，不需要额外的池。
_IMAGE_JOB_WORKERS = 4
_image_executor = ThreadPoolExecutor(max_workers=_IMAGE_JOB_WORKERS, thread_name_prefix="image-search-job")


def _job_path(job_id: str) -> Path:
    return API_JOB_STORE_DIR / f"{job_id}.json"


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


@app.on_event("startup")
def _on_startup() -> None:
    _catalog()
    # 尽早触发知识图谱磁盘缓存预热，理由与 app.py 相同：给它比第一次真实
    # 请求更长的准备时间（见 O6）。
    ensure_knowledge_graph_ready()

    # 多 worker 部署下，BGE 向量模型和 Chroma 连接是每个 worker 进程各自的
    # lru_cache（见 retrieval/cad_rag.py），不跨进程共享。这个 startup 钩子
    # 会在每个 worker 进程里各跑一次，因此这里发一次真实的哑查询能确保
    # "每一个" worker 在接真实流量前都是热的——只警告日志、不因预热失败
    # 阻止服务启动。实测：不做这一步时，多 worker 场景下"运气不好"分到冷
    # worker 的并发请求会连同模型加载一起排队，10 并发 p95 从个位数秒
    # 恶化到 15~18 秒；预热后回到与单请求延迟同量级。
    try:
        search_by_text("预热查询", top_k=1)
    except Exception:  # noqa: BLE001 - 预热失败不该阻止服务启动，只留痕
        logger.exception("启动预热失败，服务仍会启动，但首个真实请求可能变慢")


class TextSearchRequest(BaseModel):
    query: str
    top_k: int = 3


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
        "graph_score": hit.graph_score,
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


@app.post("/search/text")
def search_text(request: TextSearchRequest) -> dict[str, Any]:
    if not request.query.strip():
        raise HTTPException(status_code=400, detail="query 不能为空")
    started = time.perf_counter()
    try:
        result = search_by_text(request.query.strip(), top_k=request.top_k)
    except Exception as error:  # noqa: BLE001 - API 请求边界，同 app.py 的 UI 请求边界说明
        record_query("文字描述", time.perf_counter() - started, success=False)
        logger.exception("文字检索失败", extra={"query_length": len(request.query)})
        raise HTTPException(status_code=500, detail=str(error)) from error
    record_query("文字描述", time.perf_counter() - started, success=True)
    return {
        "semantic": [_semantic_hit_to_dict(hit) for hit in result.semantic],
        "hybrid": [_hybrid_hit_to_dict(hit) for hit in result.hybrid],
        "families": list(result.families),
    }


@app.post("/search/step")
def search_step(file: UploadFile = File(...), top_k: int = 3) -> dict[str, Any]:
    started = time.perf_counter()
    query_path: Path | None = None
    try:
        content = file.file.read()
        adapter = _UploadedFileAdapter(file.filename or "query.step", content)
        query_path = save_step_upload(adapter)
        result = search_by_step(query_path, top_k=top_k)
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
    try:
        image = Image.open(file.file).convert("RGB")
    except Exception as error:  # noqa: BLE001 - 上传内容不可信，任何解码失败都要转成 400 而不是 500
        raise HTTPException(status_code=400, detail=f"图片解析失败：{error}") from error

    job_id = str(uuid.uuid4())
    _write_job(job_id, {"status": "pending"})
    _image_executor.submit(_run_image_job, job_id, image, top_k)
    return {"job_id": job_id, "status": "pending"}


@app.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    job = _read_job(job_id)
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


# ---- 网格导出（W4，见 WEB_FRONTEND_MIGRATION.md）----
# 复用 cad/visual._mesh_triangles，不是 cad/viewer.step_mesh_payload：后者在
# 模块顶部以 st.components.v2.component(...) 注册 Streamlit 自定义组件，
# import 它会把这个纯 API 进程绑死在 Streamlit 运行时上；_mesh_triangles
# 是纯 numpy/OCP，且已经有磁盘缓存（VISUAL_CACHE_DIR，键=文件内容 MD5），
# 满足"不重新网格化"这条验收要求，不需要重新实现一遍缓存。
#
# _mesh_triangles 返回的是未归一化、未限量的三角面数组（形状 (N, 3, 3)），
# 供图片检索做像素比较用；这里在其基础上做浏览器画布需要的两件事：
# 按等间隔抽样封顶三角面数量（多结果卡片同屏渲染的性能约束），以及
# 居中 + 按最大跨度缩放到单位坐标——两者都不会写回缓存，每次请求现算，
# 计算量在封顶后的三角面规模上是毫秒级，不值得为此再加一层缓存。
_MESH_MAX_TRIANGLES = 1800  # 与 cad/viewer.py 的 MAX_TRIANGLES 取值一致：
# 190~260px 的预览框分辨不出三千面与一千八百面的差别，取后者换取帧率。


def _prepare_mesh_payload(triangles: np.ndarray, max_triangles: int) -> dict[str, Any]:
    if len(triangles) > max_triangles:
        stride = max(1, len(triangles) // max_triangles)
        triangles = triangles[::stride][:max_triangles]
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
_API_PREFIXES = ("/search", "/parts", "/jobs", "/healthz", "/metrics", "/bom", "/catalog", "/kg", "/trend", "/mesh")
# "/catalog" 同时是零件库页面的前端路由（router/index.ts）和 W3 计划新增的
# API 前缀（GET /catalog/rows 等），裸路径 "/catalog" 必须走 SPA 而不是 404——
# 只有 "/catalog/xxx" 这种带子路径的才是 API。用一个显式白名单处理这个交叉，
# 比把 "/catalog" 从 _API_PREFIXES 里删掉更安全：后者会让 "/catalogfoo" 这类
# 路径也被误判成 SPA 页面。
_FRONTEND_EXACT_ROUTES = ("/model-search", "/catalog")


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
