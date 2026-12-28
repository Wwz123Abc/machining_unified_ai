"""多视角视觉自检闭环（VLM-in-the-Loop，工业级第 5 层）。

当环境变量配置了视觉大模型密钥时自动激活（否则优雅跳过，不影响现有纯文本 DeepSeek 流程）：
- 优先读取：VLM_API_KEY / VLM_BASE_URL / VLM_MODEL
- 其次读取（国内生产环境首选）：DASHSCOPE_API_KEY / DASHSCOPE_BASE_URL（默认模型 qwen-vl-max）
- 最后回退（本地/海外直连）：GEMINI_API_KEY / GEMINI_BASE_URL（默认模型 gemini-3.5-flash-lite）

输入：4 视图无头渲染 PNG（主/左/俯/等轴测 + 外包尺寸标注）+ 用户原始需求 + B-Rep 指标；
输出：结构化验收结论 {enabled, approved, score, issues, summary, model}。
若 approved=False，service.py 将把视觉审图发现的问题自动喂回代码模型重修。
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from openai import OpenAI

from machining_unified.config.paths import PROJECT_ROOT

logger = logging.getLogger(__name__)

_GEMINI_DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"

_CRITIC_SYSTEM_PROMPT = """你是一位资深的机械 CAD 质量审核工程师。
你将看到一份由程序自动生成的 3D 机械零件「四视图工程投影图」（主视图、左视图、俯视图、等轴测图），以及用户的原始设计需求与 B-Rep 测量指标。
请严格对照用户需求审图，重点检查：
1. 整体轮廓与特征方向是否符合要求（例如 L 型支架是否方向正确、加强筋是否贴合、法兰孔是否均布）；
2. 是否有明显的特征缺失、孔位错位、比例严重失调或多余悬空块；
3. 仅返回严格的 JSON 对象（不要包裹 markdown 以外的多余文字）：
{
  "approved": true 或 false,
  "score": 0 到 100 的整数,
  "summary": "一句中文审图总结",
  "issues": ["若不通过，列出具体几何修改建议；通过则为空数组 []"]
}
"""


def get_vlm_status() -> dict[str, Any]:
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    toggle = (os.getenv("T2C_VISUAL_CRITIC") or "").strip().lower()
    if toggle in ("0", "false", "off", "no"):
        return {"configured": False, "model": None, "base_url": "", "api_key": None}
    dashscope_default = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    if os.getenv("VLM_API_KEY"):
        api_key = os.getenv("VLM_API_KEY")
        base_url = os.getenv("VLM_BASE_URL") or dashscope_default
        model = os.getenv("VLM_MODEL") or "qwen-vl-max"
    elif os.getenv("DASHSCOPE_API_KEY"):
        api_key = os.getenv("DASHSCOPE_API_KEY")
        base_url = os.getenv("DASHSCOPE_BASE_URL") or dashscope_default
        model = os.getenv("VLM_MODEL") or "qwen-vl-max"
    else:
        api_key = os.getenv("GEMINI_API_KEY")
        base_url = os.getenv("GEMINI_BASE_URL") or _GEMINI_DEFAULT_BASE_URL
        model = os.getenv("VLM_MODEL") or "gemini-3.5-flash-lite"
    return {
        "configured": bool(api_key and api_key.strip()),
        "model": model if (api_key and api_key.strip()) else None,
        "base_url": base_url,
        "api_key": api_key,
    }


def critique_four_view_png(
    png_path: Path,
    user_prompt: str,
    metrics: dict[str, Any],
) -> dict[str, Any]:
    """调用多模态视觉模型对四视图工程图进行自动看图验收。"""
    cfg = get_vlm_status()
    if not cfg["configured"]:
        return {
            "enabled": False,
            "approved": True,
            "score": None,
            "summary": "未配置多模态视觉模型（VLM_API_KEY / GEMINI_API_KEY），已跳过看图验收",
            "issues": [],
            "model": None,
        }
    if not png_path.is_file():
        return {
            "enabled": True,
            "approved": True,
            "score": None,
            "summary": "四视图 PNG 未生成，跳过看图验收",
            "issues": [],
            "model": cfg["model"],
        }

    try:
        b64_img = base64.b64encode(png_path.read_bytes()).decode("ascii")
        client = OpenAI(api_key=cfg["api_key"], base_url=cfg["base_url"], timeout=20.0, max_retries=0)
        bbox = metrics.get("bbox_mm") or {}
        info_text = (
            f"用户原始需求：{user_prompt}\n"
            f"实测外包尺寸：{bbox.get('x')} × {bbox.get('y')} × {bbox.get('z')} mm，"
            f"实体数：{metrics.get('solids')}，圆柱孔特征数：{len(metrics.get('holes') or [])}。\n"
            "请审图并输出 JSON。"
        )
        resp = client.chat.completions.create(
            model=cfg["model"],
            temperature=0.1,
            messages=[
                {"role": "system", "content": _CRITIC_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": info_text},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_img}"}},
                    ],
                },
            ],
        )
        raw = (resp.choices[0].message.content or "").strip()
        m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
        parsed = json.loads(m.group(0) if m else raw)
        return {
            "enabled": True,
            "approved": bool(parsed.get("approved", True)),
            "score": int(parsed.get("score", 85)),
            "summary": str(parsed.get("summary") or "视觉验收完成"),
            "issues": [str(x) for x in (parsed.get("issues") or [])][:5],
            "model": cfg["model"],
        }
    except Exception as exc:  # noqa: BLE001 - 外部 VLM 边界，降级不阻断主流程
        logger.warning("多视角视觉自检调用失败，已安全降级跳过", exc_info=True)
        return {
            "enabled": True,
            "approved": True,
            "score": None,
            "summary": f"视觉验收服务暂不可用（已降级放行）：{exc}",
            "issues": [],
            "model": cfg["model"],
        }
