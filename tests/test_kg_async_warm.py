"""知识图谱后台预热回归（工业化计划 O6）。

冷缓存构图在 508 条目录上实测 55~90 秒；这条门禁验证"第一个点开几何结果
卡片的用户不会被拖进这 55~90 秒"，同时确认 ``expand_part_relations`` 本身
的同步语义没有被改变——R2 门禁和其它服务端调用方依赖它总是返回完整正确
的结果，不能被悄悄换成"还没准备好"的占位值。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_kg_async_warm.py

退出码 0 表示通过。冷启动等待后台线程完成最多留 120 秒余量
（实测通常 1 分钟内），比 test_upload_flows.py 的开销小得多。
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import machining_unified.knowledge.engineering as eng  # noqa: E402
from machining_unified.cad.retrieval import load_cad_catalog  # noqa: E402
from machining_unified.config.paths import CAD_CATALOG_PATH, KNOWLEDGE_GRAPH_CACHE_PATH  # noqa: E402

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def main() -> int:
    mtime = CAD_CATALOG_PATH.stat().st_mtime_ns

    print("\n== 1. 清空缓存，模拟冷启动 ==")
    KNOWLEDGE_GRAPH_CACHE_PATH.unlink(missing_ok=True)
    eng._cached_knowledge_graph.cache_clear()
    eng._kg_warm_started_for_mtime = None

    print("\n== 2. 冷缓存下 ensure_knowledge_graph_ready() 立即返回，不阻塞 ==")
    started = time.perf_counter()
    ready = eng.ensure_knowledge_graph_ready()
    elapsed = time.perf_counter() - started
    check("冷缓存下返回 False", ready is False)
    check("调用立即返回（<1s），不是同步等 55~90s 的构建", elapsed < 1.0, f"{elapsed:.3f}s")

    print("\n== 3. 重复调用不会重复起后台线程 ==")
    before = sum(1 for t in threading.enumerate() if t.name == "kg-cache-warm")
    eng.ensure_knowledge_graph_ready()
    eng.ensure_knowledge_graph_ready()
    after = sum(1 for t in threading.enumerate() if t.name == "kg-cache-warm")
    check("重复调用不新增后台线程", after == before, f"before={before} after={after}")

    print("\n== 4. 等待后台线程完成，磁盘缓存应变为就绪 ==")
    deadline = time.perf_counter() + 120
    while time.perf_counter() < deadline and not eng.knowledge_graph_cache_is_warm(mtime):
        time.sleep(1)
    check("后台构建在 120s 内完成并写入磁盘缓存", eng.knowledge_graph_cache_is_warm(mtime))

    print("\n== 5. 就绪后 ensure_knowledge_graph_ready() 是快速只读探测 ==")
    started = time.perf_counter()
    ready2 = eng.ensure_knowledge_graph_ready()
    elapsed2 = time.perf_counter() - started
    check("就绪后返回 True", ready2 is True)
    check("就绪探测很快（<1s）", elapsed2 < 1.0, f"{elapsed2:.3f}s")

    print("\n== 6. expand_part_relations 契约不变：就绪后直接调用又快又对 ==")
    catalog = load_cad_catalog()
    probe_id = str(catalog[0]["part_id"])
    started = time.perf_counter()
    relations = eng.expand_part_relations(probe_id)
    elapsed3 = time.perf_counter() - started
    check("命中磁盘缓存后很快（<2s）", elapsed3 < 2.0, f"{elapsed3:.3f}s")
    check(
        "返回结构仍是 facts/candidates 两个键（未被换成占位符契约）",
        set(relations.keys()) == {"facts", "candidates"},
        str(sorted(relations.keys())),
    )

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("O6 知识图谱后台预热回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
