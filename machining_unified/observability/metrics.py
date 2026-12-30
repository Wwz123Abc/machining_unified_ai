"""进程内查询指标采集与告警阈值评估（工业化计划 O1）。

**范围边界，必须先读**：这里做的是"指标采集 + 告警判断逻辑"，不是完整的
O1——真正的"延迟 p95>3s 告警"需要两样这个环境里都没有的东西：
(1) 跨进程/跨重启持久化的时间序列存储（Prometheus 或等价物，这里只有
单进程内存），(2) 一个真实的告警投递目的地（Slack/邮件/PagerDuty，这里
一个都没接）。没有目的地，"告警"这个词就是一句空话——写一个函数返回
告警文本、却没有地方发出去，不能算完成。因此本模块只做到"指标可采集、
阈值判断可测试"，评估结果暴露给 ``scripts/metrics_snapshot.py`` 供人工或
脚本轮询消费；真正接 Prometheus/Alertmanager 是独立的后续工作，不在这次
范围内伪装成已完成。

采集的四类指标，对应 O1 要点：
- 查询延迟（按 STEP/文字/图片三种模式分别记录，有界环形缓冲，进程重启即清空）；
- 失败率（每种模式的成功/失败计数）；
- 缓存命中率（知识图谱磁盘缓存、图片检索网格磁盘缓存）；
- 索引陈旧天数（CAD 目录文件 mtime 距今）。
"""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from machining_unified.config.paths import CAD_CATALOG_PATH, METRICS_SNAPSHOT_PATH

logger = logging.getLogger(__name__)

# 每种查询模式保留最近 N 次延迟样本；这是"当前进程这一段时间的状况"，
# 不是长期时间序列——需要跨重启保留历史时改用 Prometheus 之类的外部存储，
# 不该在这个内存环形缓冲里硬撑。
_LATENCY_WINDOW = 200
_QUERY_MODES = ("STEP 模型", "文字描述", "零件图片")

_lock = threading.Lock()
_latency_samples: dict[str, deque[float]] = {mode: deque(maxlen=_LATENCY_WINDOW) for mode in _QUERY_MODES}
_success_counts: dict[str, int] = {mode: 0 for mode in _QUERY_MODES}
_failure_counts: dict[str, int] = {mode: 0 for mode in _QUERY_MODES}

# 缓存命中率：只做计数器，不做环形缓冲，因为命中率是长期比例而非瞬时延迟。
_cache_hits: dict[str, int] = {}
_cache_misses: dict[str, int] = {}


def record_query(mode: str, elapsed_seconds: float, success: bool) -> None:
    """在 app.py 的每条查询分支（成功/失败）调用一次。

    顺带把快照导出到磁盘——两件事分开调用容易在某个分支漏掉一次，
    导致磁盘快照和内存状态不同步；合在一起没有额外代价（写入是本地小文件）。
    """

    with _lock:
        if mode not in _latency_samples:
            _latency_samples[mode] = deque(maxlen=_LATENCY_WINDOW)
            _success_counts.setdefault(mode, 0)
            _failure_counts.setdefault(mode, 0)
        if success:
            _latency_samples[mode].append(elapsed_seconds)
            _success_counts[mode] += 1
        else:
            _failure_counts[mode] += 1
    write_snapshot_to_disk()


def record_cache_event(cache_name: str, hit: bool) -> None:
    """记录一次缓存命中/未命中（例如知识图谱磁盘缓存、图片检索网格缓存）。"""

    with _lock:
        if hit:
            _cache_hits[cache_name] = _cache_hits.get(cache_name, 0) + 1
        else:
            _cache_misses[cache_name] = _cache_misses.get(cache_name, 0) + 1


def _percentile(samples: list[float], pct: float) -> float | None:
    if not samples:
        return None
    ordered = sorted(samples)
    index = min(len(ordered) - 1, math.ceil(pct / 100 * len(ordered)) - 1)
    return ordered[max(0, index)]


def index_staleness_days() -> float | None:
    if not CAD_CATALOG_PATH.is_file():
        return None
    age_seconds = time.time() - CAD_CATALOG_PATH.stat().st_mtime
    return round(age_seconds / 86400, 2)


