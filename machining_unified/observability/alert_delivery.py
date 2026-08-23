"""告警投递（工业化计划 O1 的最后一块）。

之前 O1 一直卡在"没有真实告警投递目的地"——``evaluate_alerts()`` 只返回
判断结果，没有地方发出去，写了等于没写。这里补上投递本身：把告警文本
POST 到一个可配置的 webhook（Slack/Teams/企业微信群机器人等大多数
"传入 Webhook" 场景都是同一个模式：POST 一个 JSON body，``text`` 字段放
消息内容）。

**配置方式与 DEEPSEEK_API_KEY 同一个模式**：环境变量
``ALERT_WEBHOOK_URL`` 未设置时，``deliver_alerts()`` 直接返回
``"skipped_no_destination"``，不报错、不阻塞——没有告警目的地是本项目
当前的真实状态，不该假装它存在。配置了但网络不通/对端超时/返回非 2xx，
同样不能让调用方（``scripts/metrics_snapshot.py`` 或未来的定时任务）崩掉，
只记录失败原因。

Slack 的 Incoming Webhook 只接受 ``{"text": "..."}`` 这个最小 JSON 形状，
企业微信/钉钉/Teams 的机器人 webhook 各自要求略有不同的字段名——这里只按
Slack 的最小公分母发送，多数"传入 Webhook"服务能直接识别 ``text`` 字段；
如果目标平台需要更复杂的消息卡片格式，在这个函数基础上按需扩展 payload，
不必重新设计投递机制本身。
"""

from __future__ import annotations

import logging
import os
from typing import Literal

import httpx

logger = logging.getLogger(__name__)

DeliveryResult = Literal["delivered", "failed", "skipped_no_destination", "skipped_no_alerts"]

_TIMEOUT_SECONDS = 10.0


def deliver_alerts(alerts: list[str], webhook_url: str | None = None) -> DeliveryResult:
    """把告警文本 POST 到 webhook_url（未传时读 ALERT_WEBHOOK_URL 环境变量）。

    没有告警时不发任何请求——投递目的地大多是团队共享的通知渠道，
    没有异常时不该产生噪音消息。
    """

    if not alerts:
        return "skipped_no_alerts"

    target = webhook_url if webhook_url is not None else os.getenv("ALERT_WEBHOOK_URL")
    if not target:
        return "skipped_no_destination"

    message = "工艺智核检索服务告警：\n" + "\n".join(f"- {alert}" for alert in alerts)
    try:
        response = httpx.post(target, json={"text": message}, timeout=_TIMEOUT_SECONDS)
        response.raise_for_status()
    except (httpx.HTTPError, OSError) as error:
        # 网络故障、对端超时、非 2xx 状态码都归到这里：投递失败不能让调用方
        # 崩溃，这条判断和 DeepSeek 说明生成失败时的降级是同一个原则。
        logger.warning("告警投递失败", extra={"webhook_configured": True, "error": str(error)}, exc_info=True)
        return "failed"
    return "delivered"
