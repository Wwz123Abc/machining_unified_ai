"""身份检索黄金集回放（工业化计划 I3）。

不是另一套评测框架——与 Q5（``golden_set.py``）同一个设计思路："先立尺子，
再谈准确度"，只是这把尺子专门量 I1/I2 的"找一样"是否可靠，量的对象也不同：
Q5 量的是文字查询到零件的 Recall/MRR；这里量的是"指纹冲突组里，哪些是
真孪生（该被 identity 区召回）、哪些是假阳性（不该被召回）"，用
``retrieve_verified_identical_cad``（L0+L1）直接测，不需要文字翻译层。

ground truth 是三态，不是二态：``true_twin``/``false_positive``/``unlabeled``。
``unlabeled`` 是骨架阶段的诚实占位——27 组指纹冲突里，只有计划文档已经
明确认定的 3 组（2 真孪生 + 1 假阳性）现在能标，其余 24 组需要 I2 做归一化
几何验证或人工打开 STEP 比对才能下判断，不能在骨架阶段替 I2 编一个判定。
回放指标只统计已标注的组，``unlabeled`` 单独计数、不假装成"通过"或"失败"。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

Label = Literal["true_twin", "false_positive", "unlabeled"]


class IdentityGroup(BaseModel):
    part_ids: list[str] = Field(min_length=2)
    label: Label
    note: str = ""


class IdentityGroundTruth(BaseModel):
    groups: list[IdentityGroup] = Field(default_factory=list)


def load_identity_ground_truth(path: Path) -> tuple[IdentityGroundTruth, str | None]:
    """加载身份 ground truth；文件不存在返回空集（不是错误），
    与 Q5 的 ``load_golden_set`` 同一个"骨架先能跑，标注随后补"的约定。
    """

    if not path.is_file():
        return IdentityGroundTruth(groups=[]), None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        return IdentityGroundTruth(groups=[]), f"{path} 不是合法 JSON：{error}"
    try:
        return IdentityGroundTruth.model_validate(payload), None
    except ValidationError as error:
        return IdentityGroundTruth(groups=[]), f"{path} 不满足身份 ground truth schema：{error}"


def evaluate_identity_retrieval(ground_truth: IdentityGroundTruth) -> dict[str, Any]:
    """对每个已标注组跑一遍真实 ``retrieve_verified_identical_cad``，统计召回/误报。

    - ``true_twin`` 组：组内每个成员分别作查询，检查 identity 区是否召回了
      组内其余全部成员（有向对统计，与 I1 的 62/62 验收同一个统计口径）。
    - ``false_positive`` 组：同样发起查询，检查 identity 区**不应该**召回
      组内其它成员。
    - ``unlabeled`` 组不参与指标计算，只计数，提醒"还有多少组等复核"。

    调用的是 ``retrieve_verified_identical_cad``（L0 指纹 + L1 归一化几何
    验证），不是 L0-only 的 ``retrieve_identical_cad``——这把尺子要量的是
    "I1+I2 合起来到底做到了多少"，只测 L0 会测不出 L1 有没有生效。
    """

    # 延迟导入：避免这个纯粹的评测模块被简单地拿来做 schema 校验时，
    # 也被迫拉起 CAD 目录/BGE 等重量级依赖。
    from machining_unified.cad.retrieval import load_cad_catalog, retrieve_verified_identical_cad

    by_id = {str(record["part_id"]): record for record in load_cad_catalog()}

    twin_expected = 0
    twin_recalled = 0
    twin_missing: list[tuple[str, str]] = []
    fp_checked = 0
    fp_false_positive = 0
    fp_offenders: list[tuple[str, str]] = []
    skipped: list[str] = []
    unlabeled_count = 0

    for group in ground_truth.groups:
        if group.label == "unlabeled":
            unlabeled_count += 1
            continue
        records = []
        for part_id in group.part_ids:
            record = by_id.get(part_id)
            if record is None:
                skipped.append(part_id)
                continue
            records.append(record)
        if len(records) < 2:
            continue

        if group.label == "true_twin":
            for record in records:
                others = {r["part_id"] for r in records} - {record["part_id"]}
                hit_ids = {item["part_id"] for item in retrieve_verified_identical_cad(record, top_k=50)}
                twin_expected += len(others)
                twin_recalled += len(others & hit_ids)
                for missing_id in others - hit_ids:
                    twin_missing.append((record["part_id"], missing_id))
        else:  # false_positive
            for record in records:
                others = {r["part_id"] for r in records} - {record["part_id"]}
                hit_ids = {item["part_id"] for item in retrieve_verified_identical_cad(record, top_k=50)}
                fp_checked += 1
                if others & hit_ids:
                    fp_false_positive += 1
                    for offender_id in others & hit_ids:
                        fp_offenders.append((record["part_id"], offender_id))

    return {
        "true_twin": {
            "expected_pairs": twin_expected,
            "recalled_pairs": twin_recalled,
            "recall": round(twin_recalled / twin_expected, 4) if twin_expected else None,
            "missing": twin_missing,
        },
        "false_positive": {
            "checked": fp_checked,
            "false_positive_count": fp_false_positive,
            "false_positive_rate": round(fp_false_positive / fp_checked, 4) if fp_checked else None,
            "offenders": fp_offenders,
        },
        "unlabeled_group_count": unlabeled_count,
        "skipped_part_ids": skipped,
    }


__all__ = ["IdentityGroup", "IdentityGroundTruth", "load_identity_ground_truth", "evaluate_identity_retrieval"]
