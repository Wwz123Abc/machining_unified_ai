"""读取查询指标快照、按阈值评估告警，并投递到 Webhook（工业化计划 O1）。

**范围边界**：指标只存在于运行中的 Streamlit/O5 进程内存里；本脚本是另一个
进程，只能读 `observability/metrics.write_snapshot_to_disk()` 落盘的最新
快照，不是实时查询。没有查询发生过（进程刚启动、或从未跑过一次检索），
快照文件不存在，属于正常状态，不是故障。

告警投递读环境变量 ``ALERT_WEBHOOK_URL``（Slack 兼容的传入 Webhook，见
``observability/alert_delivery.py``）。没配置这个变量时只打印判断结果、
不发任何请求——这是刻意的降级行为，不是漏做。建议接入定时任务（cron/
计划任务）周期性运行本脚本，而不是常驻轮询。

用法::

    python scripts/metrics_snapshot.py
    python scripts/metrics_snapshot.py --latency-threshold 2.0 --failure-threshold 0.1
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.config.paths import METRICS_SNAPSHOT_PATH  # noqa: E402
from machining_unified.observability.alert_delivery import deliver_alerts  # noqa: E402
from machining_unified.observability.metrics import evaluate_alerts  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="读取查询指标快照、评估告警阈值并按需投递")
    parser.add_argument("--latency-threshold", type=float, default=3.0, help="p95 延迟告警阈值（秒）")
    parser.add_argument("--failure-threshold", type=float, default=0.2, help="失败率告警阈值（0~1）")
    args = parser.parse_args()

    if not METRICS_SNAPSHOT_PATH.is_file():
        print("尚无指标快照——运行中的应用还没处理过一次查询，这是正常状态，不是故障。")
        return 0

    metrics = json.loads(METRICS_SNAPSHOT_PATH.read_text(encoding="utf-8"))
    print(json.dumps(metrics, ensure_ascii=False, indent=2))

    alerts = evaluate_alerts(
        metrics,
        latency_p95_threshold_seconds=args.latency_threshold,
        failure_rate_threshold=args.failure_threshold,
    )
    if not alerts:
        print("\n无告警。")
        return 0

    print("\n告警：")
    for alert in alerts:
        print(f"- {alert}")

    result = deliver_alerts(alerts)
    if result == "delivered":
        print("\n已投递到 ALERT_WEBHOOK_URL。")
    elif result == "skipped_no_destination":
        print("\n未配置 ALERT_WEBHOOK_URL，跳过投递（只打印，不算故障）。")
    elif result == "failed":
        print("\n投递失败，见日志（网络/对端问题，不影响本次判断结果本身）。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
