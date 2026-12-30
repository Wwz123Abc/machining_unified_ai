"""常驻预热沙箱调度器（参考 earthtojake/text-to-cad Warm Worker 架构）。

相比每次请求拉起新 Python 进程：
- 预热子进程只导入一次 ``build123d`` / ``nanocct``，调参重算从 2~6 秒降到 ~0.2~0.8 秒；
- 仍在独立子进程内执行，主 FastAPI 进程零原生内核污染；
- 内置超时强杀重启、请求计数回收（每 50 次重建自动轮换防内存累积）与空闲自动退出（5 分钟无请求释放内存）。
"""

from __future__ import annotations

import atexit
import hashlib
import json
import logging
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from machining_unified.config.paths import PROJECT_ROOT, TEXT_TO_CAD_DIR
from machining_unified.text_to_cad._runner import validate_code_ast

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECONDS = 60
_WORKER_STARTUP_TIMEOUT = 25.0
_MAX_JOBS_PER_WORKER = 50
_WORKER_IDLE_TTL_SECONDS = float(os.getenv("T2C_WORKER_IDLE_TTL", "300"))
_MAX_CONCURRENT_QUEUE = max(1, int(os.getenv("T2C_MAX_QUEUE", "8")))
_CACHE_DIR = TEXT_TO_CAD_DIR / "_build_cache"
_MAX_CACHE_ENTRIES = 100
_CACHE_LOCK = threading.Lock()


class SandboxBusyError(RuntimeError):
    """建模队列达到背压上限时抛出，由 API 层映射为 HTTP 503。"""


@dataclass
class SandboxResult:
    ok: bool
    elapsed_ms: float
    error: str | None = None
    traceback: str | None = None
    params_schema: list[dict[str, Any]] = field(default_factory=list)
    resolved_params: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    exports: dict[str, bool] = field(default_factory=dict)
    mesh: dict[str, Any] | None = None
    cache_hit: bool = False
    build_key: str = ""


