"""生成"企业编码前缀 → 系列"分类表骨架（身份为主分类第①步）。

读 CAD 目录 + 拆解台账，统计图号前缀分布（前缀、数量、设计/外购/混合标记、
外购件型号类别参考），写成 ``data/config/part_prefix_classes.json``。

**用途**：给企业填 ``label``（前缀的系列含义，如 IMU=惯性测量系列、XC=导轨系列）
提供一份有据可依的骨架；代码不猜含义，未填时 ``part_classification.py`` 用
"<前缀> 系列"占位。外购件前缀（GB/MISUMI/SKF…）标记 kind=vendor，不走系列层
（它们由 vendor_category_rules.json 的型号规则负责）。

用法::

    .\\.venv\\Scripts\\python.exe scripts\\build_part_prefix_classes.py

重复运行会覆盖统计字段，但保留已有人工填写的 label/note（按前缀合并）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.cad.retrieval import load_cad_catalog  # noqa: E402
from machining_unified.config.paths import PART_PREFIX_CLASSES_PATH  # noqa: E402
from machining_unified.knowledge.manifests import load_decomposed_parts  # noqa: E402
from machining_unified.knowledge.part_classification import prefix_of  # noqa: E402
from machining_unified.knowledge.vendor_classification import classify_vendor_part  # noqa: E402


def main() -> None:
    catalog = load_cad_catalog()
    ledger = load_decomposed_parts()

    stats: dict[str, dict] = {}
    for record in catalog:
        part_id = str(record["part_id"])
        prefix = prefix_of(part_id)
        if not prefix:
            continue
        is_vendor = bool(ledger.get(part_id, {}).get("is_vendor_part", False))
        entry = stats.setdefault(prefix, {"count": 0, "vendor_count": 0, "design_count": 0})
        entry["count"] += 1
        if is_vendor:
            entry["vendor_count"] += 1
        else:
            entry["design_count"] += 1

    previous = {}
    if PART_PREFIX_CLASSES_PATH.is_file():
        previous = {
            str(k): dict(v)
            for k, v in json.loads(PART_PREFIX_CLASSES_PATH.read_text(encoding="utf-8"))
            .get("prefixes", {})
            .items()
        }

    prefixes: dict[str, dict] = {}
    for prefix in sorted(stats):
        stat = stats[prefix]
        kind = (
            "vendor" if stat["vendor_count"] > 0 and stat["design_count"] == 0
            else "design" if stat["design_count"] > 0 and stat["vendor_count"] == 0
            else "mixed"
        )
        old = previous.get(prefix, {})
        prefixes[prefix] = {
            "count": stat["count"],
            "kind": kind,
            # 保留人工填写过的 label/note；没有则留空（代码用"<前缀> 系列"占位）
            "label": old.get("label", ""),
            "note": old.get("note", ""),
            # 外购件前缀的型号类别（信息参考，不参与系列层）
            "vendor_categories": old.get(
                "vendor_categories",
                sorted(
                    {
                        str(classify_vendor_part(str(record["part_id"])))
                        for record in catalog
                        if prefix_of(str(record["part_id"])) == prefix
                        and classify_vendor_part(str(record["part_id"])) is not None
                    }
                ),
            ),
        }

    payload = {
        "schema_version": 1,
        "description": "企业编码前缀 → 系列分类骨架。kind=vendor 的前缀由 vendor_category_rules.json 负责，不走系列层；label 留空时分类列显示'<前缀> 系列'占位，请企业补充真实系列含义。",
        "prefixes": prefixes,
    }
    PART_PREFIX_CLASSES_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    vendor = sum(1 for p in prefixes.values() if p["kind"] == "vendor")
    print(f"前缀分类骨架已写入 {PART_PREFIX_CLASSES_PATH}：{len(prefixes)} 个前缀"
          f"（设计 {len(prefixes)-vendor} / 外购 {vendor} / 混合 {sum(1 for p in prefixes.values() if p['kind']=='mixed')}）")


if __name__ == "__main__":
    main()
