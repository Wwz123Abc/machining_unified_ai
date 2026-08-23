"""近似件/重复件报告（工业化计划 M1，对标 PARTsolutions Part Analytics）。

找出目录里形状高度相似但不是同一文件的零件对，供工程师判断能否合并/替代，
减少同类零件的重复采购与重复建模。

不是 MD5 字节级去重——那个已经在 build_cad_catalog.py 里做过（见
cad_duplicates.json），对内容完全相同的文件有效。这里找的是"内容不同但
形状几乎一样"的零件：不同装配导出的同一种螺钉、同一个套筒的多个变体，
MD5 对这种情况必然是 0 命中（CLAUDE.md 第 11 节已用实测证明：484 个拆解件
MD5 去重命中 0 条）。

复用现成的可解释几何相似度 ``score_cad_similarity``——与"以模型搜模型"
分支同一套打分逻辑，不是重新发明一套相似度算法；这里只是把它从
"一对多查询"用法换成"两两全量比较"用法。两个目录记录本身就带
``features``/``part_family``/``design_metadata``，不需要重新解析 STEP。

用法::

    python scripts/near_duplicate_report.py                  # 默认阈值 0.85
    python scripts/near_duplicate_report.py --threshold 0.9  # 更严格

508 条目录约 129,000 两两组合，实测 ~9 秒，不需要任何采样或近似算法。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.cad.retrieval import load_cad_catalog, score_cad_similarity  # noqa: E402
from machining_unified.config.logging_setup import configure_logging  # noqa: E402
from machining_unified.config.paths import RUNTIME_DIR  # noqa: E402

logger = configure_logging()

REPORT_PATH = RUNTIME_DIR / "near_duplicate_report.json"
DEFAULT_THRESHOLD = 0.85


def find_near_duplicates(catalog: list[dict[str, Any]], threshold: float) -> list[dict[str, Any]]:
    """两两比较全库，返回几何相似度 >= threshold 的零件对，按分数降序。

    不跳过跨装配的零件对——跨装配复用同一种标准件正是最值得关注的削减候选。
    目录里每个 MD5 只保留一条主记录，不会出现同一文件与自己比较的情况。
    """

    pairs: list[dict[str, Any]] = []
    for left, right in combinations(catalog, 2):
        score, reasons = score_cad_similarity(left, right)
        if score >= threshold:
            pairs.append(
                {
                    "part_id_a": str(left["part_id"]),
                    "part_id_b": str(right["part_id"]),
                    "score": round(score, 4),
                    "reasons": reasons,
                    "source_file_a": left.get("source_file"),
                    "source_file_b": right.get("source_file"),
                    "assembly_of_a": left.get("assembly_of"),
                    "assembly_of_b": right.get("assembly_of"),
                }
            )
    pairs.sort(key=lambda item: item["score"], reverse=True)
    return pairs


def _write_report(report: dict[str, Any]) -> None:
    # 与项目里其它 JSON 落盘一致的原子写入模式（临时文件 + Path.replace）。
    descriptor, temporary = tempfile.mkstemp(suffix=".json", dir=REPORT_PATH.parent)
    os.close(descriptor)
    temporary_path = Path(temporary)
    try:
        temporary_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary_path.replace(REPORT_PATH)
    except OSError:
        temporary_path.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="近似件/重复件报告")
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD, help="几何相似度阈值（0~1，默认 0.85）")
    args = parser.parse_args()

    catalog = load_cad_catalog()
    total_pairs = len(catalog) * (len(catalog) - 1) // 2
    print(f"CAD 目录 {len(catalog)} 条，阈值 {args.threshold}，共 {total_pairs:,} 对待比较")

    started = time.perf_counter()
    pairs = find_near_duplicates(catalog, args.threshold)
    elapsed = time.perf_counter() - started
    print(f"两两比较耗时 {elapsed:.1f}s，命中 {len(pairs)} 对（分数 >= {args.threshold}）")

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "catalog_count": len(catalog),
        "threshold": args.threshold,
        "pair_count": len(pairs),
        "pairs": pairs,
    }
    _write_report(report)
    logger.info(
        "近似件/重复件报告已生成",
        extra={"catalog_count": len(catalog), "threshold": args.threshold, "pair_count": len(pairs), "elapsed_s": round(elapsed, 1)},
    )
    print(f"报告已写入 {REPORT_PATH}")

    if pairs:
        print("\n分数最高的候选（前 20 条，供快速人工浏览）：")
        for pair in pairs[:20]:
            print(f"  {pair['score']:.3f}  {pair['part_id_a']}  <->  {pair['part_id_b']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
