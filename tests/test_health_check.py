"""就绪探活回归（工业化计划 O2）。

检查逻辑住在 machining_unified/observability/health.py（scripts/health_check.py
只是它的 CLI 包装），这里直接测那份逻辑，覆盖 CLI 和 O5 服务壳两个调用方。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import machining_unified.observability.health as health  # noqa: E402
from machining_unified.storage.database_registry import VectorStoreSpec  # noqa: E402

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def test_healthy_case() -> None:
    print("\n== 正常状态：真实生产数据应判定为 healthy ==")
    result = health.check()
    check("healthy 为 True", result["healthy"] is True, str(result["checks"]))
    check("耗时在 5s 预算内", result["within_budget"] is True, f"{result['elapsed_seconds']}s")
    check("目录数量非零", result["checks"]["catalog"]["count"] > 0)
    check("两套向量库数量与目录一致", all(
        result["checks"][key]["count"] == result["checks"]["catalog"]["count"]
        for key in ("cad_semantic", "multimodal")
    ))


def test_broken_vector_store_is_detected() -> None:
    print("\n== 故障场景：向量库目录不存在应判定为 unhealthy ==")
    original = health.VECTOR_STORES
    broken = tuple(
        VectorStoreSpec(spec.key, Path("/nonexistent/does/not/exist"), spec.collection, spec.purpose)
        if spec.key == "cad_semantic"
        else spec
        for spec in original
    )
    health.VECTOR_STORES = broken
    try:
        result = health.check()
        check("healthy 为 False", result["healthy"] is False, str(result["checks"].get("cad_semantic")))
        check("坏掉的向量库有 error 字段", "error" in result["checks"]["cad_semantic"], str(result["checks"]["cad_semantic"]))
    finally:
        health.VECTOR_STORES = original


def main() -> int:
    test_healthy_case()
    test_broken_vector_store_is_detected()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("就绪探活回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
