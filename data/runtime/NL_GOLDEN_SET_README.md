# 自然语言/文字检索黄金集标注说明

本文件说明 `nl_golden_set.json` 的标注格式。这个文件本身是**评测骨架**
（工业化计划 Q5），不是黄金集——真正的标注数据需要懂业务的工程师来填
（工业化计划 Q1/N5），本骨架的作用是"标注一旦到位，立刻能跑出可信、
可分层的准确率数字"。

## 文件位置与格式

```
data/runtime/nl_golden_set.json
```

```json
{
  "queries": [
    {
      "query": "45钢的传动轴",
      "expected_part_ids": ["TEACH-CAD-001"],
      "query_type": "material",
      "negative_part_ids": []
    }
  ]
}
```

## 字段说明

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `query` | 字符串 | 是 | 一条真实自然语言/文字查询，越接近工程师实际打字的方式越好，不要为了凑数编造不自然的句子 |
| `expected_part_ids` | 字符串数组 | 是，至少 1 个 | 这条查询应该命中的零件图号（`part_id`，与 CAD 目录里的值完全一致）。可以有多个——比如同一种标准件在库里有多条记录都算对 |
| `query_type` | 枚举 | 是 | 五选一：`part_id`（按图号查）、`material`（按材料/表面处理查）、`category`（按零件类别/名称查）、`shape`（按形状/几何特征描述查）、`function`（按功能/用途描述查）。**这是定位短板的解剖刀**——分层报告靠这个字段分组，标错类型会让报告失去诊断意义 |
| `negative_part_ids` | 字符串数组 | 否，默认 `[]` | 明确**不应该**被当作正确答案返回的零件，通常是容易和期望零件混淆的近似件。别省略这个字段——它是调参方向的关键：Recall 低说明召回不够（该扩大候选/调权重），负例命中高说明排序或过滤出了问题（该收紧候选/加约束），两者要用不同的方法调，混在一起看不出该往哪个方向改 |

## 标注建议

- **优先标注真实查询习惯**，不是"我觉得应该怎么问"——如果有真实的用户查询日志，从那里挑；没有的话，找一线工程师实际口述几条，比自己编的更接近真实分布。
- **五种 `query_type` 尽量都覆盖到**，不要全部堆在一种类型上——`part_id` 类查询通常最容易命中（图号快速通道），`material`/`function` 类通常最难，分层报告的价值就在于把这个差异摆出来，而不是被一个笼统的整体数字盖住。
- **`expected_part_ids` 要基于真实检索目标**，不是"随便选一个看起来像的"——标注前建议先在系统里手动搜一遍确认这个图号真实存在、且确实是这条查询该指向的零件。
- 每次改动检索逻辑（打分权重、索引文本、翻译层 prompt）前后，都应该跑一次
  `scripts/replay_nl_golden_set.py`，把指标变化写进提交说明——这是 Q5 存在的
  全部意义：让"这次改动是不是让检索变好了"从主观判断变成可以引用的数字。

## 如何运行回放

```powershell
# 空集/未创建 nl_golden_set.json 时也能正常运行，输出空报告（骨架自验证用）
.\.venv\Scripts\python.exe scripts\replay_nl_golden_set.py

# 正式标注到位后
.\.venv\Scripts\python.exe scripts\replay_nl_golden_set.py --path data\runtime\nl_golden_set.json

# 数据量大时跳过 NL 分支（避免大量 DeepSeek 调用产生的网络开销/费用）
.\.venv\Scripts\python.exe scripts\replay_nl_golden_set.py --no-nl-branch
```

schema 不合法时脚本会报错并说明具体哪里不满足（缺字段/类型不对/`query_type`
不在五个枚举值内），不会跑出一份看似正常、实则基于错误数据的报告。
