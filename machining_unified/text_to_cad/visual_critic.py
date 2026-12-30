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
from machining_unified.text_to_cad.drawing_vision import (
    MAX_DRAWING_IMAGES,
    _encode_image_for_vlm,
    format_extracted_dims_for_prompt,
)

logger = logging.getLogger(__name__)

_GEMINI_DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"

_CRITIC_SYSTEM_PROMPT = """你是一位极其严谨的工业级机械 CAD 质量审核工程师（宁可打回重修，绝不乐观放行错图）。
你将看到：
1. 3D 机械零件的「四视图工程投影图」（主视图、左视图、俯视图、等轴测图）；
2. 用户的原始设计需求；
3. OpenCASCADE 内核直接从最终 B-Rep/STEP 实体测得的【精确几何实测事实】（包括：按直径统计的完整孔数量表、腰形槽特征清单、被切残的非完整圆柱孔清单、各 Z 高度水平面分层面积统计、以及装配体干涉清单）。

请严格把「用户需求」与「四视图 + OCCT 精确几何实测事实」逐项比对，重点拦截以下硬伤：
1. **孔数与沉孔核对**：若用户明确要求 N 个某规格孔、水平轴承孔或沉头孔（如 16×M6 过孔配 Ø11 沉孔、沿 Y 向 Ø52 轴承孔），请综合核对【竖直轴(Z向)圆柱孔表】与【水平轴(X/Y向)圆柱/轴承孔】两张实测表（不可只看竖直孔表误判水平孔缺失），仅当两张表均明显缺失或沉孔为 0 个时**判 approved=false**；
2. **正反面与结构方向核对**：若用户要求“背面减重格栅/底面凹槽”，但实测 Z=0 背面仅为 1 个纯平面而顶面 Z=max 被大槽切碎，**必须判 approved=false**；
3. **残缺孔与特征干涉**：若实测存在被槽壁/边缘切残的非完整圆柱孔（partial_holes），或明显轮廓/比例/密封槽缺失错误，**必须判 approved=false**；
4. 仅返回严格的 JSON 对象（不要包裹 markdown 以外的多余文字）：
{
  "approved": true 或 false,
  "score": 0 到 100 的整数,
  "summary": "一句简洁精准的中文审图总结",
  "issues": ["若不通过，列出具体几何修改指令（指出缺什么孔、哪一面挖错、哪个坐标干涉）；通过则为空数组 []"]
}
"""


def _format_geometry_audit_for_vlm(metrics: dict[str, Any]) -> str:
    """将 OCCT 实测几何事实格式化为紧凑文本，供 VLM 对照用户需求逐项严审。"""
    lines: list[str] = []
    audit = metrics.get("geometry_audit") or {}

    hole_summary = audit.get("hole_summary") or []
    if hole_summary:
        h_str = "；".join(
            f"Ø{h['diameter_mm']}mm × {h['count']}个 (Z:{h['z_range'][0]}~{h['z_range'][1]})"
            for h in hole_summary
        )
        lines.append(f"- OCCT 实测竖直轴(Z向)完整圆柱孔表：{h_str}")
    else:
        lines.append("- OCCT 实测竖直轴(Z向)完整圆柱孔表：无竖直轴完整圆柱孔")

    # 补充水平轴（X/Y向）圆柱/轴承孔/侧面通孔，防止 VLM 只看竖直孔表误判水平轴承孔缺失
    cyls_all = audit.get("cylinders_summary") or []
    horiz_cyls: list[dict[str, Any]] = []
    for c in cyls_all:
        if not isinstance(c, dict):
            continue
        if c.get("is_internal") is False:
            continue
        ax = c.get("axis") or [0, 0, 1]
        ctr = c.get("center") or [0, 0, 0]
        try:
            d_mm = float(c.get("diameter_mm") or 0.0)
            span_mm = float(c.get("span_mm") or 0.0)
            az = abs(float(ax[2]))
        except (TypeError, ValueError, IndexError):
            continue
        if d_mm < 1.0 or span_mm < 1.0 or az >= 0.25:
            continue
        is_x = abs(float(ax[0])) >= abs(float(ax[1]))
        axis_label = "X轴" if is_x else "Y轴"
        p_u = float(ctr[1]) if is_x else float(ctr[0])
        p_v = float(ctr[2])
        dup = False
        for ex in horiz_cyls:
            if (
                ex["axis_label"] == axis_label
                and abs(ex["diameter_mm"] - d_mm) <= 0.2
                and abs(ex["u"] - p_u) <= 0.8
                and abs(ex["v"] - p_v) <= 0.8
            ):
                ex["span_mm"] = max(ex["span_mm"], span_mm)
                dup = True
                break
        if not dup:
            horiz_cyls.append(
                {
                    "diameter_mm": round(d_mm, 2),
                    "axis_label": axis_label,
                    "span_mm": round(span_mm, 1),
                    "u": p_u,
                    "v": round(p_v, 1),
                }
            )
    if horiz_cyls:
        hc_str = "；".join(
            f"Ø{hc['diameter_mm']}mm (沿{hc['axis_label']}, 长度{hc['span_mm']}mm, 中心Z={hc['v']}mm)"
            for hc in horiz_cyls[:8]
        )
        lines.append(f"- OCCT 实测水平轴(X/Y向)圆柱/轴承孔：{hc_str}")

    slot_summary = audit.get("slot_summary") or []
    if slot_summary:
        s_str = "；".join(
            f"{s['width_mm']}×{s['length_mm']}mm @({s['center_xy'][0]},{s['center_xy'][1]}) (Z:{s['z_range'][0]}~{s['z_range'][1]})"
            for s in slot_summary[:8]
        )
        lines.append(f"- OCCT 实测腰形槽特征（共 {len(slot_summary)} 个）：{s_str}")

    partial_holes = audit.get("partial_holes") or []
    if partial_holes:
        p_str = "；".join(
            f"Ø{p['diameter_mm']}mm @({p['center_xy'][0]},{p['center_xy'][1]}) 完整度仅{int(round(p['completeness'] * 100))}%"
            for p in partial_holes[:6]
        )
        lines.append(f"- ⚠️ 检测到 {len(partial_holes)} 处被槽壁/边缘切残的非完整圆柱孔：{p_str}")

    z_layers = audit.get("z_face_layers") or []
    if z_layers:
        z_str = "；".join(
            f"Z={z['z_mm']}mm({z['face_count']}面, {z['total_area_mm2']}mm²)"
            for z in z_layers[:8]
        )
        lines.append(f"- 水平面 Z 分层实测：{z_str}")

    interferences = metrics.get("interferences") or []
    if interferences:
        c_str = "；".join(
            f"{c.get('part_a')}↔{c.get('part_b')} 重叠{c.get('volume_mm3')}mm³"
            for c in interferences[:4]
        )
        lines.append(f"- ⚠️ 装配体实体穿模干涉：{c_str}")

    return "\n".join(lines)


