"""外观概念 3D（自由曲面 / 扩散网格生成）多引擎适配器。

面向异形外观、人体工学外壳、工业设计概念草模等不适合纯代码 B-Rep 表达的场景，
统一适配三类主流 Text-to-3D 引擎（在 .env 中配置哪家密钥即自动解锁）：
1. Tripo3D（TRIPO_API_KEY，可选 TRIPO_BASE_URL）
2. Meshy（MESHY_API_KEY，可选 MESHY_BASE_URL）
3. 混元 3D / 自建 HTTP 服务（HUNYUAN3D_BASE_URL，可选 HUNYUAN3D_API_KEY）

作业状态与产物落盘于 ``data/runtime/text_to_cad/concept_{job_id}/``（多 worker 共享、受 TTL 清理管理）。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

from machining_unified.config.paths import PROJECT_ROOT, TEXT_TO_CAD_DIR
from machining_unified.text_to_cad.telemetry import record_audit_event

logger = logging.getLogger(__name__)

_JOB_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{4,64}$")
_CONCEPT_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="concept-3d-job")

_TRIPO_DEFAULT_URL = "https://openapi.tripo3d.ai/v3"
_MESHY_DEFAULT_URL = "https://api.meshy.ai/openapi/v2"


@dataclass(frozen=True)
class ConceptProviderConfig:
    id: str
    label: str
    description: str
    api_key: str | None
    base_url: str
    missing_env_hint: str

    @property
    def configured(self) -> bool:
        if self.id == "hunyuan3d":
            return bool(self.base_url and self.base_url.strip())
        return bool(self.api_key and self.api_key.strip())


def _build_provider_registry() -> list[ConceptProviderConfig]:
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    return [
        ConceptProviderConfig(
            id="tripo3d",
            label="Tripo3D（推荐 · 速度快）",
            description="中英文理解强、生成约 20~40 秒，输出带 PBR 贴图的 GLB 模型",
            api_key=os.getenv("TRIPO_API_KEY"),
            base_url=(os.getenv("TRIPO_BASE_URL") or _TRIPO_DEFAULT_URL).rstrip("/"),
            missing_env_hint="需在 .env 配置 TRIPO_API_KEY",
        ),
        ConceptProviderConfig(
            id="meshy",
            label="Meshy（高精度材质）",
            description="工业设计与游戏级 PBR 概念造型，支持多种艺术/写实风格",
            api_key=os.getenv("MESHY_API_KEY"),
            base_url=(os.getenv("MESHY_BASE_URL") or _MESHY_DEFAULT_URL).rstrip("/"),
            missing_env_hint="需在 .env 配置 MESHY_API_KEY",
        ),
        ConceptProviderConfig(
            id="hunyuan3d",
            label="混元 3D / 自建端点",
            description="对接私有部署的 Hunyuan3D-2 / 自建 HTTP Text-to-3D 网关",
            api_key=os.getenv("HUNYUAN3D_API_KEY"),
            base_url=(os.getenv("HUNYUAN3D_BASE_URL") or "").rstrip("/"),
            missing_env_hint="需在 .env 配置 HUNYUAN3D_BASE_URL",
        ),
    ]


def list_concept_providers() -> list[dict[str, Any]]:
    registry = _build_provider_registry()
    default_id = next((p.id for p in registry if p.configured), registry[0].id)
    return [
        {
            "id": p.id,
            "label": p.label,
            "description": p.description,
            "configured": p.configured,
            "is_default": p.id == default_id,
            "missing_env_hint": "" if p.configured else p.missing_env_hint,
        }
        for p in registry
    ]


def resolve_concept_provider(provider_id: str | None = None) -> ConceptProviderConfig:
    registry = _build_provider_registry()
    if provider_id:
        for p in registry:
            if p.id == provider_id:
                return p
        raise ValueError(f"未知的概念 3D 引擎：{provider_id!r}")
    for p in registry:
        if p.configured:
            return p
    return registry[0]


def _job_dir(job_id: str) -> Path:
    if not _JOB_ID_RE.match(job_id):
        raise ValueError(f"非法的任务 ID：{job_id!r}")
    return TEXT_TO_CAD_DIR / f"concept_{job_id}"


def _job_meta_path(job_id: str) -> Path:
    return _job_dir(job_id) / "concept_job.json"


def _write_job_atomic(job_id: str, payload: dict[str, Any]) -> None:
    path = _job_meta_path(job_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".json", dir=path.parent)
    os.close(fd)
    tmp_path = Path(tmp)
    try:
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_path.replace(path)
    except OSError:
        tmp_path.unlink(missing_ok=True)
        raise


def _update_job(job_id: str, **updates: Any) -> dict[str, Any] | None:
    """更新任务状态；若任务目录已被用户删除则静默中止，防止复活僵尸任务。"""
    if not _job_meta_path(job_id).is_file():
        return None
    try:
        job = get_concept_job(job_id)
    except FileNotFoundError:
        return None
    job.update(updates)
    job["updated_at"] = time.time()
    if not _job_dir(job_id).is_dir():
        return None
    _write_job_atomic(job_id, job)
    return job


def _download_binary(url: str, dest: Path, headers: dict[str, str] | None = None) -> int:
    resp = requests.get(url, headers=headers or {}, timeout=120)
    resp.raise_for_status()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(resp.content)
    return dest.stat().st_size


def _run_tripo3d(cfg: ConceptProviderConfig, job_id: str, prompt: str, style: str) -> Path:
    """对接 Tripo3D OpenAPI v3（同时兼容自定义 v2 代理端点）。"""
    headers = {
        "Authorization": f"Bearer {cfg.api_key}",
        "Content-Type": "application/json",
        "User-Agent": "machining-unified-ai/1.0",
    }
    full_prompt = f"{prompt} ({style})" if style else prompt
    is_v3 = "/v3" in cfg.base_url or "openapi.tripo3d" in cfg.base_url

    if is_v3:
        submit_url = f"{cfg.base_url}/generation/text-to-model"
        tripo_model = os.getenv("TRIPO_MODEL") or "v3.5-20261108"
        submit_body: dict[str, Any] = {"prompt": full_prompt, "model": tripo_model}
    else:
        submit_url = f"{cfg.base_url}/task"
        submit_body = {"type": "text_to_model", "prompt": full_prompt}

    resp = requests.post(submit_url, headers=headers, json=submit_body, timeout=30)
    if not resp.ok:
        raise RuntimeError(f"Tripo3D 提交失败（HTTP {resp.status_code}）：{resp.text[:300]}")
    body = resp.json()
    task_id = (body.get("data") or {}).get("task_id")
    if not task_id:
        raise RuntimeError(f"Tripo3D 未返回 task_id：{body}")

    poll_url = f"{cfg.base_url}/tasks/{task_id}" if is_v3 else f"{cfg.base_url}/task/{task_id}"
    deadline = time.monotonic() + 240.0
    while time.monotonic() < deadline:
        time.sleep(2.5)
        poll = requests.get(poll_url, headers=headers, timeout=20)
        poll.raise_for_status()
        data = poll.json().get("data") or {}
        st = str(data.get("status") or "").lower()
        prog = int(data.get("progress") or 10)
        if _update_job(job_id, status="running", progress=min(95, max(10, prog)), external_task_id=task_id) is None:
            raise _JobDeletedError()
        if st == "success":
            out = data.get("output") or {}
            glb_url = out.get("model_url") or out.get("pbr_model") or out.get("model") or out.get("base_model")
            if not glb_url:
                raise RuntimeError(f"Tripo3D 任务完成但未返回 GLB 链接：{out}")
            if not _job_dir(job_id).is_dir():
                raise _JobDeletedError()
            glb_path = _job_dir(job_id) / "model.glb"
            _download_binary(glb_url, glb_path)
            return glb_path
        if st in ("failed", "cancelled", "banned", "expired"):
            raise RuntimeError(f"Tripo3D 生成失败（status={st}）")
    raise RuntimeError("Tripo3D 生成超时（超过 4 分钟）")


def _run_meshy(cfg: ConceptProviderConfig, job_id: str, prompt: str, style: str) -> Path:
    headers = {"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"}
    art_style = "sculpture" if "灰模" in style else "realistic"
    resp = requests.post(
        f"{cfg.base_url}/text-to-3d",
        headers=headers,
        json={"mode": "preview", "prompt": prompt, "art_style": art_style, "should_remesh": True},
        timeout=30,
    )
    resp.raise_for_status()
    task_id = resp.json().get("result")
    if not task_id:
        raise RuntimeError(f"Meshy 未返回任务 ID：{resp.text[:200]}")

    deadline = time.monotonic() + 240.0
    while time.monotonic() < deadline:
        time.sleep(3.0)
        poll = requests.get(f"{cfg.base_url}/text-to-3d/{task_id}", headers=headers, timeout=20)
        poll.raise_for_status()
        data = poll.json()
        st = str(data.get("status") or "").upper()
        prog = int(data.get("progress") or 10)
        if _update_job(job_id, status="running", progress=min(95, max(10, prog)), external_task_id=task_id) is None:
            raise _JobDeletedError()
        if st == "SUCCEEDED":
            glb_url = (data.get("model_urls") or {}).get("glb")
            if not glb_url:
                raise RuntimeError("Meshy 任务完成但未返回 GLB 下载链接")
            if not _job_dir(job_id).is_dir():
                raise _JobDeletedError()
            glb_path = _job_dir(job_id) / "model.glb"
            _download_binary(glb_url, glb_path)
            return glb_path
        if st in ("FAILED", "EXPIRED"):
            err = (data.get("task_error") or {}).get("message") or st
            raise RuntimeError(f"Meshy 生成失败：{err}")
    raise RuntimeError("Meshy 生成超时（超过 4 分钟）")


def _run_hunyuan3d(cfg: ConceptProviderConfig, job_id: str, prompt: str, style: str) -> Path:
    """对接自建 Hunyuan3D / OpenAI 风格 HTTP Text-to-3D 网关。"""
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"
    _update_job(job_id, status="running", progress=25)
    resp = requests.post(
        f"{cfg.base_url}/generate",
        headers=headers,
        json={"prompt": prompt, "style": style, "format": "glb"},
        timeout=240,
    )
    resp.raise_for_status()
    glb_path = _job_dir(job_id) / "model.glb"
    ctype = (resp.headers.get("Content-Type") or "").lower()
    if "model/gltf-binary" in ctype or "application/octet-stream" in ctype:
        glb_path.write_bytes(resp.content)
        return glb_path
    data = resp.json()
    glb_url = data.get("glb_url") or data.get("model_url")
    if glb_url:
        _download_binary(glb_url, glb_path, headers=headers)
        return glb_path
    raise RuntimeError(f"混元 3D 端点未返回 GLB 文件或下载链接：{str(data)[:200]}")


class _JobDeletedError(Exception):
    """任务运行期间已被用户删除，后台线程应静默退出且不得重建目录。"""


def _worker_execute(job_id: str, cfg: ConceptProviderConfig, prompt: str, style: str) -> None:
    started = time.perf_counter()
    try:
        if _update_job(job_id, status="running", progress=10) is None:
            return
        if cfg.id == "tripo3d":
            glb_path = _run_tripo3d(cfg, job_id, prompt, style)
        elif cfg.id == "meshy":
            glb_path = _run_meshy(cfg, job_id, prompt, style)
        elif cfg.id == "hunyuan3d":
            glb_path = _run_hunyuan3d(cfg, job_id, prompt, style)
        else:
            raise ValueError(f"不支持的引擎：{cfg.id}")

        if not _job_meta_path(job_id).is_file():
            return
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        size_bytes = glb_path.stat().st_size if glb_path.is_file() else 0
        _update_job(
            job_id,
            status="succeeded",
            progress=100,
            glb_ready=True,
            size_bytes=size_bytes,
            elapsed_ms=round(elapsed_ms, 1),
            error=None,
        )
        record_audit_event("concept_3d", session_id=job_id, model_id=cfg.id, ok=True, llm_ms=elapsed_ms)
    except _JobDeletedError:
        logger.info("外观概念 3D 任务已删除，后台线程退出", extra={"job_id": job_id, "provider": cfg.id})
        return
    except Exception as exc:  # noqa: BLE001 - 外部 3D 服务边界
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        logger.exception("外观概念 3D 生成失败", extra={"job_id": job_id, "provider": cfg.id})
        _update_job(
            job_id,
            status="failed",
            elapsed_ms=round(elapsed_ms, 1),
            error=str(exc),
        )
        record_audit_event("concept_3d", session_id=job_id, model_id=cfg.id, ok=False, llm_ms=elapsed_ms, error=str(exc))


def submit_concept_job(prompt: str, provider_id: str | None = None, style: str = "") -> dict[str, Any]:
    """提交异步自由曲面 3D 概念生成任务，立即返回 job_id 供前端轮询。"""
    clean_prompt = prompt.strip()
    if not clean_prompt:
        raise ValueError("请输入外观概念描述")
    cfg = resolve_concept_provider(provider_id)
    if not cfg.configured:
        raise RuntimeError(
            f"外观概念引擎「{cfg.label}」尚未配置（{cfg.missing_env_hint}）。"
            "请在服务器 .env 中添加对应密钥并重启服务后即可使用。"
        )

    job_id = uuid.uuid4().hex[:12]
    now = time.time()
    job: dict[str, Any] = {
        "job_id": job_id,
        "title": clean_prompt[:32],
        "prompt": clean_prompt,
        "style": style,
        "provider": cfg.id,
        "provider_label": cfg.label,
        "status": "pending",
        "progress": 5,
        "glb_ready": False,
        "size_bytes": 0,
        "elapsed_ms": 0.0,
        "error": None,
        "created_at": now,
        "updated_at": now,
    }
    _write_job_atomic(job_id, job)
    _CONCEPT_EXECUTOR.submit(_worker_execute, job_id, cfg, clean_prompt, style)
    return _attach_urls(job)


def _attach_urls(job: dict[str, Any]) -> dict[str, Any]:
    out = dict(job)
    out["glb_url"] = f"/api/text-to-cad/concept/jobs/{job['job_id']}/model.glb" if job.get("glb_ready") else None
    return out


def get_concept_job(job_id: str) -> dict[str, Any]:
    path = _job_meta_path(job_id)
    if not path.is_file():
        raise FileNotFoundError(f"未找到概念 3D 任务：{job_id}")
    return _attach_urls(json.loads(path.read_text(encoding="utf-8")))


def list_concept_jobs(limit: int = 30) -> list[dict[str, Any]]:
    if not TEXT_TO_CAD_DIR.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for meta in TEXT_TO_CAD_DIR.glob("concept_*/concept_job.json"):
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
            items.append(_attach_urls(data))
        except Exception:
            continue
    items.sort(key=lambda x: float(x.get("updated_at") or 0.0), reverse=True)
    return items[:limit]


def delete_concept_job(job_id: str) -> bool:
    jdir = _job_dir(job_id)
    if not jdir.is_dir():
        raise FileNotFoundError(f"未找到概念 3D 任务：{job_id}")
    shutil.rmtree(jdir, ignore_errors=True)
    return True


def get_concept_glb_path(job_id: str) -> Path:
    path = _job_dir(job_id) / "model.glb"
    if not path.is_file():
        raise FileNotFoundError(f"概念 3D 任务 {job_id} 尚未产出 GLB 文件")
    return path
