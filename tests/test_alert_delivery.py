"""告警投递回归（工业化计划 O1 的最后一块）。

不满足于 mock httpx——起一个真实的本地 HTTP 服务器接收 POST，证明
``deliver_alerts()`` 真的会发出网络请求、真实内容能被对端收到，而不是
"看起来像会发"。同时覆盖三种降级路径：没有告警不发请求、没配置目的地
跳过、对端不可达时不崩溃。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_alert_delivery.py

退出码 0 表示通过。
"""

from __future__ import annotations

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.observability.alert_delivery import deliver_alerts  # noqa: E402

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


class _CapturingHandler(BaseHTTPRequestHandler):
    received: list[dict] = []

    def do_POST(self) -> None:  # noqa: N802 - http.server 的方法名约定
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        _CapturingHandler.received.append(json.loads(body))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args) -> None:  # 静默默认的访问日志，测试输出不需要它
        pass


def test_no_alerts_sends_nothing() -> None:
    print("\n== 1. 没有告警时不发任何请求 ==")
    _CapturingHandler.received = []
    server = HTTPServer(("127.0.0.1", 0), _CapturingHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = deliver_alerts([], webhook_url=f"http://127.0.0.1:{port}/webhook")
        check("返回 skipped_no_alerts", result == "skipped_no_alerts", result)
        check("没有请求被发出", len(_CapturingHandler.received) == 0, str(_CapturingHandler.received))
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_no_destination_configured_skips() -> None:
    print("\n== 2. 未配置 webhook_url 时跳过（不是报错）==")
    # 显式清掉环境变量，不依赖"这台机器恰好没配置"——否则测试结果取决于
    # 运行环境的偶然状态，而不是代码本身的行为。
    original = os.environ.pop("ALERT_WEBHOOK_URL", None)
    try:
        result = deliver_alerts(["[延迟] 文字描述 的 p95 延迟 4.00s 超过阈值 3.0s"], webhook_url=None)
        check("返回 skipped_no_destination", result == "skipped_no_destination", result)
    finally:
        if original is not None:
            os.environ["ALERT_WEBHOOK_URL"] = original


def test_real_delivery_to_local_server() -> None:
    """核心验证：不是 mock，是真的起一个 HTTP 服务器接收内容。"""
    print("\n== 3. 真实投递：本地 HTTP 服务器实际收到告警内容 ==")
    _CapturingHandler.received = []
    server = HTTPServer(("127.0.0.1", 0), _CapturingHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        alerts = [
            "[延迟] 零件图片 的 p95 延迟 4.00s 超过阈值 3.0s（样本数 10）",
            "[失败率] 零件图片 失败率 23.1% 超过阈值 20%（成功 10 / 失败 3）",
        ]
        result = deliver_alerts(alerts, webhook_url=f"http://127.0.0.1:{port}/webhook")
        check("返回 delivered", result == "delivered", result)
        check("服务器确实收到了 1 次 POST", len(_CapturingHandler.received) == 1, str(len(_CapturingHandler.received)))
        if _CapturingHandler.received:
            payload = _CapturingHandler.received[0]
            check("payload 含 text 字段（Slack Incoming Webhook 最小形状）", "text" in payload, str(payload))
            check("两条告警内容都真的传到了对端", all(alert in payload.get("text", "") for alert in alerts), payload.get("text", ""))
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_unreachable_destination_fails_gracefully() -> None:
    print("\n== 4. 故障注入：对端不可达时不崩溃，返回 failed ==")
    # 127.0.0.1 上一个没有监听的端口，构造连接被拒绝的真实网络故障。
    result = deliver_alerts(["[延迟] STEP 模型 的 p95 延迟 5.00s 超过阈值 3.0s"], webhook_url="http://127.0.0.1:1/webhook")
    check("返回 failed（不抛异常）", result == "failed", result)


def main() -> int:
    test_no_alerts_sends_nothing()
    test_no_destination_configured_skips()
    test_real_delivery_to_local_server()
    test_unreachable_destination_fails_gracefully()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("告警投递回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