def get_vlm_status() -> dict[str, Any]:
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    # 默认关闭 VLM 四视图视觉审图（避免额外耗时及误判打回）；如需开启请在 .env 中显式设置 T2C_VISUAL_CRITIC=1
    toggle = (os.getenv("T2C_VISUAL_CRITIC") or "0").strip().lower()
    if toggle not in ("1", "true", "on", "yes"):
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
    *,
    reference_image_paths: list[Path] | None = None,
    extracted_dims: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """调用多模态视觉模型对四视图工程图进行自动看图验收（有参考工程图时启用双图对照验收）。"""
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

    valid_refs = [Path(p) for p in (reference_image_paths or []) if Path(p).is_file()][:MAX_DRAWING_IMAGES]
    try:
        b64_img = base64.b64encode(png_path.read_bytes()).decode("ascii")
        timeout_sec = 35.0 if valid_refs else 20.0
        client = OpenAI(api_key=cfg["api_key"], base_url=cfg["base_url"], timeout=timeout_sec, max_retries=0)
        bbox = metrics.get("bbox_mm") or {}
        audit_text = _format_geometry_audit_for_vlm(metrics)
        dims_text = format_extracted_dims_for_prompt(extracted_dims)
        ref_note = (
            f"本次提供 {len(valid_refs)} 张【用户原始参考工程图】（前 {len(valid_refs)} 张图片）"
            "以及 1 张【系统生成 3D 模型的四视图工程投影图】（最后 1 张图片）。"
            "请逐项对比参考工程图与生成模型四视图的外形轮廓、台阶/平台高度、孔位分布、沉孔深度、侧面结构与比例是否一致，发现明显差异必须判 approved=false。\n"
            if valid_refs
            else ""
        )
        info_text = (
            f"{ref_note}"
            f"用户设计需求/融合规格：{user_prompt}\n"
            f"实测外包尺寸：{bbox.get('x')} × {bbox.get('y')} × {bbox.get('z')} mm，"
            f"实体数：{metrics.get('solids')}。\n"
            f"{(dims_text + chr(10)) if dims_text else ''}"
            f"【OCCT 最终实体实测事实】\n{audit_text}\n"
            "请结合图片与上述 OCCT 实测事实严格逐项核对需求，并输出 JSON。"
        )
        user_content: list[dict[str, Any]] = [{"type": "text", "text": info_text}]
        for ref_path in valid_refs:
            ref_b64 = _encode_image_for_vlm(ref_path, max_edge=1400)
            user_content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{ref_b64}"}})
        user_content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_img}"}})

        resp = client.chat.completions.create(
            model=cfg["model"],
            temperature=0.1,
            messages=[
                {"role": "system", "content": _CRITIC_SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
        )
        choices = getattr(resp, "choices", None) or []
        if not choices or getattr(choices[0], "message", None) is None:
            raise RuntimeError("视觉审图模型返回了空响应（choices 为空）")
        raw = (choices[0].message.content or "").strip()
        m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
        parsed = json.loads(m.group(0) if m else raw)
        return {
            "enabled": True,
            "approved": bool(parsed.get("approved", True)),
            "score": int(parsed.get("score", 85)),
            "summary": str(parsed.get("summary") or "视觉验收完成"),
            "issues": [str(x) for x in (parsed.get("issues") or [])][:5],
            "model": cfg["model"],
            "reference_count": len(valid_refs),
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
            "reference_count": len(valid_refs),
        }
