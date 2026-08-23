"""进程内指标采集与告警阈值评估回归（工业化计划 O1）。

覆盖范围：延迟百分位计算、失败率统计、缓存命中率统计、告警阈值判断、
磁盘快照导出与 scripts/metrics_snapshot.py 的读取路径。不覆盖"告警投递"——
这个环境没有真实的告警目的地，见 metrics.py 模块顶部的范围说明。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import machining_unified.observability.metrics as metrics  # noqa: E402
from machining_unified.config.paths import METRICS_SNAPSHOT_PATH  # noqa: E402

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def _reset_state() -> None:
    metrics._latency_samples.clear()
    metrics._success_counts.clear()
    metrics._failure_counts.clear()
    metrics._cache_hits.clear()
    metrics._cache_misses.clear()


def test_latency_and_failure_tracking() -> None:
    print("\n== 1. 延迟百分位与失败率统计 ==")
    _reset_state()
    for value in [1.0, 1.0, 1.0, 1.0, 5.0]:  # 5 个样本，p95 应该落在最大值附近
        metrics.record_query("STEP 模型", value, success=True)
    metrics.record_query("STEP 模型", 0.0, success=False)

    snap = metrics.snapshot()
    stats = snap["latency"]["STEP 模型"]
    check("样本数正确（只计成功的）", stats["sample_count"] == 5, str(stats))
    check("p50 合理", stats["p50_seconds"] == 1.0, str(stats["p50_seconds"]))
    check("p95 捕捉到长尾", stats["p95_seconds"] == 5.0, str(stats["p95_seconds"]))

    failure_stats = snap["failure_rate"]["STEP 模型"]
    check("成功/失败计数正确", failure_stats == {"success": 5, "failure": 1, "rate": round(1 / 6, 4)}, str(failure_stats))


def test_latency_window_is_bounded() -> None:
    print("\n== 2. 环形缓冲有界，不无限增长 ==")
    _reset_state()
    for _ in range(metrics._LATENCY_WINDOW + 50):
        metrics.record_query("文字描述", 0.1, success=True)
    snap = metrics.snapshot()
    check(
        f"样本数不超过窗口 {metrics._LATENCY_WINDOW}",
        snap["latency"]["文字描述"]["sample_count"] == metrics._LATENCY_WINDOW,
        str(snap["latency"]["文字描述"]["sample_count"]),
    )


def test_cache_hit_rate() -> None:
    print("\n== 3. 缓存命中率统计 ==")
    _reset_state()
    for hit in [True, True, True, False]:
        metrics.record_cache_event("knowledge_graph", hit=hit)
    snap = metrics.snapshot()
    stats = snap["cache_hit_rate"]["knowledge_graph"]
    check("命中率计算正确", stats == {"hits": 3, "misses": 1, "rate": 0.75}, str(stats))


def test_alert_evaluation() -> None:
    print("\n== 4. 告警阈值判断（纯逻辑，不投递）==")
    _reset_state()
    for _ in range(10):
        metrics.record_query("零件图片", 4.0, success=True)  # 全部超过 3s 阈值
    for _ in range(3):
        metrics.record_query("零件图片", 0.1, success=False)  # 拉高失败率

    snap = metrics.snapshot()
    alerts = metrics.evaluate_alerts(snap, latency_p95_threshold_seconds=3.0, failure_rate_threshold=0.2)
    check("延迟超阈值触发告警", any("延迟" in a and "零件图片" in a for a in alerts), str(alerts))
    check("失败率超阈值触发告警", any("失败率" in a and "零件图片" in a for a in alerts), str(alerts))

    _reset_state()
    metrics.record_query("STEP 模型", 0.5, success=True)
    healthy_alerts = metrics.evaluate_alerts(metrics.snapshot())
    check("正常状态不触发告警", healthy_alerts == [], str(healthy_alerts))

    print("\n== 4b. 冷启动首查假阳性防护：单个慢样本不该触发延迟告警 ==")
    _reset_state()
    metrics.record_query("文字描述", 12.29, success=True)  # 冷启动首查含 BGE/CLIP 加载耗时
    cold_start_alerts = metrics.evaluate_alerts(metrics.snapshot())
    check(
        "样本数不足 min_latency_samples 时不触发延迟告警",
        not any("延迟" in a for a in cold_start_alerts),
        str(cold_start_alerts),
    )
    # 样本数够了之后，同样的慢延迟应该正常触发——门槛不能变成"永久静音"。
    _reset_state()
    for _ in range(10):
        metrics.record_query("文字描述", 12.29, success=True)
    warmed_up_alerts = metrics.evaluate_alerts(metrics.snapshot())
    check(
        "样本数达标后同样的慢延迟正常触发告警",
        any("延迟" in a and "文字描述" in a for a in warmed_up_alerts),
        str(warmed_up_alerts),
    )


def test_disk_snapshot_export_and_cli_read() -> None:
    print("\n== 5. 磁盘快照导出 + scripts/metrics_snapshot.py 能读回 ==")
    _reset_state()
    metrics.record_query("STEP 模型", 1.23, success=True)  # record_query 内部会顺带导出快照

    check("快照文件已生成", METRICS_SNAPSHOT_PATH.is_file())
    payload = json.loads(METRICS_SNAPSHOT_PATH.read_text(encoding="utf-8"))
    check("快照包含 generated_at", "generated_at" in payload)
    check("快照包含刚记录的样本", payload["latency"]["STEP 模型"]["sample_count"] == 1, str(payload["latency"]))

    # 中文 Windows 下子进程默认按系统 ANSI 代码页（GBK）编码 stdout，
    # 而这份输出含中文查询模式名；父进程按 UTF-8 解码会直接抛
    # UnicodeDecodeError（已用真实子进程复现确认，不是理论风险）。
    # 必须同时做两件事：逼子进程用 UTF-8 写 stdout（PYTHONIOENCODING），
    # 父进程才能按 UTF-8 正确解码回来——只设一边解决不了问题。
    child_env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "metrics_snapshot.py")],
        capture_output=True, text=True, encoding="utf-8", env=child_env, timeout=30,
    )
    check("CLI 脚本正常退出（无告警时返回 0）", result.returncode == 0, f"stdout: {result.stdout[:200]}")
    check("CLI 输出包含指标 JSON", "latency" in result.stdout, result.stdout[:200])


def main() -> int:
    test_latency_and_failure_tracking()
    test_latency_window_is_bounded()
    test_cache_hit_rate()
    test_alert_evaluation()
    test_disk_snapshot_export_and_cli_read()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("指标采集与告警评估回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
