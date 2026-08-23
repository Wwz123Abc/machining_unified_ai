"""身份检索黄金集回放 CLI（工业化计划 I3）。

真正的评测逻辑在 ``machining_unified/services/identity_eval.py``；这里只是
薄命令行入口，与 Q5 的 ``replay_nl_golden_set.py`` 同一个分工。

用法::

    python scripts/replay_identity_golden_set.py

标注格式说明见 ``data/catalogs/IDENTITY_GROUND_TRUTH_README.md``。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.config.logging_setup import configure_logging  # noqa: E402
from machining_unified.config.paths import IDENTITY_GROUND_TRUTH_PATH  # noqa: E402
from machining_unified.services.identity_eval import evaluate_identity_retrieval, load_identity_ground_truth  # noqa: E402

logger = configure_logging()


def _print_report(report: dict) -> None:
    twin = report["true_twin"]
    fp = report["false_positive"]
    print("== 正例（true_twin）：identity 区应召回组内其余全部成员 ==")
    if twin["expected_pairs"] == 0:
        print("  尚无已标注的 true_twin 组，无法计算召回率。")
    else:
        print(f"  Recall = {twin['recalled_pairs']}/{twin['expected_pairs']} = {twin['recall']:.1%}")
        for source, missing in twin["missing"][:10]:
            print(f"  [MISS] {source} 未召回 {missing}")

    print("\n== 负例（false_positive）：identity 区不应该召回组内其它成员 ==")
    if fp["checked"] == 0:
        print("  尚无已标注的 false_positive 组，无法计算误报率。")
    else:
        print(f"  误报率 = {fp['false_positive_count']}/{fp['checked']} = {fp['false_positive_rate']:.1%}")
        for source, offender in fp["offenders"][:10]:
            print(f"  [FALSE POSITIVE] {source} 误召回 {offender}")

    print(f"\n待复核（unlabeled）：{report['unlabeled_group_count']} 组，需要 I2 归一化几何验证或人工复核后才能计入指标。")
    if report["skipped_part_ids"]:
        print(f"目录里找不到的 part_id（ground truth 与目录不同步，需要检查）：{report['skipped_part_ids']}")


def main() -> int:
    parser = argparse.ArgumentParser(description="身份检索黄金集回放")
    parser.add_argument("--path", type=Path, default=IDENTITY_GROUND_TRUTH_PATH)
    args = parser.parse_args()

    ground_truth, error = load_identity_ground_truth(args.path)
    if error:
        print(f"ground truth schema 校验失败：{error}", file=sys.stderr)
        return 1
    if not args.path.is_file():
        print(f"ground truth 文件不存在（{args.path}），按空集运行——这是正常状态，不是错误。")

    report = evaluate_identity_retrieval(ground_truth)
    _print_report(report)

    logger.info(
        "身份检索黄金集回放完成",
        extra={
            "ground_truth_path": str(args.path),
            "true_twin_recall": report["true_twin"]["recall"],
            "false_positive_rate": report["false_positive"]["false_positive_rate"],
            "unlabeled_group_count": report["unlabeled_group_count"],
        },
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
