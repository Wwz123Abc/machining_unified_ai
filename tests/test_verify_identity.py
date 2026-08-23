"""L1 归一化几何验证回归（工业化计划 I2）。

**核心发现，测试里必须如实锁住，不能为了让门禁好看而回避**：曾被视为
已知假阳性案例的（`自制4-0-66m-...` / `拖链模拟2`）实测归一化 Chamfer
距离比两组已确认真孪生更小——两个 STEP 文件在局部坐标系下的包围盒/面数/
体积/半径完全相同，几何上（近乎）就是同一个形状（大概率是同一个占位/模拟
几何体被复制到两个不同装配位置，代表两个不同的概念角色，不是"指纹恰好
碰撞的两个不同形状"）。任何纯几何方法（L0 或 L1）都无法把它和真孪生区分
开。**该案例已于 2026-08-19 由用户裁决改标为 true_twin**（按"找一样的"
需求，几何一致即视为同一；语义角色区分交给图号/命名线索，不进几何身份
判定）。因此这条测试现在断言的是"L1 验证会把这对判定为通过"（与用户裁决
一致），不是断言"L1 应该把它挡住"——那样断言只会是一个基于错误预期、
必然失败的测试。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_verify_identity.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.cad.verify_identity import VERIFICATION_THRESHOLD, verify_identity  # noqa: E402

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def _load_catalog() -> dict[str, dict]:
    records = json.loads((ROOT / "data/catalogs/cad_models.json").read_text(encoding="utf-8"))
    return {str(r["part_id"]): r for r in records}


def test_confirmed_true_twins_verify() -> None:
    print("\n== 已确认真孪生：L1 验证通过，Chamfer 距离明显小于阈值 ==")
    by_id = _load_catalog()
    pairs = [
        ("110021025401-J-CRB06-D65-NM", "怡合达 J-CRB06-D65-NM"),
        ("IMU180-222-037", "IMU180-222-038"),
    ]
    for a, b in pairs:
        result = verify_identity(by_id[a], by_id[b])
        check(f"{a} <-> {b} 验证通过", result.verified is True, str(result))
        check(f"{a} <-> {b} 距离明显小于阈值（有安全边际，不是压线过）", result.chamfer_distance < VERIFICATION_THRESHOLD * 0.8, str(result.chamfer_distance))


def test_user_adjudicated_twin_verifies() -> None:
    print("\n== 用户裁决的孪生对（原已知假阳性）：如实复现 L1 判定通过（几何上确实近乎相同） ==")
    by_id = _load_catalog()
    a, b = "自制4-0-66m-Z08-50-028-0---080-50-12-A1-2", "拖链模拟2"
    result = verify_identity(by_id[a], by_id[b])
    check(
        "L1 把这对判定为验证通过（不是 bug，是几何上确实近乎相同——见模块 docstring 的诚实边界说明；用户 2026-08-19 已裁决改标 true_twin）",
        result.verified is True,
        str(result),
    )


def test_newly_found_fingerprint_collision_is_caught() -> None:
    print("\n== 新发现的真实假阳性：IMU182-100-003/004 指纹全等但 L1 正确挡住 ==")
    by_id = _load_catalog()
    a, b = "IMU182-100-003", "IMU182-100-004"
    result = verify_identity(by_id[a], by_id[b])
    check(
        f"{a} <-> {b} 验证不通过（I2 对全部 27 组指纹冲突普查时发现，量级与"
        "已知不相关件一致，是真实的指纹碰撞——不是随手编的例子）",
        result.verified is False,
        str(result),
    )
    check(f"{a} <-> {b} 距离落在不相关件量级", result.chamfer_distance > VERIFICATION_THRESHOLD * 2, str(result.chamfer_distance))


def test_unrelated_shapes_do_not_verify() -> None:
    print("\n== 校准检查：明显不相关的形状不应该验证通过 ==")
    by_id = _load_catalog()
    # 教学样本里已知的三种不同族（轴/套筒/箱体），几何上明显不同。
    pairs = [("TEACH-CAD-001", "TEACH-CAD-002"), ("TEACH-CAD-001", "TEACH-CAD-003")]
    for a, b in pairs:
        if a not in by_id or b not in by_id:
            continue
        result = verify_identity(by_id[a], by_id[b])
        check(f"{a} <-> {b}（不同族）验证不通过", result.verified is False, str(result))
        check(f"{a} <-> {b} 距离明显大于阈值", result.chamfer_distance > VERIFICATION_THRESHOLD * 2, str(result.chamfer_distance))


def test_identical_record_against_itself() -> None:
    print("\n== 边界情况：同一条记录和自己比较，距离应接近 0 ==")
    by_id = _load_catalog()
    record = by_id["TEACH-CAD-001"]
    result = verify_identity(record, record)
    check("自己和自己验证通过", result.verified is True, str(result))
    check("自己和自己的距离接近 0", result.chamfer_distance < 0.001, str(result.chamfer_distance))


def test_symmetry() -> None:
    print("\n== 对称性：verify_identity(a, b) 与 verify_identity(b, a) 结论一致 ==")
    by_id = _load_catalog()
    a, b = "IMU180-222-037", "IMU180-222-038"
    forward = verify_identity(by_id[a], by_id[b])
    backward = verify_identity(by_id[b], by_id[a])
    check("verified 结论对称", forward.verified == backward.verified, f"{forward.verified} vs {backward.verified}")
    check(
        "Chamfer 距离数值接近对称（双向最近邻取平均，理论上完全对称；允许极小浮点/采样误差）",
        abs(forward.chamfer_distance - backward.chamfer_distance) < 0.005,
        f"{forward.chamfer_distance} vs {backward.chamfer_distance}",
    )


def test_performance_budget() -> None:
    print("\n== 验收要求：验证耗时单对 <1s（网格缓存命中的情况下） ==")
    by_id = _load_catalog()
    a, b = "IMU180-222-037", "IMU180-222-038"
    verify_identity(by_id[a], by_id[b])  # 预热网格缓存
    started = time.perf_counter()
    verify_identity(by_id[a], by_id[b])
    elapsed = time.perf_counter() - started
    check(f"单对验证耗时 {elapsed:.3f}s < 1s", elapsed < 1.0, str(elapsed))


def main() -> int:
    test_confirmed_true_twins_verify()
    test_user_adjudicated_twin_verifies()
    test_unrelated_shapes_do_not_verify()
    test_identical_record_against_itself()
    test_symmetry()
    test_performance_budget()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("L1 归一化几何验证回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
