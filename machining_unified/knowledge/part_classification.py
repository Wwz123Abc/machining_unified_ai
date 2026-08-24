"""零件"分类"列的四层合并解析（身份为主分类）。

**为什么存在**：旧展示把几何猜测（part_family）直接当"零件族"列的主分类，实测对
标准件完全失效（11 个 GB 螺钉全被判成 housing），且第二层（外购件型号）与第三层
（人工覆盖）覆盖不到 95% 的零件。新思路按"身份优先"合并四层来源，让用户看到的
分类列永远是"当前能拿出的最准一层"：

    ① 人工覆盖（L2 override）      —— 最高，工程师确认过的
    ② 外购件型号类别（L4 vendor）  —— 外购件按品牌/型号识别
    ③ 企业编码前缀 → 产品系列（新）—— 设计件按图号前缀归属系列，**两段式显示**
                                         "系列名 · 几何族"（身份在前、形状在后）
    ④ 几何猜测（原 part_family）  —— 兜底，标"自动"待复核

**设计边界**：
- ③ 只对"非外购件"生效（外购件走②，前缀是品牌不是系列）；
- ③ 的"前缀 → 系列含义"需要企业知识（IMU=什么系列？XC=什么系列？），代码不猜：
  映射表 ``data/config/part_prefix_classes.json`` 由 ``scripts/build_part_prefix_classes.py``
  生成骨架，企业填 ``label`` 含义；未填时用"<前缀> 系列"占位，保证不依赖企业知识也能跑；
  **③ 的 ``code`` 恒为 ``prefix:{前缀}``**——企业填系列名只改显示文本（label），
  筛选匹配（按 code）不受影响；
- ③ 的 label 是两段式 "``{系列名} · {几何族中文}``"——不丢形状信息；
- ④ 的结果带 ``auto=True``，UI 据此加"（自动）"徽标——把"猜测"明确为"待复核项"。
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Any

from machining_unified.config.paths import PART_PREFIX_CLASSES_PATH
from machining_unified.knowledge.engineering import FAMILY_LABELS
from machining_unified.knowledge.manifests import resolve_part_family_override
from machining_unified.knowledge.vendor_classification import classify_vendor_part


def prefix_of(part_id: str) -> str | None:
    """图号前缀：去 @ 消歧后缀，取开头 2~6 位字母（IMU180-…→IMU，GB-T70.1→GB）。

    数字开头的调达/供应商型号返回 None——它们没有可归类的字母前缀。
    """

    own = str(part_id).split("@", 1)[0]
    match = re.match(r"^([A-Za-z]{2,6})", own)
    return match.group(1).upper() if match else None


@lru_cache(maxsize=1)
def load_prefix_classes() -> dict[str, dict[str, Any]]:
    """读取前缀分类表；文件缺失返回空字典（③ 退化为占位系列名，不报错）。"""

    if not PART_PREFIX_CLASSES_PATH.is_file():
        return {}
    payload = json.loads(PART_PREFIX_CLASSES_PATH.read_text(encoding="utf-8"))
    prefixes = payload.get("prefixes", {})
    return {str(k): dict(v) for k, v in prefixes.items() if isinstance(v, dict)}


def resolve_display_category(
    part_id: str,
    part_family: str | None,
    is_vendor_part: bool,
) -> dict[str, Any]:
    """按四层优先级解析"分类"列的展示值与来源。

    返回 ``{label, code, source, auto}``：
    - ``source`` 取 manual/vendor/prefix/geometry 之一；
    - ``auto`` 仅 geometry 为 True（UI 加"（自动）"徽标）；
    - ``code`` 是稳定键（族代码/类别名/前缀键），供筛选与测试使用。
    """

    # ① 人工覆盖：优先级最高，覆盖值即最终分类。
    override_code = resolve_part_family_override(part_id)
    if override_code:
        return {
            "label": FAMILY_LABELS.get(override_code, override_code),
            "code": override_code,
            "source": "manual",
            "auto": False,
        }

    # ② 外购件型号类别：只对外购件生效；识别不到返回 None 时不落入本层，
    #    未识别的外购件继续往下走 ③④（③ 会跳过外购件前缀，落到 ④ 几何兜底）。
    if is_vendor_part:
        vendor_category = classify_vendor_part(part_id)
        if vendor_category:
            return {
                "label": vendor_category,
                "code": vendor_category,
                "source": "vendor",
                "auto": False,
            }

    # ③ 企业编码前缀 → 系列：只对非外购件生效；文件缺失用"<前缀> 系列"占位。
    #    两段式：label = "系列名 · 几何族"（身份在前、形状在后），code 恒为 prefix:{前缀}。
    prefix = prefix_of(part_id)
    if prefix and not is_vendor_part:
        entry = load_prefix_classes().get(prefix)
        kind = (entry or {}).get("kind", "design")
        if kind != "vendor":  # 外购件前缀（GB/MISUMI…）不走系列层，见②
            series = (entry or {}).get("label") or f"{prefix} 系列"
            family_label = FAMILY_LABELS.get(part_family or "general", part_family or "通用")
            return {
                "label": f"{series} · {family_label}",
                "code": f"prefix:{prefix}",
                "source": "prefix",
                "auto": False,
            }

    # ④ 几何猜测兜底：这是"自动"的，UI 必须标徽标。
    family_code = part_family or "general"
    return {
        "label": FAMILY_LABELS.get(family_code, family_code),
        "code": family_code,
        "source": "geometry",
        "auto": True,
    }


def display_category_options() -> list[tuple[str, str]]:
    """全库所有可能出现的"分类"筛选选项，返回 (code, label) 元组列表。

    - code：稳定键（族代码 / 外购件类别名 / ``prefix:{前缀}``），供筛选匹配；
    - label：下拉显示文本（族中文 / 类别名 / 系列名）。

    系列选项的 label 是**纯系列名**（不含几何族，避免选项随两段式展示膨胀成
    "系列 × 几何族"的组合）；占位系列名（"IMU 系列"）依赖实时前缀，无法静态枚举，
    筛选时用关键词兜底即可，不强制全覆盖。
    """

    options: list[tuple[str, str]] = [(code, label) for code, label in FAMILY_LABELS.items()]
    from machining_unified.knowledge.vendor_classification import vendor_category_options

    options.extend((category, category) for category in vendor_category_options())
    options.extend(
        (f"prefix:{prefix}", str(entry.get("label")) or f"{prefix} 系列")
        for prefix, entry in load_prefix_classes().items()
        if entry.get("kind") != "vendor"
    )
    return sorted(options)


__all__ = [
    "prefix_of",
    "load_prefix_classes",
    "resolve_display_category",
    "display_category_options",
]
