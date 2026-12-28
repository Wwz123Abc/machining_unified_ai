"""O5 服务壳的启动入口。

与 Streamlit（``streamlit run app.py``）是两个独立进程，可以同时跑在不同
端口，共用同一份只读数据（CAD 目录、两套 Chroma 库）。

**默认单 worker 满足不了"10 并发文字查询 p95<3s"这条验收标准**——实测单
进程下检索链路（BM25 打分、知识图谱遍历）大量是纯 Python 计算，受 GIL
限制，10 个并发请求基本互相排队，p95 实测 4.76s。改用多 worker 进程
（每个进程独立 GIL，真正并行）后，4 worker 实测 p95 降到 2.2~2.4s，
稳定通过验收。生产部署必须显式传 ``--workers``，不能依赖默认值。

**多 worker 模式必须调大 ``timeout_worker_healthcheck``，否则大 STEP 文件会
把 worker 无辜杀掉**（2026-09-14 实测复现的真实故障，不是预防性调整）：
uvicorn 的多 worker 监督进程每隔一小段时间给每个 worker 发一次心跳 ping，
默认 5 秒收不到回应就判定该 worker"卡死"并直接 `TerminateProcess`。上传
一个几十 MB 的大装配 STEP 文件时，OCP 的 STEP 解析/网格化是一段几十秒到
上百秒的纯 C++ 阻塞调用，其间 GIL 被长时间占用，worker 里负责应答心跳的
后台线程根本没有机会被调度——不是这个请求真的卡死了，是监督进程等不及
就把它杀了（现象：uvicorn 日志显示 "Child process died"，客户端看到连接被
强制关闭，STEP 检索/3D 预览"跑到一半没了"）。单 worker 模式没有这层监督
机制，从未复现过这个问题，这也是当初没在验收测试里发现它的原因——回归
测试跑的都是几十 KB 的小文件，几秒内就能完成，从未触发过 5 秒的心跳窗口。
300 秒覆盖了实测最大装配文件（97MB，完整检索约 97s）后仍留出充分余量，
真正卡死的 worker 仍会在这个上限后被正常回收，不是关掉这层保护。

用法::

    python scripts/run_api.py                       # 默认 127.0.0.1:8010，单 worker（仅供本地调试）
    python scripts/run_api.py --workers 4 --port 8080
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="启动检索服务的 HTTP 接口")
    parser.add_argument("--host", default="127.0.0.1")
    # 不用 8000：本机 Docker Desktop 的 com.docker.backend.exe 常驻占用这个端口。
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--workers", type=int, default=1, help="生产部署建议 >=4，见模块说明的并发实测数据")
    args = parser.parse_args()

    uvicorn.run(
        "machining_unified.api.service:app",
        host=args.host,
        port=args.port,
        workers=args.workers,
        log_level="info",
        # 见模块说明：默认 5 秒的 worker 心跳超时会把正在处理大 STEP 文件的
        # worker 误判为卡死并杀掉，单 worker（args.workers=1）没有这层监督
        # 机制，传了也无意义但不影响行为。
        timeout_worker_healthcheck=300,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
