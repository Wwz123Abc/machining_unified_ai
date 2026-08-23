"""就绪探活的命令行入口（工业化计划 O2）。

检查逻辑在 ``machining_unified/observability/health.py``——那里同时服务于
这个 CLI 脚本和 O5 服务壳的 ``GET /healthz``，两个入口共用一份判断逻辑。

本脚本只读检查，不修改任何文件，退出码 0 = 就绪、非 0 = 未就绪，
同时打印一行 JSON 摘要，方便被容器编排（Docker HEALTHCHECK、k8s 的
``exec`` 探针）或外部监控直接消费。

用法::

    python scripts/health_check.py
    echo $?   # 0 = healthy
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.observability.health import check  # noqa: E402


def main() -> int:
    result = check()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["healthy"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