def snapshot() -> dict[str, Any]:
    """当前进程内的指标快照，只读，不清空计数器。"""

    with _lock:
        latency: dict[str, Any] = {}
        for mode, samples in _latency_samples.items():
            values = list(samples)
            latency[mode] = {
                "sample_count": len(values),
                "p50_seconds": _percentile(values, 50),
                "p95_seconds": _percentile(values, 95),
            }
        failure_rate: dict[str, Any] = {}
        for mode in set(_success_counts) | set(_failure_counts):
            success = _success_counts.get(mode, 0)
            failure = _failure_counts.get(mode, 0)
            total = success + failure
            failure_rate[mode] = {
                "success": success,
                "failure": failure,
                "rate": round(failure / total, 4) if total else None,
            }
        cache_hit_rate: dict[str, Any] = {}
        for name in set(_cache_hits) | set(_cache_misses):
            hits = _cache_hits.get(name, 0)
            misses = _cache_misses.get(name, 0)
            total = hits + misses
            cache_hit_rate[name] = {
                "hits": hits,
                "misses": misses,
                "rate": round(hits / total, 4) if total else None,
            }

    return {
        "latency": latency,
        "failure_rate": failure_rate,
        "cache_hit_rate": cache_hit_rate,
        "index_staleness_days": index_staleness_days(),
    }


def write_snapshot_to_disk() -> None:
    """把当前快照原子写到磁盘，供 scripts/metrics_snapshot.py 等外部进程读取。

    指标只在这个 Streamlit 进程的内存里，外部脚本是另一个进程，看不到；
    这一级磁盘导出是让指标"进程外可见"的唯一方式，在没有 O5 服务壳/
    Prometheus 之前是刻意的简化方案。写入失败不影响调用方的检索请求。
    """

    payload = snapshot()
    payload["generated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        METRICS_SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(suffix=".json", dir=METRICS_SNAPSHOT_PATH.parent)
        os.close(descriptor)
        temporary_path = Path(temporary)
        temporary_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary_path.replace(METRICS_SNAPSHOT_PATH)
    except OSError:
        try:
            temporary_path.unlink(missing_ok=True)
        except Exception:
            pass
        logger.warning("指标快照写入失败，本次不落盘", exc_info=True)


def evaluate_alerts(
    metrics: dict[str, Any],
    *,
    latency_p95_threshold_seconds: float = 3.0,
    failure_rate_threshold: float = 0.2,
    min_latency_samples: int = 10,
) -> list[str]:
    """按阈值把快照翻译成人类可读的告警文本。

    只是判断逻辑，不投递到任何地方——见模块顶部的范围说明。

    ``min_latency_samples``：每次冷启动后的第一次查询都会包含 BGE/CLIP
    权重加载耗时（实测能到 10+ 秒），样本数不足时这一个慢查询会直接把
    p95 顶穿阈值，产生"刚重启就告警"的假阳性。样本数低于这个门槛时不评估
    延迟告警，只评估失败率（失败率不受这个偏差影响，1 次失败就是 1 次失败）。
    """

    alerts: list[str] = []
    for mode, stats in metrics.get("latency", {}).items():
        p95 = stats.get("p95_seconds")
        sample_count = stats.get("sample_count", 0)
        if p95 is not None and sample_count >= min_latency_samples and p95 > latency_p95_threshold_seconds:
            alerts.append(
                f"[延迟] {mode} 的 p95 延迟 {p95:.2f}s 超过阈值 {latency_p95_threshold_seconds}s"
                f"（样本数 {sample_count}）"
            )
    for mode, stats in metrics.get("failure_rate", {}).items():
        rate = stats.get("rate")
        if rate is not None and rate > failure_rate_threshold:
            alerts.append(
                f"[失败率] {mode} 失败率 {rate:.1%} 超过阈值 {failure_rate_threshold:.0%}"
                f"（成功 {stats['success']} / 失败 {stats['failure']}）"
            )
    return alerts
