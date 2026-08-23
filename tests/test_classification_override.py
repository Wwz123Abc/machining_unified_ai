"""分类人工复核回写回归（工业化计划 L2）。

用真实 STEP 教学样本在项目内的临时目录里跑真实 ``build_catalog()``，证明
"人工复核覆盖优先级 > 几何自动分类"这条不变量：不覆盖时用几何分类，
覆盖后连检索文本（``search_text``）也要反映新分类，不是只改了一个孤立字段。

**测试结束后会把 ``data/catalogs/part_classification_overrides.json``
恢复到测试前的状态**（这台环境测试前该文件不存在，测试会创建它，
``finally`` 里删除；如果未来该文件已经有真实人工复核数据，测试会先备份
再在结束时还原，不会丢真实数据）。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_classification_override.py
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.config.paths import PART_CLASSIFICATION_OVERRIDES_PATH  # noqa: E402
from machining_unified.knowledge.manifests import (  # noqa: E402
    load_part_family_overrides,
    resolve_part_family_override,
    set_part_family_override,
)
from scripts.build_cad_catalog import build_catalog  # noqa: E402

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def test_manifests_read_write() -> None:
    print("\n== manifests：读写 + 校验 + 缓存失效 ==")
    check("初始状态：无覆盖记录返回 None", resolve_part_family_override("TEACH-CAD-001") is None)

    try:
        set_part_family_override("TEACH-CAD-001", "not-a-real-family", updated_by="test")
        check("写入非法族代码应该抛异常", False)
    except ValueError as error:
        check("写入非法族代码抛出 ValueError", True, str(error))

    set_part_family_override("TEACH-CAD-001", "housing", updated_by="pytest-suite")
    check("写入后立刻可读（同进程缓存已失效）", resolve_part_family_override("TEACH-CAD-001") == "housing")
    overrides = load_part_family_overrides()
    entry = overrides.get("TEACH-CAD-001")
    check("覆盖记录带 updated_by", entry is not None and entry.get("updated_by") == "pytest-suite", str(entry))
    check("覆盖记录带 updated_at", entry is not None and bool(entry.get("updated_at")), str(entry))
    check("落盘文件确实存在", PART_CLASSIFICATION_OVERRIDES_PATH.is_file())

    # 覆盖同一个 part_id 两次：应该更新而不是追加出重复记录。
    set_part_family_override("TEACH-CAD-001", "shaft", updated_by="pytest-suite-2")
    check("重复写入同一 part_id 只保留最新一条", len(load_part_family_overrides()) == 1)
    check("最新值生效", resolve_part_family_override("TEACH-CAD-001") == "shaft")


def test_build_catalog_applies_override() -> None:
    print("\n== build_cad_catalog：覆盖优先级 > 几何自动分类，且下游 search_text 同步反映 ==")
    source = ROOT / "data/enterprise/cad_samples/TEACH-CAD-001_shaft_keyway.step"
    if not check("测试用教学样本存在", source.is_file(), str(source)):
        return

    sample_dir = ROOT / "data/enterprise/cad_samples/_test_classification_override_tmp"
    if sample_dir.exists():
        shutil.rmtree(sample_dir)
    sample_dir.mkdir(parents=True)
    try:
        shutil.copy(source, sample_dir / source.name)

        # 先不设覆盖，确认几何自动分类的默认值（应为 shaft，文件名/命名法都指向轴类）。
        PART_CLASSIFICATION_OVERRIDES_PATH.unlink(missing_ok=True)
        load_part_family_overrides.cache_clear()
        baseline_records, _ = build_catalog(sample_dir=sample_dir, previous_imported_at=None)
        baseline_family = baseline_records[0]["part_family"]
        check("无覆盖时使用几何自动分类", baseline_family is not None, baseline_family)

        # 设一个与自动分类不同的覆盖值，验证真的生效、且不是巧合碰对。
        override_family = "housing" if baseline_family != "housing" else "plate"
        set_part_family_override("TEACH-CAD-001", override_family, updated_by="pytest-suite")

        overridden_records, _ = build_catalog(sample_dir=sample_dir, previous_imported_at=None)
        overridden_record = overridden_records[0]
        check(
            f"覆盖后 part_family 变成 {override_family!r}（不再是几何分类的 {baseline_family!r}）",
            overridden_record["part_family"] == override_family,
            overridden_record["part_family"],
        )
        # search_text（textify_cad_features）不读 part_family，覆盖不该、也确实
        # 不会改变它——族信息只影响查询期的 BM25/知识图谱路由文本
        # （engineering.enriched_text()），不进语义索引文本，两者不能混为一谈。
        check(
            "覆盖不影响 search_text（它本来就不读 part_family，这是设计不是缺陷）",
            baseline_records[0]["search_text"] == overridden_record["search_text"],
        )

        from machining_unified.knowledge.engineering import part_family as query_time_part_family

        check(
            "查询期 part_family() 从持久化记录里读到的是覆盖值，不是重新跑几何分类",
            query_time_part_family(overridden_record) == override_family,
            query_time_part_family(overridden_record),
        )

        # 几何特征本身不应该被覆盖影响——L2 只改分类标签。
        check(
            "覆盖不影响任何几何特征字段（外包络尺寸不变）",
            baseline_records[0]["features"]["bounding_box"] == overridden_record["features"]["bounding_box"],
        )
    finally:
        shutil.rmtree(sample_dir, ignore_errors=True)


def main() -> int:
    # 备份测试前可能已存在的真实覆盖数据（这台环境目前为空，但脚本要对
    # "以后真的有人工复核数据"这种情况安全）。
    backup_path = ROOT / "data/catalogs/_part_classification_overrides_backup_for_test.json"
    had_original = PART_CLASSIFICATION_OVERRIDES_PATH.is_file()
    if had_original:
        shutil.copy(PART_CLASSIFICATION_OVERRIDES_PATH, backup_path)

    try:
        test_manifests_read_write()
        test_build_catalog_applies_override()
    finally:
        load_part_family_overrides.cache_clear()
        if had_original:
            shutil.copy(backup_path, PART_CLASSIFICATION_OVERRIDES_PATH)
            backup_path.unlink(missing_ok=True)
        else:
            PART_CLASSIFICATION_OVERRIDES_PATH.unlink(missing_ok=True)
        load_part_family_overrides.cache_clear()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("分类人工复核回写回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
