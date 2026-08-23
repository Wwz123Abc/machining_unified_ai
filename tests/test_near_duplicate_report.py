"""近似件/重复件报告回归（工业化计划 M1）。

用真实生产目录跑一次（复用 near_duplicate_report.py 里已验证 ~9 秒的两两
比较，不做采样），核对报告结构、分数范围与两个已知的真实案例；再用构造的
最小样例验证阈值过滤与"自己不会和自己配对"这两个纯逻辑属性。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_near_duplicate_report.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.cad.retrieval import load_cad_catalog, score_cad_similarity  # noqa: E402
from scripts.near_duplicate_report import find_near_duplicates  # noqa: E402

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def test_synthetic_threshold_and_no_self_pairs() -> None:
    print("\n== 构造样例：阈值过滤 + 不产生自配对 ==")
    # 尽量填满 score_cad_similarity 会用到的可比较字段（part_family/surface_types/
    # machining_feature_candidates），否则大量权重项因"不可比较"被排除在分母外，
    # 分数会明显低于直觉——这正是这里先用真实函数算出预期分数、而不是拍脑袋猜
    # 一个阈值的原因。
    a = {
        "part_id": "A",
        "part_family": "shaft",
        "features": {
            "bounding_box": {"length_x_mm": 10, "length_y_mm": 10, "length_z_mm": 10},
            "surface_types": {"cylinder": 1, "plane": 1},
            "machining_feature_candidates": ["keyway"],
        },
        "design_metadata": {},
    }
    b = dict(a, part_id="B")
    c = {
        "part_id": "C",
        "part_family": "plate",
        "features": {
            "bounding_box": {"length_x_mm": 1000, "length_y_mm": 5, "length_z_mm": 5},
            "surface_types": {},
            "machining_feature_candidates": [],
        },
        "design_metadata": {},
    }

    ab_score, _ = score_cad_similarity(a, b)
    ac_score, _ = score_cad_similarity(a, c)
    check("A/B 除 part_id 外完全一致，几何相似度算出满分", ab_score == 1.0, str(ab_score))
    check("A/C 形状与族均不同，几何相似度明显更低", ac_score < ab_score, f"{ac_score} vs {ab_score}")

    strict = find_near_duplicates([a, b, c], threshold=0.99)
    ids = {(pair["part_id_a"], pair["part_id_b"]) for pair in strict}
    check("A/B 命中高阈值", ("A", "B") in ids, str(ids))
    check("C 不命中高阈值", not any("C" in pair for pair in ids), str(ids))
    check("恰好 3 选 2 = 3 对参与比较，不出现自配对", len(find_near_duplicates([a, b, c], threshold=0.0)) == 3)

    loose = find_near_duplicates([a, b, c], threshold=1.1)
    check("阈值高于可能取到的最大分数时返回空列表（不误判）", loose == [])


def test_real_catalog_report() -> None:
    print("\n== 真实生产目录：结构与已知案例核对 ==")
    catalog = load_cad_catalog()
    if not check("CAD 目录非空", len(catalog) > 0, str(len(catalog))):
        return

    pairs = find_near_duplicates(catalog, threshold=0.85)
    check("报告非空（真实数据里确实存在跨装配复用的相同标准件）", len(pairs) > 0, str(len(pairs)))
    check("分数全部落在 [0.85, 1.0] 区间", all(0.85 <= pair["score"] <= 1.0 for pair in pairs))
    check("按分数降序排列", all(pairs[i]["score"] >= pairs[i + 1]["score"] for i in range(len(pairs) - 1)))
    check(
        "不存在零件与自己配对",
        all(pair["part_id_a"] != pair["part_id_b"] for pair in pairs),
    )
    ids_seen = {(pair["part_id_a"], pair["part_id_b"]) for pair in pairs}
    check(
        "每对零件只出现一次（不会同时出现 A-B 和 B-A）",
        len(ids_seen) == len(pairs),
        f"{len(ids_seen)} vs {len(pairs)}",
    )

    # 已知真实案例（同一批次拆解出的近似标准件，实测分数为 1.000）：
    # 用具体 part_id 而不是数量，锁死"这条报告确实抓到了真实存在的相似件"，
    # 不是凑巧算出一堆分数却没有实际意义。
    known_pair = {"XC1-KJ", "XC11-KJ"}
    matched = [
        pair
        for pair in pairs
        if {pair["part_id_a"], pair["part_id_b"]} == known_pair
    ]
    check(
        "已知真实近似件案例 XC1-KJ / XC11-KJ 被报告命中",
        len(matched) == 1 and matched[0]["score"] == 1.0,
        str(matched),
    )
    if pairs:
        top = pairs[0]
        check("每条记录都带来源文件，便于工程师核实", bool(top.get("source_file_a")) and bool(top.get("source_file_b")))


def main() -> int:
    test_synthetic_threshold_and_no_self_pairs()
    test_real_catalog_report()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("近似件/重复件报告回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
