"""强指纹身份检索回归（工业化计划 I1）。

核心不变量：``compute_fingerprint`` 的取整口径就是 2026-08-19 实测出
"全库指纹冲突 27 组 / 62 件"这个基线本身的口径——本文件先独立复现这个
分组（不依赖计划文档里的数字，直接从生产目录重新算一遍），再验证
``retrieve_identical_cad``/``search_by_step`` 对每一组都能做到 62/62 召回、
且不会把不同指纹组的零件错误拉到一起（负例：随机抽取的跨组零件对
不应该被判定为指纹全等）。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_identity_retrieval.py
"""

from __future__ import annotations

import random
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.cad.retrieval import (  # noqa: E402
    compute_fingerprint,
    load_cad_catalog,
    retrieve_identical_cad,
)
from machining_unified.services.model_search import search_by_step  # noqa: E402

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def _compute_fingerprint_groups(catalog: list[dict]) -> dict:
    groups: dict = defaultdict(list)
    for record in catalog:
        fingerprint = compute_fingerprint(record)
        if fingerprint is not None:
            groups[fingerprint].append(record)
    return {fp: records for fp, records in groups.items() if len(records) >= 2}


def test_baseline_matches_documented_27_groups_62_parts() -> None:
    print("\n== 基线复现：独立重算的指纹冲突分组与计划文档实测数字一致 ==")
    catalog = load_cad_catalog()
    groups = _compute_fingerprint_groups(catalog)
    total_parts = sum(len(records) for records in groups.values())
    check("指纹冲突组数 = 27", len(groups) == 27, str(len(groups)))
    check("冲突组内零件总数 = 62", total_parts == 62, str(total_parts))

    # 已知真孪生案例（客户编码 vs 供应商型号），必须落在同一组。
    twin_ids = {"110021025401-J-CRB06-D65-NM", "怡合达 J-CRB06-D65-NM"}
    twin_group = next((records for records in groups.values() if {r["part_id"] for r in records} == twin_ids), None)
    check("已知真孪生案例被正确分到同一组", twin_group is not None, str(twin_ids))

    # 用户 2026-08-19 裁决改标为 true_twin 的案例（自制4↔拖链模拟2，几何上
    # 确实近乎相同——见 verify_identity.py 诚实边界说明），也必须出现在
    # 冲突组里——指纹分组不受标签影响，这正是 I1 只做"候选身份"、标签由
    # I2/人工裁决的分工边界。
    adjudicated_ids = {"自制4-0-66m-Z08-50-028-0---080-50-12-A1-2", "拖链模拟2"}
    adjudicated_group = next((records for records in groups.values() if {r["part_id"] for r in records} == adjudicated_ids), None)
    check("用户裁决的孪生案例也在指纹冲突组里（指纹分组与标签解耦）", adjudicated_group is not None, str(adjudicated_ids))


def test_retrieve_identical_recalls_every_group_fully() -> None:
    print("\n== 验收标准：27 组冲突对在 identity 区全部出现（62/62 召回） ==")
    catalog = load_cad_catalog()
    by_id = {str(record["part_id"]): record for record in catalog}
    groups = _compute_fingerprint_groups(catalog)

    total_expected = 0
    total_recalled = 0
    incomplete_groups: list[tuple] = []
    for fingerprint, records in groups.items():
        for record in records:
            others = {r["part_id"] for r in records} - {record["part_id"]}
            hits = retrieve_identical_cad(record, top_k=50)
            hit_ids = {item["part_id"] for item in hits}
            total_expected += len(others)
            total_recalled += len(others & hit_ids)
            if others - hit_ids:
                incomplete_groups.append((record["part_id"], others - hit_ids))
    check(
        f"identity 区召回率 62/62（按有向对统计：{total_recalled}/{total_expected}）",
        total_recalled == total_expected and total_expected > 0,
        f"缺失 {len(incomplete_groups)} 项：{incomplete_groups[:5]}",
    )


def test_non_conflicting_pairs_are_not_identical() -> None:
    print("\n== 负例：跨指纹组的零件不会被误判为指纹全等 ==")
    catalog = load_cad_catalog()
    groups = _compute_fingerprint_groups(catalog)
    conflicting_ids = {record["part_id"] for records in groups.values() for record in records}
    non_conflicting = [record for record in catalog if record["part_id"] not in conflicting_ids and compute_fingerprint(record) is not None]

    rng = random.Random(20260819)
    sample = rng.sample(non_conflicting, min(30, len(non_conflicting)))
    false_positives = []
    for record in sample:
        hits = retrieve_identical_cad(record, top_k=50)
        if hits:
            false_positives.append((record["part_id"], [h["part_id"] for h in hits]))
    check(
        f"随机抽样 {len(sample)} 个非冲突记录，identity 区均为空（不应该有候选）",
        not false_positives,
        str(false_positives[:5]),
    )


def test_missing_fields_return_none_fingerprint() -> None:
    print("\n== compute_fingerprint：关键字段缺失时返回 None，不参与身份比较 ==")
    check("缺失包围盒时返回 None", compute_fingerprint({"features": {}}) is None)
    check(
        "缺失体积时返回 None",
        compute_fingerprint(
            {
                "part_family": "shaft",
                "features": {
                    "solid_count": 1,
                    "face_count": 10,
                    "edge_count": 20,
                    "vertex_count": 15,
                    "bounding_box": {"length_x_mm": 1, "length_y_mm": 2, "length_z_mm": 3},
                    "volume_mm3": None,
                },
            }
        )
        is None,
    )
    check(
        "两条都缺字段的记录不会因为都是 None 就被判定指纹相同",
        compute_fingerprint({"features": {}}) != compute_fingerprint({"features": {}}) or compute_fingerprint({"features": {}}) is None,
    )


def test_search_by_step_end_to_end_real_files() -> None:
    print("\n== 端到端：真实 STEP 文件查询，identity 区与 geometry 区不重复展示 ==")
    catalog = load_cad_catalog()
    by_id = {str(record["part_id"]): record for record in catalog}
    query_record = by_id.get("XC11-KJ-N-585")
    if not check("已知冲突组样例记录存在于目录", query_record is not None):
        return
    source = ROOT / str(query_record["source_file"])
    if not check("样例 STEP 源文件存在", source.is_file(), str(source)):
        return

    result = search_by_step(source, top_k=8)
    identical_ids = {hit.part_id for hit in result.identical}
    check(
        "identity 区召回同组全部 4 个成员（含自身）",
        identical_ids == {"XC11-KJ-N-585", "XC11-KJ-N", "XC6-KJ", "XC7-KJ"},
        str(identical_ids),
    )
    check("identity 区分数全部为 1.0", all(hit.score == 1.0 for hit in result.identical))
    geometry_ids = {hit.part_id for hit in result.geometry}
    check(
        "geometry（相似）区不重复出现 identity 区已有的候选",
        not (identical_ids & geometry_ids),
        f"重复：{identical_ids & geometry_ids}",
    )


def main() -> int:
    test_baseline_matches_documented_27_groups_62_parts()
    test_retrieve_identical_recalls_every_group_fully()
    test_non_conflicting_pairs_are_not_identical()
    test_missing_fields_return_none_fingerprint()
    test_search_by_step_end_to_end_real_files()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("强指纹身份检索回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
