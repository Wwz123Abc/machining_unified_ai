"""PLM/ERP 连接器用例（工业化计划 M2）。

对标 Geolus 一类"以图号联通检索引擎与企业系统"的生态价值：图号反查
（拿一个图号问"这个零件在库里吗、几何/来源/装配归属是什么"）与 BOM 校验
（拿一批图号问"哪些能在库里找到、哪些找不到"），供外部 PLM/ERP 系统按图号
对账，而不是要求它们自己重新实现一遍图号归一化规则。

**范围边界，如实说明**：这里只是"连接器要暴露的两个查询能力"，不是接了
一个真实 PLM/ERP 系统——这台环境没有可对接的真实 PLM/ERP，无法端到端验证
"某个真实系统真的能用这两个接口对账"。两个能力本身是真实、可独立测试的：
复用 ``knowledge/part_ids.py`` 的图号归一化规则（写入期/查询期共用同一套，
不会出现"BOM 导入认得这个图号，反查却认不出"的分裂）。
"""

from __future__ import annotations

from typing import Any

from machining_unified.cad.retrieval import load_cad_catalog
from machining_unified.knowledge.part_ids import normalized_part_id


def _record_summary(record: dict[str, Any]) -> dict[str, Any]:
    """反查/校验只回外部系统真正用得上的字段，不回整条目录记录（含内部检索用的
    ``search_text``/几何特征原始字典等，那些是检索引擎内部细节，不是 PLM 对账
    需要的信息）。"""

    return {
        "part_id": record.get("part_id"),
        "source_file": record.get("source_file"),
        "model_group_type": record.get("model_group_type"),
        "assembly_of": record.get("assembly_of"),
        "design_metadata": record.get("design_metadata") or {},
        "imported_at": record.get("imported_at"),
        "updated_at": record.get("updated_at"),
    }


def find_part_by_id(part_id: str) -> dict[str, Any] | None:
    """图号反查：先精确匹配，再退化为归一化匹配（与 BOM 导入同一套规则）。

    精确匹配优先——归一化会抹掉产品前缀/版本尾缀等信息，精确命中时不应该
    被归一化匹配的结果顶替，即便两者理论上指向同一条记录。
    """

    text = part_id.strip()
    if not text:
        return None
    records = load_cad_catalog()
    exact = next((record for record in records if str(record.get("part_id", "")) == text), None)
    if exact is not None:
        return _record_summary(exact)
    target = normalized_part_id(text)
    normalized = next(
        (record for record in records if normalized_part_id(str(record.get("part_id", ""))) == target),
        None,
    )
    return _record_summary(normalized) if normalized is not None else None


def validate_bom(part_ids: list[str]) -> dict[str, Any]:
    """BOM 校验：批量图号反查，返回哪些能在目录里找到、哪些找不到。

    输入允许重复图号（真实 BOM 常见同一图号多行、数量不同），按去重后的
    唯一图号集合校验，不重复查询同一个图号。
    """

    unique_ids = list(dict.fromkeys(item.strip() for item in part_ids if item.strip()))
    matched: list[dict[str, Any]] = []
    unmatched: list[str] = []
    for part_id in unique_ids:
        found = find_part_by_id(part_id)
        if found is not None:
            matched.append({"requested_part_id": part_id, **found})
        else:
            unmatched.append(part_id)
    return {
        "requested_count": len(unique_ids),
        "matched_count": len(matched),
        "unmatched_count": len(unmatched),
        "matched": matched,
        "unmatched": unmatched,
    }
