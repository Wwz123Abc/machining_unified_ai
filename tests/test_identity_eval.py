"""身份检索黄金集回放回归（工业化计划 I3，I2 落地后已升级为全量 27 组）。

覆盖：schema 校验（含"空集/文件不存在可正常运行"这条与 Q5 同样的硬性
要求）、三态标签（true_twin/false_positive/unlabeled）、真实全量数据回放
（``data/catalogs/identity_ground_truth.json``，27 组指纹冲突全部给出判定：
1 组人工/计划文档确认的假阳性案例在 2026-08-19 经用户裁决改判为 true_twin
（几何上确实近乎相同，详见 ``verify_identity.py`` docstring），最终
26 true_twin + 1 新发现的真实假阳性 IMU182-100-003/IMU182-100-004）。

**假阳性组现在是 1 组，误报率 0%**——不是实现进步，是如实记录 + 用户裁决
的结果：`拖链模拟2`/`自制4-...` 这对已知案例经三种独立方法证实几何上
（近乎）真的相同，任何纯几何方法都无法击杀，用户 2026-08-19 按"找一样"
需求裁决改标 true_twin（语义角色区分交给图号/命名线索，不进几何身份判定），
详见 ``machining_unified/cad/verify_identity.py`` 模块 docstring 与
``tests/test_verify_identity.py``；而新发现的 IMU182-100-003/004 这一对，
I2 正确地把它挡在了 identity 区之外（不出现在误报名单里），证明 L1 验证
本身是有效的，不是摆设。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_identity_eval.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.config.paths import IDENTITY_GROUND_TRUTH_PATH  # noqa: E402
from machining_unified.services.identity_eval import (  # noqa: E402
    IdentityGroundTruth,
    IdentityGroup,
    evaluate_identity_retrieval,
    load_identity_ground_truth,
)

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def test_missing_file_is_empty_not_error() -> None:
    print("\n== schema：文件不存在 -> 空集，不是错误（与 Q5 同样的硬性要求） ==")
    ground_truth, error = load_identity_ground_truth(ROOT / "data/catalogs/_definitely_does_not_exist.json")
    check("不存在的文件不报错", error is None, str(error))
    check("返回空分组列表", ground_truth.groups == [])


def test_invalid_label_rejected() -> None:
    print("\n== schema：非法 label 被拒绝 ==")
    tmp_path = ROOT / "data/catalogs/_test_identity_gt_bad.json"
    try:
        tmp_path.write_text(
            json.dumps({"groups": [{"part_ids": ["A", "B"], "label": "not-a-real-label"}]}),
            encoding="utf-8",
        )
        _, error = load_identity_ground_truth(tmp_path)
        check("非法 label 被拒绝", error is not None, str(error))

        tmp_path.write_text(json.dumps({"groups": [{"part_ids": ["A"], "label": "unlabeled"}]}), encoding="utf-8")
        _, error = load_identity_ground_truth(tmp_path)
        check("单元素分组（少于 2 个 part_id）被拒绝", error is not None, str(error))
    finally:
        tmp_path.unlink(missing_ok=True)


def test_evaluate_on_empty_ground_truth_runs_cleanly() -> None:
    print("\n== 回放：空 ground truth 可正常运行，不崩溃 ==")
    report = evaluate_identity_retrieval(IdentityGroundTruth(groups=[]))
    check("true_twin 无数据时 recall 为 None（不是编造的 0 或 1）", report["true_twin"]["recall"] is None)
    check("false_positive 无数据时 rate 为 None", report["false_positive"]["false_positive_rate"] is None)
    check("unlabeled 计数为 0", report["unlabeled_group_count"] == 0)


def test_unlabeled_groups_are_not_scored() -> None:
    print("\n== 回放：unlabeled 组不参与指标计算，只计数 ==")
    ground_truth = IdentityGroundTruth(
        groups=[IdentityGroup(part_ids=["TEACH-CAD-001", "TEACH-CAD-002"], label="unlabeled")]
    )
    report = evaluate_identity_retrieval(ground_truth)
    check("unlabeled 组不影响 true_twin 指标", report["true_twin"]["expected_pairs"] == 0)
    check("unlabeled 组不影响 false_positive 指标", report["false_positive"]["checked"] == 0)
    check("unlabeled 计数正确", report["unlabeled_group_count"] == 1)


def test_real_full_ground_truth() -> None:
    print("\n== 真实全量数据：27 组指纹冲突全部给出判定，回放结果符合当前已知事实 ==")
    if not check("ground truth 文件存在", IDENTITY_GROUND_TRUTH_PATH.is_file(), str(IDENTITY_GROUND_TRUTH_PATH)):
        return
    ground_truth, error = load_identity_ground_truth(IDENTITY_GROUND_TRUTH_PATH)
    check("文件 schema 校验通过", error is None, str(error))
    check("文件含 27 组（与 I1 独立复现的基线一致）", len(ground_truth.groups) == 27, str(len(ground_truth.groups)))

    labels = [group.label for group in ground_truth.groups]
    check("26 组已标 true_twin（2 组人工确认 + 1 组用户裁决 + 23 组 I2 自动判定）", labels.count("true_twin") == 26, str(labels.count("true_twin")))
    check("1 组已标 false_positive（新发现 IMU182-100-003/004）", labels.count("false_positive") == 1, str(labels.count("false_positive")))
    check("0 组待复核（I2 落地后 27 组全部给出判定）", labels.count("unlabeled") == 0, str(labels.count("unlabeled")))

    report = evaluate_identity_retrieval(ground_truth)
    check("真孪生组 Recall = 100%（I1+I2 对真孪生有效，未误伤）", report["true_twin"]["recall"] == 1.0, str(report["true_twin"]))
    check(
        "假阳性组误报率 = 0%（唯一的假阳性组 IMU182-100-003/004 的 2 个有向检查全被 I2 正确挡住；"
        "拖链模拟2/自制4 经用户 2026-08-19 裁决改标 true_twin 后不再计入误报——"
        "见 verify_identity.py 的诚实边界说明，纯几何方法对这一具体案例无法击杀，不是 bug）",
        report["false_positive"]["false_positive_rate"] == 0.0,
        str(report["false_positive"]),
    )
    offender_pairs = {tuple(sorted(pair)) for pair in report["false_positive"]["offenders"]}
    check(
        "误报名单为空，IMU182-100-003/004 不在其中（证明 I2 真的挡住了新发现的假阳性）",
        offender_pairs == set(),
        str(offender_pairs),
    )
    check("待复核计数 = 0", report["unlabeled_group_count"] == 0)
    check("ground truth 里的 part_id 全部能在目录里找到（无同步漂移）", report["skipped_part_ids"] == [], str(report["skipped_part_ids"]))


def test_cli_runs_on_missing_path() -> None:
    print("\n== CLI：指定不存在的路径时可正常运行（骨架的硬性验收要求） ==")
    import os
    import subprocess

    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/replay_identity_golden_set.py"), "--path", str(ROOT / "data/catalogs/_cli_missing_identity_gt.json")],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=120,
    )
    check("退出码为 0", result.returncode == 0, str(result.returncode))
    check("提示文件不存在、按空集运行", "按空集运行" in result.stdout, result.stdout[-300:])


def main() -> int:
    test_missing_file_is_empty_not_error()
    test_invalid_label_rejected()
    test_evaluate_on_empty_ground_truth_runs_cleanly()
    test_unlabeled_groups_are_not_scored()
    test_real_full_ground_truth()
    test_cli_runs_on_missing_path()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("身份检索黄金集回放回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
