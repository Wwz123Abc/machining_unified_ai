"""Text-to-CAD 企业级审计日志、指标统计与令牌桶限流（Enterprise Observability & Governance）。

遵循项目既有 JSONL 只追加模式（与 observability/feedback.py 一致）：
- 每次建模生成、调参重算、归档入库均追加一条结构化记录到 ``TEXT_TO_CAD_AUDIT_PATH``；
- 统计核心运营指标：总生成次数、一次编译成功率、自愈后总成功率、各模型耗时与 Token 消耗、热核平均编译耗时；
- 提供内存级轻量滑动窗口限流器，防止高成本 LLM 接口被单点刷爆。
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from machining_unified.config.paths import RUNTIME_DIR

logger = logging.getLogger(__name__)

TEXT_TO_CAD_AUDIT_PATH = RUNTIME_DIR / "text_to_cad_audit.jsonl"
_WRITE_LOCK = threading.Lock()


class SlidingWindowRateLimiter:
    """线程安全的滑动窗口限流器（用于保护高成本 LLM 生成端点）。"""

    def __init__(self, max_requests: int = 20, window_seconds: float = 60.0) -> None:
        self._max = max_requests
        self._window = window_seconds
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str) -> tuple[bool, float]:
        """返回 (是否放行, 若被限流需等待的秒数)。"""
        now = time.monotonic()
        with self._lock:
            cutoff = now - self._window
            # 定期淘汰已过期空键，防止长期运行或伪造 IP 头导致内存持续增长
            if len(self._hits) > 256:
                stale = [k for k, dq in self._hits.items() if not dq or dq[-1] < cutoff]
                for k in stale:
                    self._hits.pop(k, None)
            q = self._hits.setdefault(key, deque())
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self._max:
                retry_after = max(1.0, self._window - (now - q[0]))
                return False, round(retry_after, 1)
            q.append(now)
            return True, 0.0


# 默认每分钟允许 20 次 LLM 生成请求（按客户端 IP 维度）
GENERATE_RATE_LIMITER = SlidingWindowRateLimiter(max_requests=20, window_seconds=60.0)


def record_audit_event(
    event_type: str,
    *,
    session_id: str | None = None,
    model_id: str | None = None,
    ok: bool = True,
    attempts: int = 1,
    build_ms: float | None = None,
    llm_ms: float | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    dfm_score: int | None = None,
    error: str | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    """以只追加 JSONL 方式记录企业级审计与性能事件（失败只记日志，不阻断主流程）。"""
    entry: dict[str, Any] = {
        "ts": round(time.time(), 3),
        "event": event_type,
        "session_id": session_id,
        "model_id": model_id,
        "ok": ok,
        "attempts": attempts,
        "build_ms": round(build_ms, 1) if build_ms is not None else None,
        "llm_ms": round(llm_ms, 1) if llm_ms is not None else None,
        "prompt_tokens": int(prompt_tokens or 0),
        "completion_tokens": int(completion_tokens or 0),
        "dfm_score": dfm_score,
        "error": error[:300] if error else None,
    }
    if extra:
        entry["extra"] = extra

    try:
        TEXT_TO_CAD_AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        with _WRITE_LOCK:
            with TEXT_TO_CAD_AUDIT_PATH.open("a", encoding="utf-8") as fh:
                fh.write(line)
    except OSError:
        logger.warning("写入 Text-to-CAD 审计日志失败", exc_info=True)


def summarize_metrics(window_days: int = 30) -> dict[str, Any]:
    """聚合近 N 天的建模质量、自愈率、性能耗时与 Token 消耗指标。"""
    cutoff = time.time() - window_days * 86400
    total_gen = 0
    first_shot_ok = 0
    healed_ok = 0
    gen_failed = 0
    total_rebuilds = 0
    total_archives = 0
    build_times: list[float] = []
    llm_times: list[float] = []
    prompt_tokens = 0
    completion_tokens = 0
    by_model: dict[str, dict[str, Any]] = {}

    if TEXT_TO_CAD_AUDIT_PATH.is_file():
        try:
            for raw in TEXT_TO_CAD_AUDIT_PATH.read_text(encoding="utf-8").splitlines():
                if not raw.strip():
                    continue
                try:
                    ev = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(ev, dict):
                    continue
                if float(ev.get("ts") or 0.0) < cutoff:
                    continue
                etype = ev.get("event")
                if etype == "generate":
                    total_gen += 1
                    mid = str(ev.get("model_id") or "unknown")
                    mstat = by_model.setdefault(mid, {"total": 0, "ok": 0, "first_shot": 0, "tokens": 0})
                    mstat["total"] += 1
                    tok = int(ev.get("prompt_tokens") or 0) + int(ev.get("completion_tokens") or 0)
                    prompt_tokens += int(ev.get("prompt_tokens") or 0)
                    completion_tokens += int(ev.get("completion_tokens") or 0)
                    mstat["tokens"] += tok
                    if ev.get("ok"):
                        mstat["ok"] += 1
                        if int(ev.get("attempts") or 1) == 1:
                            first_shot_ok += 1
                            mstat["first_shot"] += 1
                        else:
                            healed_ok += 1
                    else:
                        gen_failed += 1
                    if ev.get("llm_ms") is not None:
                        llm_times.append(float(ev["llm_ms"]))
                    if ev.get("build_ms") is not None:
                        build_times.append(float(ev["build_ms"]))
                elif etype in ("rebuild", "template"):
                    total_rebuilds += 1
                    if ev.get("build_ms") is not None:
                        build_times.append(float(ev["build_ms"]))
                elif etype == "archive":
                    total_archives += 1
        except Exception:
            logger.warning("解析 Text-to-CAD 审计日志失败", exc_info=True)

    total_ok = first_shot_ok + healed_ok
    return {
        "window_days": window_days,
        "generations": {
            "total": total_gen,
            "success": total_ok,
            "first_shot_success": first_shot_ok,
            "self_healed_success": healed_ok,
            "failed": gen_failed,
            "success_rate_pct": round(total_ok * 100.0 / total_gen, 1) if total_gen else None,
            "first_shot_rate_pct": round(first_shot_ok * 100.0 / total_gen, 1) if total_gen else None,
        },
        "rebuilds": total_rebuilds,
        "archives": total_archives,
        "latency_ms": {
            "avg_build_ms": round(sum(build_times) / len(build_times), 1) if build_times else None,
            "avg_llm_ms": round(sum(llm_times) / len(llm_times), 1) if llm_times else None,
        },
        "tokens": {
            "prompt": prompt_tokens,
            "completion": completion_tokens,
            "total": prompt_tokens + completion_tokens,
        },
        "by_model": by_model,
    }
