"""就绪探活的核心检查逻辑（工业化计划 O2）。

放在 ``machining_unified/`` 而不是 ``scripts/``，是因为这份逻辑现在有两个
调用方：``scripts/health_check.py``（编排层 exec 探针消费）和
``machining_unified/api/service.py`` 的 ``GET /healthz``（O5 服务壳提供的
HTTP 探针）。两个入口必须共用同一份判断逻辑，不能各写一份——那样迟早会
出现"脚本说健康、接口说不健康"的分裂。

Streamlit 本身没有暴露"目录+两库+缓存均可读"这个应用级就绪状态的检查——
`/healthz`/`/_stcore/health` 只回答"进程活着"（存活探针），不回答
"应用能不能真的检索"（就绪探针）。这里做的是后者。
"""

from __future__ import annotations

import json
import time
from typing import Any

import chromadb

from machining_unified.config.paths import CAD_CATALOG_PATH, KNOWLEDGE_GRAPH_CACHE_PATH
from machining_unified.storage.database_registry import VECTOR_STORES

RESPONSE_BUDGET_SECONDS = 5.0


def check() -> dict[str, Any]:
    """只读检查，不修改任何文件。返回结构含 healthy 布尔值与逐项细节。"""

    started = time.perf_counter()
    checks: dict[str, Any] = {}
    healthy = True

    try:
        catalog_count = len(json.loads(CAD_CATALOG_PATH.read_text(encoding="utf-8")))
        checks["catalog"] = {"ok": catalog_count > 0, "count": catalog_count}
        if catalog_count == 0:
            healthy = False
    except (OSError, json.JSONDecodeError) as error:
        checks["catalog"] = {"ok": False, "error": str(error)}
        healthy = False
        catalog_count = None

    for spec in VECTOR_STORES:
        try:
            client = chromadb.PersistentClient(path=str(spec.directory))
            count = client.get_collection(spec.collection).count()
            ok = count > 0 and (catalog_count is None or count == catalog_count)
            checks[spec.key] = {"ok": ok, "count": count}
            if not ok:
                healthy = False
        except Exception as error:  # noqa: BLE001 - 探活需要报告任何打开失败原因，不收窄
            checks[spec.key] = {"ok": False, "error": str(error)}
            healthy = False

    # 知识图谱磁盘缓存是可选依赖：冷启动时不存在是正常状态（O6 的后台预热会补上），
    # 不计入 healthy 判定，只作为诊断信息暴露——运维想看的是"缓存有没有起来"，
    # 不该让它拖累整体就绪状态。
    checks["knowledge_graph_cache"] = {"exists": KNOWLEDGE_GRAPH_CACHE_PATH.is_file()}

    elapsed = time.perf_counter() - started
    within_budget = elapsed < RESPONSE_BUDGET_SECONDS
    if not within_budget:
        healthy = False

    return {
        "healthy": healthy,
        "elapsed_seconds": round(elapsed, 3),
        "within_budget": within_budget,
        "checks": checks,
    }
