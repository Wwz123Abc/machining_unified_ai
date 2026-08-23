# 身份检索 ground truth 标注说明

本文件说明 `identity_ground_truth.json` 的格式，供 **I2（L1 归一化几何验证）**
把 `unlabeled` 组逐一改判为 `true_twin` 或 `false_positive`。这份文件由
**I3 建骨架时创建**（工业化计划），当时只标了计划文档里已经明确认定的
3 组，其余 24 组的判断需要 I2 的归一化几何验证结果，或人工打开两份 STEP
文件目视比对后填入。

## 文件位置与格式

```
data/catalogs/identity_ground_truth.json
```

```json
{
  "groups": [
    {
      "part_ids": ["110021025401-J-CRB06-D65-NM", "怡合达 J-CRB06-D65-NM"],
      "label": "true_twin",
      "note": "计划文档已确认：客户编码/供应商型号，同一物理零件的不同副本"
    }
  ]
}
```

## 字段说明

| 字段 | 说明 |
|---|---|
| `part_ids` | 一组强指纹全等的零件图号（`retrieve_identical_cad` 已经把它们判定为"候选身份相同"），至少 2 个 |
| `label` | 三选一：`true_twin`（确认是同一物理零件的不同副本/图号）、`false_positive`（确认是两个不同零件，只是恰好在可测量维度上撞了指纹）、`unlabeled`（还没判断，骨架阶段的默认值） |
| `note` | 判断依据，写清楚为什么这么判——`unlabeled` 组填"待 I2 人工复核" |

## 27 组的当前状态（I2 全量普查 + 用户裁决后，2026-08-19）

- 26 组 `true_twin`：`110021025401-J-CRB06-D65-NM`/`怡合达 J-CRB06-D65-NM`（客户编码 vs 供应商型号）、`IMU180-222-037`/`IMU180-222-038`（连续图号对）、其余 23 组为 I2 归一化几何验证判定通过 + **1 组用户裁决**（`自制4-0-66m-Z08-50-028-0---080-50-12-A1-2`/`拖链模拟2`：三种独立方法证实几何上确实近乎相同——指纹全等、Chamfer 0.0058 比真孪生典型值更小、三角网格三角形数完全相同 1044=1044——用户 2026-08-19 按"找一样"需求裁决改标 true_twin，语义角色区分交给图号/命名线索，不进几何身份判定）
- 1 组 `false_positive`：`IMU182-100-003`/`IMU182-100-004`（I2 普查新发现：指纹全等但归一化 Chamfer 0.131 与不相关件同量级，L1 正确挡在 identity 区外）
- 0 组 `unlabeled`（全部给出判定）

## I2 如何复核一组 `unlabeled`

1. 打开 `data/enterprise/cad_samples/` 下对应的两个（或多个）STEP 文件，目视比对形状/孔位/倒角是否真的一致；
2. 如果 I2 的归一化几何验证（质心归零 + 方向对齐 + 尺度归一后的逐面比对/Hausdorff 距离）已经跑出"验证通过/未通过"的结论，直接用那个结论；
3. 把对应组的 `label` 从 `unlabeled` 改成 `true_twin` 或 `false_positive`，`note` 写清楚判断依据（不要留空，也不要写"看着像"这种无法复核的理由）；
4. 改完跑一遍回放，确认指标按预期变化：

```powershell
.\.venv\Scripts\python.exe scripts\replay_identity_golden_set.py
```

## 验收口径（与 §4.10 I3 行一致）

- `true_twin` 组：identity 区应该召回组内其余全部成员（Recall = 100%）；
- `false_positive` 组：identity 区**不应该**召回组内其它成员（误报率 = 0%）——
  这一条在 I1 单独跑时**做不到**（I1 只做候选身份，不做身份证明，见 I1/I2
  的职责边界），必须等 I2 的归一化几何验证接入 identity 检索链路后才能达标；
- `unlabeled` 组不计入指标，只计数，提醒还有多少组没有定论。