class _WarmWorker:
    """单实例常驻预热子进程管理器（线程安全）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._queue_sem = threading.BoundedSemaphore(_MAX_CONCURRENT_QUEUE)
        self._proc: subprocess.Popen[str] | None = None
        self._stdout_queue: queue.Queue[str | None] = queue.Queue()
        self._jobs_handled = 0
        self._last_used = 0.0
        atexit.register(self.shutdown)

    def _reader_thread(self, pipe: Any, out_q: queue.Queue[str | None]) -> None:
        try:
            for line in pipe:
                out_q.put(line)
        except Exception:
            pass
        finally:
            out_q.put(None)

    def _kill_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self._jobs_handled = 0
        if proc is not None:
            try:
                proc.kill()
                proc.wait(timeout=3)
            except Exception:
                pass

    def _ensure_started_locked(self) -> None:
        now = time.monotonic()
        if self._proc is not None:
            if self._proc.poll() is not None:
                self._kill_locked()
            elif self._jobs_handled >= _MAX_JOBS_PER_WORKER:
                logger.info("预热建模 Worker 达到轮换次数上限，自动重启释放内存")
                self._kill_locked()
            elif self._last_used and (now - self._last_used) > _WORKER_IDLE_TTL_SECONDS:
                self._kill_locked()

        if self._proc is not None:
            return

        cmd = [sys.executable, "-m", "machining_unified.text_to_cad._runner", "--worker"]
        proc = subprocess.Popen(
            cmd,
            cwd=str(PROJECT_ROOT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        out_q: queue.Queue[str | None] = queue.Queue()
        t = threading.Thread(target=self._reader_thread, args=(proc.stdout, out_q), daemon=True)
        t.start()
        # 必须启动 stderr 持续排空线程，避免 Windows 管道缓冲写满导致常驻子进程永久死锁
        from collections import deque as _deque

        err_buf: _deque[str] = _deque(maxlen=60)

        def _drain_stderr(stream: Any, buf: _deque[str]) -> None:
            try:
                for line in stream:
                    buf.append(line.rstrip())
            except Exception:
                pass

        if proc.stderr is not None:
            threading.Thread(target=_drain_stderr, args=(proc.stderr, err_buf), daemon=True).start()

        try:
            ready_line = out_q.get(timeout=_WORKER_STARTUP_TIMEOUT)
        except queue.Empty as exc:
            proc.kill()
            raise RuntimeError("建模预热子进程启动超时") from exc

        if not ready_line:
            stderr_txt = "\n".join(err_buf)[-1200:]
            proc.kill()
            raise RuntimeError(f"建模预热子进程启动失败：{stderr_txt}")

        self._proc = proc
        self._stdout_queue = out_q
        self._stderr_buf = err_buf
        self._jobs_handled = 0
        self._last_used = time.monotonic()

    def run_job(self, req_path: Path, res_path: Path, timeout_seconds: int) -> tuple[bool, str]:
        if not self._queue_sem.acquire(blocking=False):
            raise SandboxBusyError("建模内核队列繁忙，请稍候 2~3 秒后重试")
        try:
            with self._lock:
                self._ensure_started_locked()
                assert self._proc is not None and self._proc.stdin is not None
                try:
                    self._proc.stdin.write(
                        json.dumps({"req_path": str(req_path), "res_path": str(res_path)}) + "\n"
                    )
                    self._proc.stdin.flush()
                except OSError:
                    # 管道意外断开，立即重建一次再试
                    self._kill_locked()
                    self._ensure_started_locked()
                    assert self._proc is not None and self._proc.stdin is not None
                    self._proc.stdin.write(
                        json.dumps({"req_path": str(req_path), "res_path": str(res_path)}) + "\n"
                    )
                    self._proc.stdin.flush()

                try:
                    reply_line = self._stdout_queue.get(timeout=timeout_seconds)
                except queue.Empty:
                    self._kill_locked()
                    return False, f"建模执行超时（超过 {timeout_seconds} 秒），已自动重置沙箱进程"

                if reply_line is None:
                    err_buf = getattr(self, "_stderr_buf", None)
                    stderr_txt = ("\n".join(err_buf)[-1200:]) if err_buf else ""
                    self._kill_locked()
                    return False, f"建模子进程意外退出：{stderr_txt or '无错误输出'}"

                self._jobs_handled += 1
                self._last_used = time.monotonic()
                return True, ""
        finally:
            self._queue_sem.release()

    def shutdown(self) -> None:
        with self._lock:
            self._kill_locked()


_WARM_WORKER = _WarmWorker()


def _compute_kernel_cache_version() -> str:
    """基于几何执行器与高阶机械特征库源码计算内部缓存版本，避免内核/库更新后误复用旧实体。"""
    h = hashlib.sha256(b"t2c-cache-v2")
    base_dir = Path(__file__).resolve().parent
    for fname in ("_runner.py", "machining_cad.py"):
        fp = base_dir / fname
        if fp.is_file():
            try:
                h.update(fp.read_bytes())
            except OSError:
                pass
    return h.hexdigest()[:12]


_KERNEL_CACHE_VERSION = _compute_kernel_cache_version()


def _compute_build_key(code: str, params: dict[str, Any] | None, part_name: str) -> str:
    canonical = json.dumps(
        {
            "kernel_version": _KERNEL_CACHE_VERSION,
            "code": code,
            "params": params or {},
            "part_name": part_name,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def _try_restore_cache(build_key: str, output_dir: Path) -> dict[str, Any] | None:
    cdir = _CACHE_DIR / build_key
    meta_file = cdir / "result.json"
    if not meta_file.is_file() or not (cdir / "model.step").is_file():
        return None
    with _CACHE_LOCK:
        if not meta_file.is_file():
            return None
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
            for fname in ("model.step", "model.stl", "model.brep", "mesh.json"):
                src = cdir / fname
                if src.is_file():
                    shutil.copy2(src, output_dir / fname)
            # 缓存恢复时一并清除所有衍生文件（含四视图审图 PNG 及归属标记），杜绝切换构建后复用旧图
            (output_dir / "model.dxf").unlink(missing_ok=True)
            (output_dir / "drawing.svg").unlink(missing_ok=True)
            (output_dir / "inspection_4view.png").unlink(missing_ok=True)
            (output_dir / ".inspection_4view.key").unlink(missing_ok=True)
            meta_file.touch()
            return json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            return None


def _store_cache(build_key: str, output_dir: Path, result_data: dict[str, Any]) -> None:
    cdir = _CACHE_DIR / build_key
    with _CACHE_LOCK:
        try:
            cdir.mkdir(parents=True, exist_ok=True)
            for fname in ("model.step", "model.stl", "model.brep", "mesh.json"):
                src = output_dir / fname
                if src.is_file():
                    shutil.copy2(src, cdir / fname)
            (cdir / "result.json").write_text(json.dumps(result_data, ensure_ascii=False), encoding="utf-8")
            # LRU 淘汰超出上限的缓存条目
            entries = [d for d in _CACHE_DIR.iterdir() if d.is_dir() and (d / "result.json").is_file()]
            if len(entries) > _MAX_CACHE_ENTRIES:
                entries.sort(key=lambda d: (d / "result.json").stat().st_mtime)
                for old in entries[: len(entries) - _MAX_CACHE_ENTRIES]:
                    shutil.rmtree(old, ignore_errors=True)
        except Exception:
            pass


def execute_cad_script(
    code: str,
    output_dir: Path,
    params: dict[str, Any] | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    include_dxf: bool = False,
    part_name: str = "MachiningPart",
    render_inspection_png: bool = False,
    use_cache: bool = True,
    preview_only: bool = False,
) -> SandboxResult:
    """在常驻预热沙箱中执行 build123d 建模代码（支持 SHA-256 指纹缓存与预览/精算分离）。"""
    started = time.perf_counter()

    ast_err = validate_code_ast(code)
    if ast_err:
        return SandboxResult(
            ok=False,
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
            error=ast_err,
            traceback=ast_err,
        )

    build_key = _compute_build_key(code, params, part_name)
    if use_cache and not include_dxf and not render_inspection_png:
        cached = _try_restore_cache(build_key, output_dir)
        if cached is not None:
            mesh_path = output_dir / "mesh.json"
            mesh_data = json.loads(mesh_path.read_text(encoding="utf-8")) if mesh_path.is_file() else None
            return SandboxResult(
                ok=True,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                params_schema=list(cached.get("params_schema") or []),
                resolved_params=dict(cached.get("resolved_params") or {}),
                metrics=dict(cached.get("metrics") or {}),
                exports=dict(cached.get("exports") or {}),
                mesh=mesh_data,
                cache_hit=True,
                build_key=build_key,
            )

    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="t2c_run_") as tmp_str:
        tmp_dir = Path(tmp_str)
        req_path = tmp_dir / "request.json"
        res_path = tmp_dir / "result.json"
        req_path.write_text(
            json.dumps(
                {
                    "action": "build",
                    "code": code,
                    "params": params or {},
                    "output_dir": str(output_dir.resolve()),
                    "include_dxf": include_dxf,
                    "part_name": part_name,
                    "render_inspection_png": render_inspection_png,
                    "preview_only": preview_only,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        ok_ipc, ipc_err = _WARM_WORKER.run_job(req_path, res_path, timeout_seconds=timeout_seconds)
        elapsed = (time.perf_counter() - started) * 1000.0
        if not ok_ipc:
            return SandboxResult(ok=False, elapsed_ms=elapsed, error=ipc_err, traceback=ipc_err, build_key=build_key)

        if not res_path.is_file():
            return SandboxResult(ok=False, elapsed_ms=elapsed, error="建模子进程未产出结果文件", build_key=build_key)

        data = json.loads(res_path.read_text(encoding="utf-8"))
        if not data.get("ok"):
            return SandboxResult(
                ok=False,
                elapsed_ms=elapsed,
                error=str(data.get("error") or "建模执行失败"),
                traceback=str(data.get("traceback") or ""),
                build_key=build_key,
            )

        if use_cache and not preview_only:
            _store_cache(build_key, output_dir, data)

        mesh_path = output_dir / "mesh.json"
        mesh_data = json.loads(mesh_path.read_text(encoding="utf-8")) if mesh_path.is_file() else None
        return SandboxResult(
            ok=True,
            elapsed_ms=elapsed,
            params_schema=list(data.get("params_schema") or []),
            resolved_params=dict(data.get("resolved_params") or {}),
            metrics=dict(data.get("metrics") or {}),
            exports=dict(data.get("exports") or {}),
            mesh=mesh_data,
            cache_hit=False,
            build_key=build_key,
        )


def export_dxf_on_demand(
    code: str,
    output_dir: Path,
    params: dict[str, Any] | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> Path:
    """按需生成俯视 DXF（首次点击下载时计算并缓存，避免拖慢日常滑块调参）。"""
    dxf_path = output_dir / "model.dxf"
    if dxf_path.is_file() and dxf_path.stat().st_size > 0:
        return dxf_path

    with tempfile.TemporaryDirectory(prefix="t2c_dxf_") as tmp_str:
        tmp_dir = Path(tmp_str)
        req_path = tmp_dir / "request.json"
        res_path = tmp_dir / "result.json"
        req_path.write_text(
            json.dumps(
                {
                    "action": "export_dxf",
                    "code": code,
                    "params": params or {},
                    "output_dir": str(output_dir.resolve()),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        ok_ipc, ipc_err = _WARM_WORKER.run_job(req_path, res_path, timeout_seconds=timeout_seconds)
        if not ok_ipc or not dxf_path.is_file():
            raise RuntimeError(ipc_err or "DXF 投影导出失败")
    return dxf_path


def export_drawing_svg_on_demand(
    code: str,
    output_dir: Path,
    params: dict[str, Any] | None = None,
    title: str = "参数化零件工程图",
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> Path:
    """按需生成带主/俯/左/等轴测四视图与 GB/T 标题栏的 SVG 工程图并缓存。"""
    svg_path = output_dir / "drawing.svg"
    if svg_path.is_file() and svg_path.stat().st_size > 0:
        return svg_path

    with tempfile.TemporaryDirectory(prefix="t2c_svg_") as tmp_str:
        tmp_dir = Path(tmp_str)
        req_path = tmp_dir / "request.json"
        res_path = tmp_dir / "result.json"
        req_path.write_text(
            json.dumps(
                {
                    "action": "export_drawing_svg",
                    "code": code,
                    "params": params or {},
                    "title": title,
                    "output_dir": str(output_dir.resolve()),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        ok_ipc, ipc_err = _WARM_WORKER.run_job(req_path, res_path, timeout_seconds=timeout_seconds)
        if not ok_ipc or not svg_path.is_file():
            raise RuntimeError(ipc_err or "四视图工程图生成失败")
    return svg_path


def render_inspection_png_on_demand(
    code: str,
    output_dir: Path,
    params: dict[str, Any] | None = None,
    part_name: str = "MachiningPart",
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> Path:
    """按需无头渲染四视图工程审图 PNG（主/左/俯/等轴测 + 外包尺寸标注）供 VLM 视觉验收。"""
    png_path = output_dir / "inspection_4view.png"
    if png_path.is_file() and png_path.stat().st_size > 0:
        return png_path

    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="t2c_png_") as tmp_str:
        tmp_dir = Path(tmp_str)
        req_path = tmp_dir / "request.json"
        res_path = tmp_dir / "result.json"
        req_path.write_text(
            json.dumps(
                {
                    "action": "render_inspection_png",
                    "code": code,
                    "params": params or {},
                    "part_name": part_name,
                    "output_dir": str(output_dir.resolve()),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        ok_ipc, ipc_err = _WARM_WORKER.run_job(req_path, res_path, timeout_seconds=timeout_seconds)
        if not ok_ipc or not png_path.is_file():
            raise RuntimeError(ipc_err or "四视图审图 PNG 渲染失败")
    return png_path
