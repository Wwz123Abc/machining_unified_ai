"""O5 服务壳的启动入口。

与 Streamlit（``streamlit run app.py``）是两个独立进程，可以同时跑在不同
端口，共用同一份只读数据（CAD 目录、两套 Chroma 库）。

**默认单 worker 满足不了"10 并发文字查询 p95<3s"这条验收标准**——实测单
进程下检索链路（BM25 打分、知识图谱遍历）大量是纯 Python 计算，受 GIL
限制，10 个并发请求基本互相排队，p95 实测 4.76s。改用多 worker 进程
（每个进程独立 GIL，真正并行）后，4 worker 实测 p95 降到 2.2~2.4s，
稳定通过验收。生产部署必须显式传 ``--workers``，不能依赖默认值。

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
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
