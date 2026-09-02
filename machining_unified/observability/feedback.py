"""检索结果反馈闭环（数据补齐与试运行实施方案 D5）：把"这条不对"落成可回溯的
记录，不做审批/统计面板——D6 试运行阶段人工翻一遍即可，面板是否需要等真实
反馈量出来再定，本模块不预先投入。

**格式选择**：JSON Lines（每行一条独立 JSON），不是"整份数组读-改-写"。
O5 服务壳是多 worker 部署（见 metrics.py 对多进程限制的同类说明），
读-改-写整份数组在并发写入下会互相覆盖后写者的记录；单行 append 是本地
文件系统上的最小粒度操作，不需要引入跨进程锁，足够应付反馈这种低频写入。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from machining_unified.config.paths import FEEDBACK_PATH

logger = logging.getLogger(__name__)


def record_feedback(*, part_id: str, query: str, result_snapshot: dict[str, Any], reason: str) -> None:
    """追加一条"这条不对"记录。"""

    FEEDBACK_PATH.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "part_id": part_id,
        "query": query,
        "result_snapshot": result_snapshot,
        "reason": reason,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    with FEEDBACK_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def load_feedback() -> list[dict[str, Any]]:
    """读取全部反馈记录，供 D6 试运行阶段人工翻阅使用。"""

    if not FEEDBACK_PATH.is_file():
        return []
    records: list[dict[str, Any]] = []
    for line in FEEDBACK_PATH.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped:
            records.append(json.loads(stripped))
    return records


__all__ = ["record_feedback", "load_feedback"]
