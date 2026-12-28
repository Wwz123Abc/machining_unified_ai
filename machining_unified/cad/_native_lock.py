"""OCCT/VTK 原生几何调用的进程内互斥锁。

**真实故障，不是预防性加锁**：2026-09-14 实测复现——FastAPI 的同步路由在
Starlette 线程池里跑，一个 worker 进程可能同时在不同线程上执行多个几何调用
（比如有人正在浏览零件库触发缩略图/网格渲染，同时另一个请求在解析大装配
STEP 文件）。OCP（OCCT 绑定）和 VTK 的离屏渲染管线都不是为多线程并发调用
设计的，两个原生调用在同一进程内并发执行会直接让整个 worker 进程崩溃
（uvicorn 日志显示 "Child process died"，不是可捕获的 Python 异常，
``try/except Exception`` 拦不住）。隔离测试证实：单 worker、零并发流量下，
同一份会崩溃的大文件请求能正常完成。

用一把全局锁把所有原生几何调用（OCP 的 STEP 解析/网格化、VTK 的离屏渲染）
串行化，是这个问题在"不改动多 worker 部署方式"前提下唯一正确的修法——
锁范围必须覆盖 ``cad/extraction.py`` 的 OCP 调用与 ``cad/visual.py`` 的
OCP 网格化 + VTK 渲染，两个模块共用同一把锁，缺一个都会留下可以并发的窗口。
"""

from __future__ import annotations

import threading

NATIVE_GEOMETRY_LOCK = threading.Lock()

__all__ = ["NATIVE_GEOMETRY_LOCK"]
