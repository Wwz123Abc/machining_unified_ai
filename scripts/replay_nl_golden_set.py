"""黄金集回放 CLI（工业化计划 Q5）。

真正的评测逻辑在 ``machining_unified/services/golden_set.py``；这里只是
薄的命令行入口（解析参数、加载文件、打印报告），与项目里其它 CLI 脚本
同一个分工（业务逻辑不写进 ``scripts/``，方便被测试直接导入复用）。

用法::

    # 默认路径 data/runtime/nl_golden_set.json；文件不存在时输出空报告，不报错
    python scripts/replay_nl_golden_set.py

    # 指定黄金集路径、top_k，跳过 NL 分支（大规模回放时省网络开销）
    python scripts/replay_nl_golden_set.py --path data/runtime/nl_golden_set.json --top-k 10 --no-nl-branch

    # 把报告落盘（供后续接入 nightly/质量趋势）
    python scripts/replay_nl_golden_set.py --output data/runtime/nl_golden_set_report.json

标注格式说明见同目录 ``data/runtime/NL_GOLDEN_SET_README.md``。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.config.logging_setup import configure_logging  # noqa: E402
from machining_unified.config.paths import RUNTIME_DIR  # noqa: E402
from machining_unified.services.golden_set import load_golden_set, replay_golden_set  # noqa: E402

logger = configure_logging()

DEFAULT_GOLDEN_SET_PATH = RUNTIME_DIR / "nl_golden_set.json"


def _print_report(report: dict) -> None:
    print(f"查询总数：{report['query_count']}（top_k={report['top_k']}）")
    if report["skipped"]:
        print(f"跳过 {len(report['skipped'])} 条（检索本身抛异常，不计入指标）：")
        for item in report["skipped"][:10]:
            print(f"  - {item}")

    print("\n== 整体指标 ==")
    for branch, metrics in report["overall"].items():
        print(
            f"  {branch:<10} Recall@{report['top_k']}={metrics['recall_at_k']:.1%}  "
            f"MRR={metrics['mrr']:.4f}  负例命中率={metrics['negative_hit_rate']:.1%}  "
            f"（{metrics['query_count']} 条）"
        )

    print("\n== 按查询类型分层 ==")
    for branch, by_type in report["by_query_type"].items():
        if not by_type:
            continue
        print(f"  [{branch}]")
        for query_type, metrics in by_type.items():
            print(
                f"    {query_type:<10} Recall@{report['top_k']}={metrics['recall_at_k']:.1%}  "
                f"MRR={metrics['mrr']:.4f}  负例命中率={metrics['negative_hit_rate']:.1%}  "
                f"（{metrics['query_count']} 条）"
            )


def main() -> int:
    parser = argparse.ArgumentParser(description="自然语言/文字检索黄金集回放")
    parser.add_argument("--path", type=Path, default=DEFAULT_GOLDEN_SET_PATH, help="黄金集 JSON 路径")
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--no-nl-branch", action="store_true", help="跳过 NL 翻译分支（省网络开销）")
    parser.add_argument("--output", type=Path, default=None, help="报告落盘路径（可选）")
    args = parser.parse_args()

    golden, error = load_golden_set(args.path)
    if error:
        print(f"黄金集 schema 校验失败：{error}", file=sys.stderr)
        return 1
    if not args.path.is_file():
        print(f"黄金集文件不存在（{args.path}），按空集运行——这是正常状态，不是错误。")

    report = replay_golden_set(golden, top_k=args.top_k, include_nl_branch=not args.no_nl_branch)
    _print_report(report)

    if args.output:
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n报告已写入 {args.output}")

    logger.info(
        "黄金集回放完成",
        extra={"golden_set_path": str(args.path), "query_count": report["query_count"], "overall": report["overall"]},
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
