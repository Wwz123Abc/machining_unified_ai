# 3D 机械检索系统 — 企业级 / 工业化实施计划

> 状态：规划文档 · 进度追踪中（2026-08-17 建立追踪体系）
> 适用范围：将当前"试点放行"的模型检索系统（508 模型 / 双 Chroma 库 / Streamlit 单进程）
> 提升到企业生产系统（全员使用、万级零件、接 PLM、有安全合规要求）的完整路径。
> 本计划不改变检索算法主线（已达标），重心是安全、数据治理、可观测、部署形态四件事；
> 2026-08-17 增补第五件事：**自然语言检索（N 组，LLM 函数调用）**——产品能力增强，
> 与工业化四件事正交，对应《3D机械模型分类检索系统调研与自然语言检索实现方案》第五部分。

---

## 0. 使用说明（标记规则）⚠️ 先读这里

本文件是**进度追踪表**：每一项工作都带一个状态标记，**完成一项，标记一项**。

### 标记规则

| 标记 | 含义 | 用法 |
|---|---|---|
| `⬜` | 未开始 | 默认状态，无需改动 |
| `🟡` | 进行中 / 部分完成 | 开始动手时改为 `🟡`；部分完成时在「完成日期」列写明已做到哪一步 |
| `✅` | 已完成 | **全部完成并通过验收**后改为 `✅`，并在「完成日期」列写 `yyyy-mm-dd`（+ 一行验收结果，可写实测数据） |

### 约定

1. **按 §5 的阶段顺序推进**，但每项的状态以 §4 工作项表为准（§5 只排顺序，不重复记状态）。
2. 一项"完成"的定义 = 该工作项「验收」列的标准达成（不是"代码写完了"，是"验收过了"）。
3. 每完成一项，顺手更新顶部「进度总览」的计数（或至少保证 §4 标记正确，总览我审查时会重新统计）。
4. 完成后叫我审查：我会独立复验该工作项的验收标准，通过才在 §8 审查记录里确认；**未达验收标准会打回**，不打勾。
5. 标记为 `✅` 后又发现缺陷 → 改回 `🟡` 并注明原因，不能保留已完成状态。

---

## 0.1 进度总览（随时可看）

**总计 37 项 ｜ 已完成 23 ｜ 进行中 3 ｜ 未开始 10 ｜ 已移除 1**

| 分组 | 总项 | ✅ 已完成 | 🟡 进行中 | ⬜ 未开始 | 分组说明 |
|---|---|---|---|---|---|
| D 数据治理 | 6 | 4 | 0 | 2 | D1/D2/D4/D6 已完成；D5 需要企业 BOM 数据，D3 待排期 |
| O 可靠性与可观测 | 6 | 6 | 0 | 0 | **全部完成**（O1/O2/O3/O4/O5/O6） |
| Q 质量体系收尾 | 5 | 1 | 1 | 2 | Q5（黄金集回放骨架）已完成；Q3（nightly 全量档+趋势看板）曾完成并通过复验，**2026-08-19 按用户要求整体移除**（不计入已完成，见 §4.5 Q3 行）；Q4 Chrome 已人工确认，Edge/Firefox 待办；Q1/Q2 需要人工标注/真实照片 |
| M 产品化 | 4 | 3 | 0 | 1 | M1（近似件报告）/M2（PLM/ERP 连接器）/M4 已完成；M3 需要 D5 数据 |
| N 自然语言检索 | 6 | 4 | 1 | 1 | N1（LLM 翻译层）/N3（结构化查询接线）/N4（对话追问与重排）/N6（确定性命中不被类别过滤，Q5 首测发现的缺陷修复）已完成；N2（分类树）机制完成、数据来源缩水为自建种子表，维持 🟡；N5（需人工标注黄金集，同 Q1）未开始 |
| L 目录浏览与零件筛选 | 7 | 2 | 1 | 4 | L1（缩略图+组合筛选，实测全库 2.83s < 5s 预算）/L2（分类人工复核回写，覆盖优先级 > 几何分类）已完成；L4（外购件二级类别批量识别，2026-08-21 完成①批量归类，实测 63 个外购件中 25 个可信归类、38 个如实标未识别；②两级分类树导航待 L3 落地后再接线）🟡；L3（市面逻辑布局）未开始；L5/L6/L7（分类黄金集与基线→几何特征工程→轻量 ML 分类器+主动学习闭环）2026-08-19 新增未开始，L7 需评估新增 `scikit-learn` 依赖 |
| I 3D 精确检索（找一样） | 3 | 3 | 0 | 0 | 2026-08-19 新增，高优先级，**现已全部完成**。I1（L0 强指纹身份过滤+分界）已完成，独立复现 27 组/62 件基线后 62/62 召回实测通过；I3（身份黄金集）已升级为全量：27 组冲突对全部给出判定（0 组待复核），工具与趋势看板接线均验证通过，标 ✅；I2（L1 归一化几何验证）已实现并接入查询期，普查发现 1 组新假阳性 IMU182-100-003/004 并被正确击杀；曾悬置的 1 组案例（自制4↔拖链模拟2）经三种独立方法证实几何上确实（近乎）相同、任何纯几何方法都无法区分，用户 2026-08-19 裁决改标 true_twin（按"找一样"需求几何一致即视为同一，语义角色区分交给图号/命名线索），I2 验收闭环标 ✅。QA 第十二轮独立复验通过（含独立重算 Chamfer 与回归全绿），详见 §8 |

> 2026-08-17 续五：按审查结论指示的"D3/D6/M4 无外部依赖可继续推进"，完成
> M4（断崖截断比例外置化，纯代码）与 D6（数据血缘字段，含对生产 508 条
> 数据的迁移）。M4 的验证方式是构造一份分数序列，证明改配置真的改变截断
> 位置；D6 的 `imported_at` 是这批工作里唯一有真实"延续"行为逻辑的字段，
> 用真实 STEP 文件跑两次构建证明重建目录不会刷新已有记录的首次导入时间。
> D 组还剩 D3（增量索引管道），是这批里唯一涉及"不停服写入正在被读取的
> 向量库"这类需要格外小心验证的改动，单独处理。

> 2026-08-17 续四：完成 O1 最后一块——真实告警投递（`alert_delivery.py`，Slack 兼容
> webhook，环境变量配置，未配置时优雅跳过）。用真实本地 HTTP 服务器（不是 mock）
> 证明投递机制确实发出网络请求、对端确实收到内容。判定 ✅ 的边界：投递机制本身
> 端到端证明有效，但这台环境没有配置任何真实的通知目的地、也没有定时任务周期性
> 触发——这是部署时配置（一个环境变量 + 一条计划任务），不是代码缺口，与 O5 用
> "负载测试通过"而非"已在生产运行"作为判定标准一致。**O 组（可靠性与可观测）
> 至此全部完成**。同时修了两处复验中被指出的小问题：`test_api_service.py` 的
> 任务完成断言消息文案矛盾、10 并发验收标准补充"仅在机器空闲时成立"的说明，
> 避免以后在共享负载的 CI 环境里把偶发超时误判成产品回归。

> 2026-08-17 续三：完成 O5（服务化）。技术路线先征询用户意见（新增 FastAPI 依赖 vs
> 零依赖手写 ASGI），用户选定前者，`pip install --dry-run` 确认零版本冲突后落地。
> 过程中两次被真实并发实测推翻、两次真实修复（单 worker GIL 争用导致 p95 不达标 →
> 改多 worker；多 worker 首次预热覆盖不全导致 p95 反而更差 → 改成每个 worker 启动时
> 都真实预热一次；图片检索异步任务用进程内内存字典存状态，在多 worker 下轮询会被
> 分到没见过这个任务的 worker、误判 404 → 改成落盘任务状态文件），两次都不是理论
> 推演，是实测复现后诊断出的真实缺陷。O 组（可靠性与可观测）在本轮全部跑完了
> 无外部依赖的部分，只剩 O1 卡在没有 Prometheus/告警渠道这一个硬依赖上。

> 2026-08-17 补充执行：D1/D2/O3/O4 四项按 §5 第 1 阶段顺序推进并验收通过，详见各自「完成日期」列与 §8。
> S1-S4（需要真实 LDAP/SSO/反向代理）、P1-P4（需要 5000+ 零件样本或 GPU 预算）、
> Q1/Q2（需要人工标注黄金集或真实零件照片）、M1-M4（前置项未就绪）本轮未动，
> 不是遗漏，是缺少这些项目本身要求的外部依赖（见 §7）。
> ✅ 2026-08-17 审查确认：D1/D2/O3/O4 已经 QA 独立复验通过（详见 §8），完成标记有效，无需回退。
> 2026-08-17 续：按审查结论指示的"下一批可立即推进项"，又完成 D4（体积/更新时间字段，
> 含对生产 508 条数据的真实回填）与 O6（知识图谱后台异步预热）。两项均无外部依赖，
> D4 对生产目录的写入已备份 + 冒烟测试 + 全量执行 + 全套回归验证；O6 未改动
> `expand_part_relations` 的同步语义，只在 UI 渲染路径加了"未就绪则跳过"的分支，
> R2 门禁复跑确认未受影响。这两项同样是实现者自证完成，尚待独立复验。
> ✅ 2026-08-17 审查确认：D4/O6 已经 QA 独立复验通过（详见 §8），完成标记有效，无需回退。
> 2026-08-17 续二：按审查结论指示的"O1/O2 可继续推进"，完成 O2（健康检查脚本，✅）；
> O1（指标与告警）故意只标 🟡——指标采集、缓存命中率、告警阈值判断逻辑全部做完并测试，
> 但真正的"告警"字面意思是"有人被通知到"，这个环境没有 Prometheus 也没有任何通知渠道，
> 写一个永远发不出去的判断函数不能算完成这一项。留到有真实告警目的地时把
> `evaluate_alerts()` 的返回值接上去即可，函数本身已经是成品。
> ✅ 2026-08-17 审查确认：O2 完成标记有效；O1 维持 🟡（新增缺陷：`test_metrics.py` 第 5 组
> 在中文 Windows 下 subprocess GBK 解码崩溃，需修复后复跑全绿才能标 ✅，详见 §8）。

> 统计规则：`✅` 计数以 §4 工作项表状态列为准；审查时我会核对总览与明细是否一致。

---

## 1. 现状基线（2026-08-17 实测快照）

### 1.1 数据

| 项 | 值 |
|---|---|
| CAD 目录 | 508 条（24 教学 + 484 装配拆解件），`part_id` 唯一 |
| 向量库 | `cad_semantic` 508 / `multimodal` 508（CLIP 纯几何八视角，内部粗召回用） |
| 拆解台账 | `decomposed_parts.json` 484 条，跨装配复用 138，来源装配 13 个 |
| 设计属性 | 仅 3/508（0.6%）有材料标注——业务价值核心未激活 |

### 1.2 质量（回归层全绿）

- 门禁 R1 自检索候选覆盖率 100%；R2 复用件事实边 138/138；R3 KG 磁盘缓存命中 0.019s；R4 图号置顶覆盖率 501/508（98.6%）。
- 质量层 27 项指标记录在案：同装配共现提升度平均 5.80x；文本三族（轴/板/箱体）3/3；STEP 生产路径自检索 30/30；图片自检索 6/6。
- 已知限制（有登记无阻塞）：属性查询零命中（基线）；图片检索新图 14~34s；KG 冷构建 55~90s（磁盘缓存兜底）。

### 1.3 工程基线

- 原子重建索引、只读完整性检查、JSON 结构化日志、异常收窄原则、三级磁盘缓存模式（进程→磁盘→重算）已统一。
- 试点放行状态：🟢（内网 + 白名单 ≤10 人 + 结果人工复核）。

---

## 2. 总体判断

**检索算法已达标（甚至超出同规模产品），工业化的差距在系统能力，不在算法。**

> 代码只占三成，系统能力占七成。先补齐"企业敢把核心零件库数据交给你的理由"，
> 再谈算法增强。四个一票否决级/高优先级缺口：安全与审计、数据治理、可靠性与可观测、部署形态。

---

## 3. 工业化验收标准（目标定义）

达成以下全部条件，视为"企业生产系统"：

1. 零件数据资产化：schema 版本化、台账规则版本化、增量更新不停服、字段（体积/更新时间）完整、来源可追溯。
2. 运行可观测：健康检查、延迟/失败/缓存命中指标、告警、备份与恢复演练、故障注入测试。
3. 检索准确率可证明：人工黄金评测集 200+ 条 + nightly 全量档 + 质量指标时间序列。
4. 业务价值兑现：设计属性覆盖主力装配 ≥30%；近似件/重复件报告可用。
5. 自然语言检索可用（2026-08-17 增补）：LLM 函数调用翻译层 + 分类树/同义词数据层
   已接入现有引擎；50-100 条自然语言评测集 Recall@K/MRR 有基线并进质量层记录。
6. （2026-08-18 范围调整：原"鉴权/权限/审计"与"万级压测/ANN"两条验收标准随 S/P 两组任务一并移除——
   系统定位为内部检索工具，不做企业多用户安全体系与万级规模扩展。）

---

## 4. 差距与工作项（**状态以此处为准**）

### 4.2 数据治理（数据资产化）

| 状态 | # | 工作项 | 涉及 | 要点 | 验收 | 重建索引 | 完成日期 |
|---|---|---|---|---|---|---|---|
| ✅ | D1 | 台账规则版本号落盘 | `decompose_assembly_step.py`、`../data/catalogs/decomposed_parts.json` | `rule_version` 写入台账；`check_databases` 校验存在 | 换机器重拆后数字可归因 | 否（下次拆解时） | 2026-08-17：`DECOMPOSITION_RULE_VERSION=1` 已写入 `decompose()` 返回的台账 summary；`manifests.decomposed_parts_rule_version()` 单独读取（因为 `load_decomposed_parts()` 按 part_id 重建索引会丢弃顶层字段）；面板与 `check_databases.py` 均已接线。当前生产台账是旧脚本写的、暂无此字段，`check_databases.py` 打印非阻断提示而非报错——**不强制立即重拆现有 508 条数据**，字段会在下次真实拆解时自动生效，这是刻意的低风险选择（避免为一个字段触发全量重建）。 |
| ✅ | D2 | 目录 schema 版本化 | `build_cad_catalog.py`、`cad_models.json`、新增 `../scripts/migrate_catalog_schema.py` | `schema_version` 字段 + 迁移脚本（新增字段走迁移而非全量重建） | 加"体积"字段不动索引 | 否（迁移） | 2026-08-17：目录文件本身是裸 JSON 数组（无顶层元数据包裹），改成顶层包裹是破坏性变更，因此版本号打在**每条记录**里，纯新增字段，向后兼容。写了 `migrate_catalog_schema.py`（增量补字段，不重新解析 STEP，原子写入），已实际对生产目录跑过：`--dry-run` 确认 508/508 需要迁移 → 落盘 → 逐条比对确认除 `schema_version` 外字节完全一致 → `check_databases.py`/`test_retrieval_gates.py`（R1-R4 全绿）/`test_data_status.py` 全部复跑通过。 |
| ⬜ | D3 | 增量索引管道 | `../scripts` 新增 | 新 STEP → 目录增量 → Chroma upsert | 加 10 个模型不停服 | 增量 | |
| ✅ | D4 | 体积/更新时间字段 | `cad/extraction.py`、`build_cad_catalog.py`、`dto.py`、`cad/retrieval.py`、`services/model_search.py`、`ui/retrieval_components.py`，新增 `../scripts/backfill_volume_and_timestamp.py` | OCP `BRepGProp.VolumeProperties_s` 计算体积；目录构建写更新时间 | 结果卡片显示更新时间与体积 | 是（一次全量，已执行） | 2026-08-17：`compute_volume_mm3()` 新增为公共函数（`_extract_with_ocp` 与回填脚本共用，避免重复实现）；`build_cad_catalog.py` 起 `CATALOG_SCHEMA_VERSION` 升到 2（新记录自动带两个字段）；专门写了回填脚本处理**已存在**的 508 条生产数据——与 D2 的纯字段搬运不同，体积需要真的重新读一遍 STEP，因此单独成脚本（不进 `migrate_catalog_schema.py`）。执行前备份生产 `cad_models.json`，先 `--limit 5` 冒烟（真实落盘验证：其余 503 条字节不变）后再跑全量（后台任务，508/508 成功、0 失败、实测仅 84.6 秒——比预期的全量特征重提取快得多，因为回填脚本只做体积计算，不重跑完整提取流水线）。DTO 链路（`GeometryHit.volume_mm3`/`updated_at`，默认 `None` 向后兼容）、几何结果卡片展示（体积换算成 cm³ + 更新日期）、`check_databases.py` 新增覆盖率探测，全部验证：`check_databases.py` OK、`test_retrieval_gates.py`（R1-R4 全绿）、`test_upload_flows.py`、`test_data_status.py` 全部复跑通过；端到端确认 `search_by_step` 返回的 `GeometryHit` 携带真实体积与时间戳。 |
| ⬜ | D5 | 设计属性数据工程（业务价值核心） | `../data/catalogs/part_manifest.json`、`manifests.py` | 主力装配材料/表面处理/热处理/公差回填 | 属性覆盖 ≥30% 主力装配；门禁 Q2 属性查询转正 | 是 | |
| ✅ | D6 | 数据血缘 | `build_cad_catalog.py`、`../scripts/migrate_catalog_schema.py`、`../scripts/check_databases.py` | 目录记录 `imported_by/imported_at/assembly_of` | 可追溯每个零件来源 | 是（随下次重建；本次已迁移生产数据） | 2026-08-17：`CATALOG_SCHEMA_VERSION` 升到 3。三个字段各自的真实性边界写清楚——`imported_by` 诚实回答"哪个脚本写的"（项目没有用户/鉴权系统，编不出"谁"）；`assembly_of` 只从拆解台账（`knowledge/manifests.load_decomposed_parts()` 的 `origin_assembly`，XCAF 产品树遍历得到的事实）取值，不用目录路径分组的启发式猜测顶替事实，没被拆解过的教学/单模型保持 `None`；`imported_at` 是这次工作里唯一有真正行为逻辑的字段——重建目录时从旧目录按 part_id **延续**首次导入时间，不会因为重跑 `build_cad_catalog.py` 就被刷新成"现在"（否则它就是 `updated_at` 的重复品，没有存在意义），`main()` 新增 `_load_previous_imported_at()` 承担这个延续逻辑。对已存在的 508 条生产记录，`imported_at` 只能诚实填"这次迁移运行的时间"（开始追踪的时间），不能编造更早的假历史——这一点在代码注释和本行都写明，避免以后被误读成"这就是真实的历史导入时间"。执行：备份 → `migrate_catalog_schema.py` 全量执行（508/508，纯字段搬运不需要重新解析 STEP）→ 逐条比对确认除新字段外字节完全一致 → 数字核对与已知事实吻合（`assembly_of` 非空 484 条、`None` 24 条，精确对应 CLAUDE.md 记录的"484 条拆解件 + 24 条教学/单模型"基线）。新增 `../tests/test_catalog_lineage.py`（10 项，用真实 STEP 教学样本在项目内的临时目录跑两次 `build_catalog()`，证明 imported_at 延续逻辑对老记录生效、对新记录不误延续、`updated_at` 照常刷新）；`check_databases.py` 新增覆盖率探测。`check_databases.py`/`test_retrieval_gates.py`（R1-R4）/`test_upload_flows.py` 全部复跑通过。 |

### 4.3 可靠性与可观测

| 状态 | # | 工作项 | 涉及 | 要点 | 验收 | 重建索引 | 完成日期 |
|---|---|---|---|---|---|---|---|
| ✅ | O1 | 指标与告警 | 新增 `../machining_unified/observability/metrics.py`、新增 `../machining_unified/observability/alert_delivery.py`、`../scripts/metrics_snapshot.py`、`../app.py` 三条查询分支接线 | 查询延迟 p95、失败率、缓存命中率、索引陈旧天数 | 延迟 p95>3s 告警 | 否 | 2026-08-17：指标采集本身做完了——按模式（STEP/文字/图片）记录延迟环形缓冲（200 样本）与成功/失败计数、知识图谱与图片检索网格两个磁盘缓存的命中率、CAD 目录陈旧天数；`evaluate_alerts()` 是可测试的纯阈值判断逻辑，`record_query()` 顺带把快照原子导出到 `../data/runtime/metrics_snapshot.json`（指标只存在于运行进程内存，外部脚本是另一个进程，必须靠这层导出才能看到）。`../tests/test_metrics.py` 验证百分位计算、失败率、缓存命中率、告警阈值触发/不触发、磁盘导出与 CLI 读回全部正确。
**2026-08-17 续（O5 完成后）**：补上最后一块——真实投递。新增 `alert_delivery.py`，读环境变量 `ALERT_WEBHOOK_URL`（Slack 兼容的传入 Webhook，POST `{"text": ...}`），配置方式与 `DEEPSEEK_API_KEY` 同一个模式：没配置就跳过（不报错、不阻塞），配置了但网络不通/对端超时/非 2xx 也不让调用方崩溃，只记录失败。**没有停在"写了 mock 测试就算数"**：`../tests/test_alert_delivery.py` 起一个真实的本地 `http.server`，`deliver_alerts()` 真的发出网络 POST，本地服务器真的收到、内容逐字比对——不是拿 mock 假装验证过。4 组场景全过：无告警不发请求、未配置目的地跳过、真实投递到本地服务器成功、目的地不可达时返回 `failed` 不崩溃。`../scripts/metrics_snapshot.py` 接线：读快照 → 评估阈值 → 有告警时调用投递。
**判定为 ✅ 的边界要说清楚**：投递机制本身端到端证明有效（真实网络请求、真实接收），但这台环境里没有配置任何真实的 Slack/企业微信/钉钉 webhook 地址，也没有定时任务周期性跑 `metrics_snapshot.py`——这两项是**部署时配置**（设一个环境变量 + 加一条 cron/计划任务），不是代码缺口，与 O5 判定"负载测试通过即完成"、不等于"已经在生产 24/7 跑"是同一个标准。 |
**2026-08-17 复验后修复两处**：① `test_metrics.py` 第 5 组在中文 Windows（GBK locale）下用 `subprocess.run(text=True)` 读子进程 stdout，子进程默认按系统 ANSI 代码页写中文输出，父进程按 UTF-8 解码必定 `UnicodeDecodeError`——用真实子进程复现确认后修复：子进程环境显式加 `PYTHONIOENCODING=utf-8` 强制其用 UTF-8 写 stdout，父进程再用 `encoding="utf-8"` 解码，两边必须同时改，只改一边仍会炸；只加 `encoding="utf-8"` 不改子进程环境这种"看起来对但实际验证会失败"的修法已经用真实子进程调用排除。② 采纳复验里指出的冷启动假阳性风险（首次查询含 BGE/CLIP 权重加载，实测能到 12+ 秒，会把 p95 顶穿阈值造成刚重启就误报）：`evaluate_alerts()` 新增 `min_latency_samples=10`，样本不足时跳过延迟告警（失败率告警不受影响，逻辑上不存在同类偏差）；新增用例验证单个慢样本不触发、样本数够了之后同样的慢延迟仍正常触发（不是"永久静音"）。测试套件扩到 18 项，全部复跑通过。**仍维持 🟡**——这两处修复解决的是测试代码缺陷和一个真实的调参问题，不改变"没有 Prometheus、没有真实告警投递渠道"这个卡住 ✅ 的根本原因。
**2026-08-17 O5 完成后追加**：O5 新增了 `GET /metrics` HTTP 接口（直接复用这里的 `snapshot()`/`evaluate_alerts()`，见 O5 完成日期列），这是 Prometheus 之类的采集器**可以去抓的标准形状**——但没有人接一个真正的 Prometheus 去抓它，也还是没有告警投递目的地，所以 O1 状态不变。这里只是把"卡住 ✅ 的那块石头"从"没有 HTTP 暴露方式"精确到只剩"没有采集器和投递渠道"，缩小了缺口，没有消除它。 |
| ✅ | O2 | 健康检查 | 新增 `../scripts/health_check.py` | `/healthz`：目录+两库+缓存可读 | 探活 5s 内响应 | 否 | 2026-08-17：**范围调整，需要记录**——Streamlit 本身没有暴露"应用级依赖是否可读"的 HTTP 接口（`/healthz`/`/_stcore/health` 实测只回一个 SPA 壳或纯"进程活着"，不检查目录/向量库）；加真正的 HTTP 路由需要先有 O5 的 FastAPI 服务壳。因此这次做的是编排层可直接 `exec` 消费的脚本（Docker `HEALTHCHECK`/k8s exec 探针的标准模式），只读检查目录+两套向量库可读且数量一致，KG 缓存状态作为诊断信息（不计入健康判定，冷启动没有它是正常状态）。实测响应 0.37~0.39 秒，远低于 5s 预算。`../tests/test_health_check.py`（6 项）覆盖正常场景与故意打断向量库目录后的故障场景，均正确判定。 |
| ✅ | O3 | 备份与恢复 | 新增 `../scripts/backup_data.py` | sqlite + 目录 + 台账备份脚本；季度恢复演练 | 演练通过并留档 | 否 | 2026-08-17：`backup` 子命令把目录/台账/清单 JSON + 两套 Chroma 向量库打成时间戳 zip（本地 `../data/backups`，已加入 .gitignore，不进仓库）；`verify` 子命令把归档解到临时目录、独立打开 Chroma、核对数量一致性，不触碰生产数据。已实跑一轮：备份 3.5MB/15 文件，verify 确认 508/508/508 一致。**留档说明**：这是恢复演练的自动化部分（归档完整性+可还原性），不是真正的"换机器灾难恢复"演练——那部分仍需人工按季度在独立机器上跑一次，脚本 docstring 里已注明。 |
| ✅ | O4 | DeepSeek 故障注入测试 | 新增 `../tests/test_deepseek_fault_injection.py` | 模拟超时/5xx，断言检索结果不受影响 | 故障注入用例全绿 | 否 | 2026-08-17：两组测试。① 配置级：monkeypatch `ChatOpenAI.__init__` 捕获构造参数，确认 `timeout=15.0`、`max_retries=1` 确实生效。② 故障注入级：monkeypatch `ChatOpenAI.invoke` 抛 `TimeoutError` 模拟 DeepSeek 超时，跑真实 AppTest 走 STEP 上传全流程，断言几何/语义结果仍非空、`explanation` 正确降级为 `None`、页面无未捕获异常。7 项全绿。 |
| ✅ | O5 | 服务化 | 新增 `../machining_unified/api/service.py`（FastAPI 薄壳）+ `../machining_unified/observability/health.py`（从 `../scripts/health_check.py` 拆出复用）+ `../scripts/run_api.py`（启动入口）+ 新增依赖 `fastapi==0.141.1` | 包 `search_by_*`；图片检索 14-34s 查询走异步任务 | 10 并发文字查询 p95<3s | 否 | 2026-08-17：技术路线征询用户后选定新增 FastAPI 依赖（而非零依赖手写 ASGI）；`pip install --dry-run` 确认 starlette/pydantic/anyio 均已由 streamlit/langchain 间接拉入，实测**零版本冲突，只新增这一个包**。接口：`GET /healthz`（复用 O2 同一份逻辑，不是重写）、`GET /metrics`（复用 O1 的 `snapshot()`/`evaluate_alerts()`）、`POST /search/text`（同步）、`POST /search/step`（同步，接文件上传）、`POST /search/image`（202 + `job_id`，图片检索走后台线程池，`GET /jobs/{job_id}` 轮询）。
**过程中两次被真实实测推翻、两次修复，都记录如实**：① 首次测 10 并发文字查询，单 worker 下 p95=4.76s，不达标——检索链路（BM25 打分、知识图谱遍历）是纯 Python CPU 计算，受 GIL 限制，10 个并发请求基本互相排队。改用 4 worker 进程（每进程独立 GIL）后**第一次尝试仍然失败、且更差**（p95=18.7s）：诊断出真正原因是只发了一次预热请求，只碰巧 warm 了 4 个 worker 里的 1 个，其余 3 个在真实并发流量里现场冷启动 BGE 模型；修法是在 FastAPI `startup` 钩子里让每个 worker 进程各自跑一次真实哑查询（`search_by_text("预热查询")`），确保接真实流量前全部预热完毕。修完后 4 worker 稳定复测两轮：p95=2.45s、2.25s，均达标。② 端到端测试图片检索异步任务时发现真实架构 bug：任务状态存在 `search_image` 请求处理进程的内存 dict 里，多 worker 部署下 uvicorn 负载均衡不保证同一 job_id 的提交与轮询落在同一 worker，轮询被分到"没见过这个 job_id"的 worker 时把"正在处理"误判成"job_id 不存在"（404），复现后确认是真实 bug 不是测试偶发。修法：任务状态改成落盘（`data/runtime/search_jobs/<job_id>.json`，原子写，与本计划其它磁盘缓存同一套模式），任意 worker 的 `GET /jobs/{id}` 都读同一份文件。
新增 `../tests/test_api_service.py`：拉起真实 4-worker 子进程（Windows 下清理用 `taskkill /T /F` 杀整棵进程树，`Popen.terminate()` 只杀父进程、worker 会变孤儿），覆盖 healthz/metrics/text/step/图片异步任务全流程/10 并发验收，21 项全部通过；服务退出后确认端口无残留监听、无孤儿进程。`compileall`/`check_databases.py`/`health_check.py`/`test_health_check.py`/`test_metrics.py`/`test_retrieval_gates.py`（R1-R4）/`test_upload_flows.py` 全部复跑无回归。 |
| ✅ | O6 | KG 后台异步构建 | `knowledge/engineering.py`、`ui/retrieval_components.py`、`../app.py` | 冷构建 55-90s 不阻塞首访 | 首访不等待冷构建 | 否 | 2026-08-17：**刻意不改** `expand_part_relations` 的同步语义——R2 门禁和其它服务端调用方依赖它总是返回完整正确的结果，不能被换成"还没准备好"的占位值。新增独立的探测/预热层：`knowledge_graph_cache_is_warm()`（只读探测）、`warm_knowledge_graph_cache_async()`（锁 + 记录已启动的 mtime，防止 Streamlit 每次重跑重复起线程）、`ensure_knowledge_graph_ready()`（就绪返回 True；未就绪触发后台线程并立即返回 False）。只有 UI 渲染路径（`render_graph_relations`）在未就绪时跳过 `expand_part_relations`、改显示"后台构建中，刷新可见"提示；`../app.py` 在启动时就调用一次，给后台构建争取比"用户点开第一张卡片"更长的准备时间。已验证（`../tests/test_kg_async_warm.py`，8 项全绿）：冷缓存下探测 <1ms 立即返回、重复调用不重复起线程、后台线程在 120s 内完成构建、就绪后 `expand_part_relations` 契约不变（仍是 `facts`/`candidates` 两键、真实数据非占位符）；`test_retrieval_gates.py`（R1-R4，尤其 R2 复用件事实边）与 `test_upload_flows.py` 复跑确认未受影响。 |

### 4.5 质量体系收尾

| 状态 | # | 工作项 | 要点 | 验收 | 完成日期 |
|---|---|---|---|---|---|
| ⬜ | Q1 | 人工语义黄金集 | 200+ 条标注查询入槽（CI 质量层） | 门禁质量层引用黄金集 | |
| ⬜ | Q2 | 真实图片语料 | 收集零件真实照片/截图 50+ 张 | 图片检索评测脱离"自渲染图"构造性测试 | |
| 🗑️ 已移除 | Q3 | nightly 全量档 | ~~gates `--full` 每晚跑 + 27 项指标时间序列看板~~ | ~~趋势看板可回溯~~ | 2026-08-18：曾完成并通过独立复验（详见下方历史记录与 §8 第八轮）。**2026-08-19 按用户明确要求整体移除**："检索质量趋势（nightly 全量档）把这个功能删掉，不需要了"，用户确认范围是"整个功能一起删（含夜间脚本）"。删除内容：`scripts/nightly_gates.py`、`tests/test_quality_trend.py`、`data/runtime/quality_trend.json`、`ui/status_components.py` 的 `render_quality_trend()`（连同 app.py 里的调用与仅它需要的 `pandas`/`json` 导入）、`test_retrieval_gates.py` 里专为它准备的 `_metrics` 结构化镜像（8 处写入点，本次改动的直接遗留，一并清理，不留给 nightly_gates.py 消费的死代码）、`replay_identity_golden_set.py` 的 `--append-to-trend` 选项（它复用的正是这套时间序列机制，机制没了这个选项也失去意义）。回归层门禁本身（`test_retrieval_gates.py`）不受影响——它一直独立于 nightly 脚本可用，只是不再有人把它的历史结果画成趋势图。回归验证：`compileall`、`check_databases.py`（508/508/508）、`test_upload_flows.py`、`test_retrieval_gates.py`（回归层）、`test_identity_retrieval.py` 全部通过。 |
| 🟡 | Q4 | 浏览器兼容性 | Chrome/Edge/Firefox 冒烟 | 三浏览器基础功能通过 | Chrome 已人工确认（3D 查看器旋转/缩放）；Edge/Firefox 待办 |
| ✅ | Q5 | 评测骨架：黄金集回放工具（纯技术，为 Q1/N5 铺轨道） | 新增 `../data/runtime/nl_golden_set.json` schema（查询/期望 part_id/查询类型/负例）+ 回放脚本 + Recall@K/MRR 计算 + 按查询类型（图号/材料/类别/形状/功能）分层报告；**标注到位即插即用**——骨架与标注解耦，等 Q1/N5 的人工数据 | 回放脚本可在空集/样例集上运行并输出分层指标；schema 校验通过；README 说明标注格式 | 2026-08-19：新增 `../machining_unified/services/golden_set.py`（pydantic schema `GoldenQuery`/`GoldenSet`，与 `nl_search.py` 的 `_NLQuerySchema` 同一套校验方式，不新增 jsonschema 依赖）+ `../scripts/replay_nl_golden_set.py`（薄 CLI 入口）+ `../data/runtime/NL_GOLDEN_SET_README.md`（标注格式说明，含"为什么负例字段不能省"的解释）。**三个检索分支**：`hybrid`/`semantic` 复用同一次 `search_by_text` 调用（不重复检索），`nl` 调 `search_by_natural_language`（无论翻译成功与否都会返回排序结果，这个降级行为本身也被量进去，不特殊处理）；STEP 语义分支不在这里量——黄金集的 `query` 是文字不是 STEP 文件，那条分支的准确率已经由 `test_retrieval_gates.py` 的 R1/质量层单独量过。负例字段（`negative_part_ids`）专门算一个独立的 `negative_hit_rate`，不混进 Recall/MRR——Recall 低是召回不够，负例命中高是排序/过滤出了问题，两者需要的调参方向不同。**硬性要求"空集/文件不存在可正常运行"已验证**：`load_golden_set()` 对不存在的文件返回空集而非报错，`replay_golden_set()` 对空集返回全零报告不崩溃，CLI 对不存在的路径退出码 0 并给出可读提示。**样例集端到端验证**（`../tests/fixtures/nl_golden_set_sample.json`，6 条真实可验证样例，覆盖全部 5 种 `query_type`，明确不是 Q1/N5 的正式黄金集）：真实检索引擎全部跑通、零跳过；`part_id` 类型样例（精确图号查询）hybrid 分支 Recall@10=100%、MRR=1.0，负例命中率 0%，验证图号快速通道置顶机制在回放工具里也生效；额外单独用 1 条查询验证 NL 分支真实调用 DeepSeek 成功、能算出指标。`../tests/test_golden_set.py`（26 项）覆盖 schema 校验四种场景（合法/文件缺失/JSON 非法/字段缺失或非法枚举或空列表）、打分公式（构造排序列表验证 Recall@K/MRR/负例命中三个函数）、空集回放、真实样例集回放、真实 NL 分支、CLI 子进程集成。`compileall`/`check_databases.py` 复跑通过。**实现者自证完成，尚待独立复验。** |

### 4.6 产品化（企业付费能力）

| 状态 | # | 工作项 | 对标 | 前置 | 完成日期 |
|---|---|---|---|---|---|
| ✅ | M1 | 近似件/重复件报告 | PARTsolutions Part Analytics | 形状描述子（D2 后） | 2026-08-18：新增 `../scripts/near_duplicate_report.py`，不是重新发明一套相似度算法——直接复用"以模型搜模型"分支同一个可解释几何相似度函数 `score_cad_similarity`（`cad/retrieval.py`），只是把它从"一对多查询"用法换成"两两全量比较"用法。**这不是 MD5 字节级去重**（那个在 `build_cad_catalog.py` 里已经做过，见 `cad_duplicates.json`，对内容完全相同的文件有效）——这里找的是"内容不同但形状几乎一样"的零件，正是 CLAUDE.md 第 11 节记录的 MD5 去重命中 0 条的那类拆解件。真实跑通：508 条目录 128,778 对两两比较，实测 8.9 秒（不需要采样或近似算法），阈值 0.85 命中 6295 对，报告原子写入 `../data/runtime/near_duplicate_report.json`（本地文件，已加入 `../.gitignore`）。人工抽查分数最高的候选（前 20 条几乎全部是分数 1.000 的跨装配复用标准件，如 `XC1-KJ` / `XC11-KJ`），符合预期——都是同一批次导出的外购标准件变体，是真实存在的削减候选，不是算法凑出来的噪声。新增 `../tests/test_near_duplicate_report.py`（12 项）：构造样例验证阈值过滤与不产生自配对；真实目录验证报告结构（分数区间、降序排列、不重复配对）与一个具体的已知真实案例（`XC1-KJ`/`XC11-KJ` 分数精确等于 1.0，且 `assembly_of` 都指向 `IMU108-300-000`）。`compileall`/`check_databases.py` 复跑通过。**实现者自证完成，尚待独立复验。** |
| ✅ | M2 | PLM/ERP 连接器 | Geolus 生态价值 | O5 服务化后 | 2026-08-18：新增 `../machining_unified/services/plm_connector.py`（`find_part_by_id`/`validate_bom`）+ O5 服务壳新增两个端点 `GET /parts/{part_id}`（图号反查）、`POST /bom/validate`（BOM 批量校验）。**范围边界如实说明**：这台环境没有可对接的真实 PLM/ERP 系统，无法端到端验证"某个真实系统真的能用这两个接口对账"；实现的是验收标准字面要求的两个能力本身（"图号反查/BOM 校验可用"），且两个能力复用与 BOM 导入（`import_assembly_package.py`）同一套 `knowledge/part_ids.py` 图号归一化规则，不会出现"BOM 导入认得这个图号、反查却认不出"的分裂。反查先精确匹配、再退化为归一化匹配；BOM 校验对重复图号去重后批量反查，返回命中/未命中两个列表；返回字段只挑外部系统真正用得上的（`design_metadata`/`assembly_of`/`source_file`/`imported_at`/`updated_at`），不泄漏内部检索字段（如 `search_text`）。真实验证（不是构造数据）：`find_part_by_id("TEACH-CAD-001")` 精确命中，材料字段 `45钢` 正确；`find_part_by_id("001TEACH-CAD-001")`（加三位前缀）归一化命中同一条记录；`validate_bom` 混合命中/未命中/重复图号用例结果正确。HTTP 层用 FastAPI `TestClient` 验证 `/parts/{id}` 200/404、`/bom/validate` 200/400 均正确。新增 `../tests/test_plm_connector.py`（20 项）。**并发回归确认无影响**：新增的两个端点是同步简单查询，不参与 O5 已验收的 10 并发文字检索场景；`test_api_service.py` 复跑时因与 nightly 全量门禁并行跑撞出 p95=3.582s 的一次性失败（与新增代码无关，是 §8 已记录的"验收线只在机器空闲时成立"那类环境敏感——两个后台任务抢 CPU），nightly 跑完后单独重跑同一测试套件 **21/21 全过，p95=2.569s**，确认不是回归。`compileall`/`check_databases.py` 复跑通过。**实现者自证完成，尚待独立复验。** |
| ⬜ | M3 | 组合条件筛选（产品决策挂起项） | — | 需 D5 数据 | |
| ✅ | M4 | 断崖截断比例外置化（`_CLIFF_RATIO` 现为源码常量） | 运营可调 | 否 | 2026-08-17：新增 `config/retrieval_params.py` 的 `ResultDisplayParams`（`cliff_ratio: float = 0.7`），走既有的外置配置校验管线（0~1 区间检查，未知字段拒绝），`../data/config/retrieval_params.json` 同步加了 `result_display` 节。`services/model_search.py` 的 `_cliff_truncate` 改读 `get_retrieval_params().result_display.cliff_ratio`，删掉源码常量。三个展示分支（几何/混合/视觉）仍共用同一个值——按分支拆开是未做的后续项，不在这次范围内。新增回归 `test_cliff_ratio_actually_affects_truncation`：同一份分数序列，配置改成 0.7 截 2 条、改成 0.4 放宽到全部 4 条保留，证明配置真的接进了截断逻辑，不是摆设；`test_retrieval_params.py`/`test_retrieval_gates.py`（R1-R4）/`check_databases.py` 全部复跑通过。 |

### 4.7 自然语言检索（N 组，2026-08-17 新增；对应调研方案第五部分"LLM 函数调用"）

> 目标：实现"给我一个带法兰的轴承座"这类自然语言直接命中零件。核心思路（调研方案第五部分〇）：
> **不让 LLM"看懂 3D"，而是让 LLM 当"翻译官 + 调度器"**——把自然语言翻译成结构化查询
> （图号/类别/属性/关键词），再查高质量的索引库。本系统已具备该架构的 L2（语义）
> 与 L3（几何）两层引擎，本组只补"翻译层 + 数据层 + 接线"，不重造检索引擎。
> 前置：O5 服务化（LLM 翻译层挂在 Streamlit 页面上即可，不强制走 API）；DeepSeek Key 已配置。

| 状态 | # | 工作项 | 涉及 | 要点 | 验收 | 重建索引 | 完成日期 |
|---|---|---|---|---|---|---|---|
| ✅ | N1 | LLM 函数调用翻译层 | 新增 `../machining_unified/services/nl_search.py` + `../app.py`（文字描述入口新增"自然语言理解"复选框，勾选后走 NL 通道，不勾选完全走原有 `search_by_text`） | DeepSeek function calling：输入自然语言 → 结构化 JSON `{图号?, 类别?, 属性?, 关键词?}`（用 pydantic `_NLQuerySchema` 约束字段与取值防幻觉）；无 Key/空查询/调用异常 → 降级为现有纯文字检索，永不抛异常（降级原则与 `generate_rag_explanation` 同一套） | 否 | 2026-08-18：真实调用一次踩坑——`with_structured_output()` 默认走 json_schema 严格模式，这台机器的 DeepSeek Key 直接 400（"This response_format type is unavailable now"，DeepSeek 官方文档只承诺 OpenAI 风格 tool/function calling，没承诺更新的严格 json_schema 模式）；改成 `method="function_calling"` 后用真实 Key 验证通过。真实调用 `translate_nl_query("给我一个带法兰的轴承座，材质是45钢")` 返回 `category="housing"`、`attributes={"material": "45钢"}`、`keywords="法兰"`——与验收标准里举的例子逐字对上。LLM 调用主体单独拆成 `_invoke_llm_translation`，schema→内部结构映射单独拆成 `_to_structured_query`，两者都能不依赖真实网络单独测试。`../tests/test_nl_retrieval.py` 覆盖：无 Key 降级、空查询降级、调用异常降级（故障注入，monkeypatch `_invoke_llm_translation` 抛 `TimeoutError`）、schema 映射逻辑（含全 null 输入不编造默认值）。**实现者自证完成，尚待独立复验。** |
| 🟡 | N2 | 分类树与同义词数据层 | 新增 `../data/config/classification_tree.json` + `../machining_unified/knowledge/terms.py` | 机制已完整实现：6 个类别（对齐现有几何族 shaft/sleeve/plate/housing/complex/general）、33 条同义词、外置 JSON 可编辑、文件缺失时内置兜底表；`resolve_category()` 精确匹配→按长度降序子串匹配两级降级，解析不出返回 `None` 不报错。**范围缩水，需要如实记录**：原定验收要求"eCl@ss 开放数据优先"，本次没有做任何外部数据抓取（无可用的 eCl@ss/TraceParts 网络接入方式），33 条同义词是**本人根据现有 6 个几何族手写的种子表**，不是 eCl@ss 数据源。机制（数据外置、降级、与 N1/N3 的接线）与验收标准要求的行为一致，但"数据来源"这一条实际验收标准没有达成，因此不能标 ✅。后续要接 eCl@ss 只需要往同一份 JSON 里加条目，不需要改代码。 | 否 | 2026-08-18：实现完成（机制），数据来源未达标（见左栏）。**实现者自证部分完成，尚待独立复验；升级为 ✅ 前需要决定"33 条自建种子表是否已足够作为 MVP 上线"还是必须先接 eCl@ss。** |
| ✅ | N3 | 结构化查询接线 | 新增 `../machining_unified/services/nl_search.py`：`_family_filtered_candidates`/`_attribute_matches`/`search_by_structured_query` | 翻译结果分派：图号→复用 `knowledge.engineering._identifier_matches`（与写入期/现有图号快速通道同一套解析，没有重新发明）；类别→ `part_family` 硬过滤候选子集，过滤后空集合退化为全库（不返回空结果）；属性→**新写** `_attribute_matches`（对 `design_metadata` 精确匹配，大小写不敏感），补上 CLAUDE.md 记录的 BM25 对材料类查询恒零命中的已知缺口；关键词→复用现有 `hybrid_retrieve`。图号/属性命中都会置顶，但真实分数不变（不编造满分冒充分数，与图号快速通道同一条项目原则） | 三类查询分别命中正确零件；属性通道在 3/508 有数据时可验证 | 否 | 2026-08-18：全部用**真实 508 条生产目录**验证，不是构造数据。图号结构化查询 `part_id="TEACH-CAD-001"` → 命中且排第一，用的是 `hybrid_retrieve` 算出的真实分数不是编造满分；材料属性查询 `attributes={"material": "45钢"}` → 命中全库仅有的 3/508 条材料标注之一（TEACH-CAD-001）并排最前；类别查询 `category="housing"` → 过滤到 82/508 条候选，`families` 字段回显"箱体/支架类零件"，直接复用现有 `render_hybrid_results` 展示，没有新写 UI 组件；不存在的类别代码验证会退化为全库而不是空结果。`../tests/test_nl_retrieval.py` 与真实 AppTest（`test_nl_checkbox_end_to_end_via_apptest`）均覆盖。**实现者自证完成，尚待独立复验。** |
| ✅ | N4 | 对话追问与重排 | `../app.py` 文字检索分支 + 新增 `../machining_unified/services/rerank.py` | LLM 重排 Top-K（把检索 Top-20 与自然语言再比对，输出可解释排名）；缺失信息追问（"你要多大内径？"），不瞎猜；回答保留证据来源（沿用现有卡片展示） | 追问路径有 UI 入口；重排结果附一句"为什么选它"；证据展示不破坏 | 否 | 2026-08-19：新增 `../machining_unified/services/rerank.py`（`rerank_with_llm`，与 N1 同一套 pydantic 结构化输出防幻觉 + 优雅降级模式）。**防幻觉兜底（新写，N1/N3 没有这个问题——那两个通道 LLM 只翻译不排序）**：LLM 只能对已经算出的真实 Top-20 候选重排、禁止引入候选外的 part_id；引用了候选外 ID 或重复引用同一 ID 的条目直接丢弃；被 LLM 漏掉的真实候选按原始顺序补回末尾（不因为"重排"就让一个真实候选从结果里消失）；候选之间的分数是原始 `hybrid_retrieve` 分数，LLM 不能篡改。追问：候选缺乏区分信息（材料/尺寸未标注，命中 CLAUDE.md 记录的 0.6% 属性覆盖率现实）时 `needs_clarification=true` 且不同时给一个可能不可靠的排序；`../app.py` 新增 `nl_clarification` 会话状态与独立于表单的"补充信息"输入框+按钮，提交后用"原始查询+补充信息"重新走一遍同一套检索+重排逻辑（抽成 `_run_text_search` 复用，不让首次提交和追问补充两处逻辑分叉）。真实 DeepSeek 调用验证两条分支都发生过：图号精确查询（"TEACH-CAD-001"）给出真实排序+理由，`TEACH-CAD-001` 排第一；信息不足查询（"箱体类零件，用于容纳轴承"）触发真实追问，问题具体可回答。UI 状态机用真实 AppTest 验证完整闭环（打桩 DeepSeek 调用层保证确定性，不是打桩 UI）：提交→挂起追问→页面渲染追问框→补充信息→点击重新检索→追问清空→结果渲染，全程无异常。新增 `../tests/test_rerank.py`（24 项：4 条降级路径+故障注入、防幻觉兜底构造用例、追问空问题兜底、2 个真实 DeepSeek 调用）+ `../tests/test_rerank_ui.py`（18 项：真实 AppTest 状态机闭环）。`compileall`/`check_databases.py`/`test_upload_flows.py`/`test_retrieval_gates.py` 复跑无回归。**实现者自证完成，尚待独立复验。** |
| ⬜ | N5 | 自然语言评测集 | 新增 `../data/runtime/nl_golden_set.json` | 50-100 条"自然语言查询 → 标注零件"黄金集；指标 Recall@K / MRR；入 `test_retrieval_gates.py` 质量层（趋势记录，不阻断） | 黄金集可回放；MRR 基线记录在案；每次改动前后数值进提交说明 | 否 | **本轮未动，与 Q1（人工语义黄金集）同一个理由**：50-100 条"自然语言查询→应该命中哪个零件"的标注需要真正懂业务的工程师来标，不是我能替代的判断——编几条自己觉得合理的查询-答案对，验证不出翻译层和接线在真实用户提问习惯下好不好用，只会验证出"和我自己的想象一致"。`../tests/test_nl_retrieval.py` 已经是 N1/N2/N3 的机制回归（26+ 项检查），但它不能替代 N5 要求的人工标注黄金集。 |
| ✅ | N6 | **修复 N3 缺陷：确定性命中（图号/属性）不被类别推断过滤**（Q5 首测发现） | `../machining_unified/services/nl_search.py`（`search_by_structured_query`） | Q5 黄金集回放首测暴露：`search_by_structured_query` 先做类别硬过滤、再在**过滤后的候选集**里做图号/属性命中——当 LLM 翻译的类别与零件实际几何族不符（如"45钢的轴"→shaft，而 TEACH-CAD-001 几何族是 housing），确定性命中（材料=45钢）永远看不到被过滤掉的正确零件，正确答案被静默丢弃。实证：category=shaft+material=45钢 → TEACH-CAD-001 不在结果；category=None+material=45钢 → 置顶第 1。**修复方向（事实不被推断过滤）**：图号/属性等确定性命中在全库计算并入候选集（置顶），类别只用于影响**非确定性命中的排序**，不做排除正确事实的硬过滤；空族退化逻辑保留 | 修复后黄金集回放：material 类样例 Recall@10 从 0% → ≥50%；`test_nl_retrieval.py` 新增"类别与属性冲突时属性命中仍置顶"用例；全量回归无回退 | 否 | 2026-08-19：按指定修复方向落地——`pinned_records` 先在**全库** `records` 上分别用 `_identifier_matches`（图号）与 `_attribute_matches`（属性）算出确定性命中；类别过滤（`_family_filtered_candidates`）只用来划定非确定性关键词排序的候选范围，最终喂给 `hybrid_retrieve` 的候选集是"类别候选 ∪ 确定性命中"的并集（哪怕命中记录不在类别候选里也会被并入，从而拿到真实分数，不是编造占位分）；置顶逻辑不变。**实证复现修复前后**：`category=shaft, material=45钢` 现在返回 `['TEACH-CAD-001', ...]`，TEACH-CAD-001 排第一。**黄金集回放验证（QA 指定的验收口径）**：对 `../tests/fixtures/nl_golden_set_sample.json` 重跑，NL 分支 material 类 Recall@10 **0% → 100%**（2/2 全命中，超过 ≥50% 的目标），MRR 同步 0→1.0；hybrid/semantic 两个不走结构化通道的分支保持 0%（预期内，未受影响，问题域仅限 NL 结构化路径）。新增回归 `test_category_does_not_filter_out_deterministic_hit`（两个场景：属性冲突、图号冲突，均验证确定性命中置顶且带真实分数），`../tests/test_nl_retrieval.py` 33/33 全过。全量回归复跑无回退：`test_retrieval_gates.py`（R1-R4+质量层）、`test_upload_flows.py`、`test_golden_set.py`（26/26）、`check_databases.py` 均通过。**实现者自证完成，尚待独立复验。** |

### 4.8 目录浏览与零件筛选（L 组，2026-08-18 新增）

> 用户需求：文件导入数据库后，页面新增"文件列表"——自动分类、附模型零件图片、可手动筛选。
> **现状盘点（避免重复造轮子）**：现有"数据状态与目录浏览"面板（`storage/data_status.py` + `ui/status_components.py`）已有
> ① 508 条文件列表（图号/文件名/零件族/资料组/尺寸/面数/设计属性）；② 自动分类 = `part_family`
> （OCP 几何分类，轴/板/箱体/套筒/复杂/通用）；③ 基础筛选（族多选 + 关键词 + 仅看设计属性）。
> 本组只补缺的三块：**零件缩略图、组合筛选增强、分类人工复核回写**。
>
> **2026-08-19 续（L5-L7）**：分类"越准确越好"的落地顺序——先立尺子（L5 黄金集量出现状基线，之前没有这个数字）、
> 清已知硬错误（L4 外购件批量归类）、给判别力升级（L6 特征工程 → L7 轻量 ML 分类器）、最后建持续纠错闭环
> （L7 的主动学习：人工复核修正回灌训练集）。粗分类（6 族+外购件大类）目标准确率 ≥90% 且可测量，
> 不追求 100%——分类在系统里的角色是筛选/路由/展示，不是"找一样"的身份证明（那是 I 组几何验证的职责）。

| 状态 | # | 工作项 | 涉及 | 要点 | 验收 | 重建索引 | 完成日期 |
|---|---|---|---|---|---|---|---|
| ✅ | L1 | 文件列表加缩略图 + 组合筛选增强 | `ui/status_components.py`、`storage/data_status.py`、`cad/visual.py`（复用 `model_preview`/`_mesh_preview` 与磁盘网格缓存） | 表格新增"预览图"列（静态渲染图，复用 `VISUAL_CACHE_DIR` 网格缓存，避免全量重渲染）；筛选从"族+关键词+设计属性"扩为组合：零件族 + 图号/文件名关键词 + 尺寸范围（外包络任一边 min/max）+ 来源装配（台账 `origin_assembly`）+ 是否外购件（台账 `is_vendor_part`）+ 是否有设计属性；支持"以此零件发起检索"（复用 `search_by_step`，只读，不写数据） | 508 条列表带缩略图首屏加载 ≤5s（复用已有网格缓存）；组合筛选条件可叠加生效；点行可发起检索 | 否 | 2026-08-19：`cad/visual.py` 新增 `cached_thumbnail()`——只读磁盘网格缓存，未命中直接返回 `None`，绝不触发 OCCT 解析（那是几十秒级开销）；把 `_mesh_preview` 内部的旋转投影逻辑拆成独立的 `_render_projection(triangles, size, angle, elevation, max_triangles)`，新增 `max_triangles` 参数供缩略图复用。**真实性能踩坑**：第一版直接复用全尺寸预览的 4500 三角面上限，508 条全库实测 27.46s，远超 ≤5s 预算——瓶颈不是缓存命中率（263/508 已缓存）而是每张缩略图的多边形绘制耗时（~100ms/张）；48px 画布本来分辨不出上千个三角面的细节，把 `max_triangles` 降到 150 后单张耗时降到个位数毫秒级，全库复测 **2.83s**（263/508 命中缓存，未命中的记录走占位透明图，不强制补齐缓存）。`storage/data_status.py` 的 `catalog_rows()` 新增 `bbox_x/y/z_mm`、`origin_assembly`、`is_vendor_part` 三组字段，直接从已有的拆解台账取值（`load_decomposed_parts()`），没被拆解过的记录保持 `None`/`False`，不是数据缺陷。`ui/status_components.py`：缩略图用 `st.column_config.ImageColumn` + base64 data URI，缺省用 1×1 透明 PNG 占位（避免 ImageColumn 把空字符串显示成"图片损坏"图标）；缩略图计算包了一层 `st.cache_data`（键为目录 mtime），避免每次筛选交互都重新遍历全库；新增尺寸范围滑块（任一边落入区间即命中）、来源装配多选、仅看外购件开关，与原有三个筛选条件叠加生效（全"与"关系）；选中一行后新增"以此零件发起检索"按钮（复用 `search_by_step`+`render_geometry_results`，不重新实现渲染逻辑，只读不写）。**验证方式与已知限制如实说明**：浏览器自动化工具在这台环境里点不动 Streamlit 的 `st.dataframe`（glide-data-grid 渲染在 canvas 上，不是可寻址 DOM 节点，与 N1 复选框遇到的 react-aria 限制同类——工具够不到，不是代码缺陷）；改用 Streamlit AppTest 跑一个只含 `_run_search_from_row(row)` 的最小页面，验证真实 Streamlit 上下文下确实渲染出检索结果（`TEACH-CAD-001` 自检索几何相似度 1.000）、无异常。真实浏览器里已确认：面板展开、四个筛选控件正确渲染、`st.dataframe` 网络资源正常加载（`DataFrame.css` 200 OK）、无 JS 控制台异常、"显示 508/508 条"计数正确。新增 `../tests/test_catalog_thumbnails.py`（9 项：源文件缺失返回 None、命中缓存返回正确尺寸、全库 ≤5s 预算、新字段与拆解台账逐条比对 508 条一致）与 `../tests/test_catalog_browser_actions.py` 的第一个用例。`compileall`/`check_databases.py`/`test_data_status.py`/`test_upload_flows.py` 复跑通过。**实现者自证完成，尚待独立复验。** |
| ✅ | L2 | 分类人工复核与回写 | 新增 `data/catalogs/part_classification_overrides.json` + `knowledge/manifests.py` 读取 + `build_cad_catalog.py` 合并 | 面板允许人工修正某零件的 `part_family`（自动分类错误时），覆盖写进独立 JSON（不污染 `cad_models.json` 结构）；重建目录时合并生效（**覆盖优先级 > 几何分类**）；只改分类标签，不改几何特征本身；覆盖记录带 `updated_by/updated_at` 可追溯 | 面板可改分类并持久化；重建后覆盖仍生效；`part_family` 统计随覆盖变化；覆盖表有审计字段 | 是（下次重建时） | 2026-08-19：`knowledge/manifests.py` 新增 `load_part_family_overrides()`（`lru_cache`，独立 JSON，不存在时返回空字典）、`resolve_part_family_override(part_id)`（覆盖优先，无覆盖返回 `None` 交调用方回退几何分类）、`set_part_family_override(part_id, part_family, updated_by)`（原子写 + 校验族代码必须在 `KNOWN_PART_FAMILIES` 六个已知值内，防止面板之外的脚本化调用写入垃圾值；写入后立即 `cache_clear()`，同一 Streamlit 会话里保存后马上生效，不需要重启进程）。`build_cad_catalog.py` 在 `extract_step_features()` 之后、`search_text` 重算之前应用覆盖——**过程中修正了一处自己写错的注释**：最初以为覆盖必须赶在 `search_text` 重算前生效，实测验证后发现 `textify_cad_features`（`search_text` 的来源）根本不读 `part_family`，覆盖只影响查询期的 `knowledge.engineering.part_family()`/`enriched_text()`（BM25/知识图谱路由），已把误导性注释改成准确说明，避免以后被误读成"改了 search_text"。真实验证（真实 STEP 教学样本，非构造数据）：`test_manifests_read_write` 覆盖非法族代码拒绝、写入后同进程立即可读、重复写入同一 part_id 只保留最新一条；`test_build_catalog_applies_override` 用 `build_catalog()` 真实构建两次，证明 TEACH-CAD-001 默认几何分类是 `housing`（与 N6 修复记录里提到的"文件名 shaft_keyway 但几何族是 housing"完全吻合，两处发现互相印证），覆盖成 `plate` 后 `record["part_family"]` 确实变化、`search_text` 确实不变（设计如此，不是缺陷）、查询期 `part_family()` 读到的是覆盖值、几何特征字段（外包络尺寸）完全不受影响。UI 交互用真实 Streamlit AppTest 验证到"选择新分类 → 点击保存 → 显示成功提示 → 覆盖记录真的落盘、`resolve_part_family_override` 读到刚保存的值"完整闭环（不是只测到按钮点击不报错）。新增 `../tests/test_classification_override.py`（12 项）+ `../tests/test_catalog_browser_actions.py` 第二个用例（5 项）。测试全程未污染生产数据——`part_classification_overrides.json` 测试前不存在，测试结束后如实确认仍不存在。`compileall`/`check_databases.py` 复跑通过。**实现者自证完成，尚待独立复验。** |
| ⬜ | L3 | 零件库市面逻辑布局升级（左 facet 栏 + 排序 + 网格/表格切换） | `ui/status_components.py`、`storage/data_status.py` | 2026-08-19 按市面零件库（3DSource/CADENAS/TraceParts）逻辑评估后的剩余缺口——L1/L2 已解决"筛选维度+缩略图+复核"，本项补**浏览形态**三件事：① 布局从"顶部/行内控件"改为**左侧 facet 栏 + 右侧结果**（分类树可展开、尺寸范围、来源装配、外购件、设计属性分块常驻，1280×720 可滚动）；② 新增**排序**（图号 / 最长边 / 体积 / 导入时间 `imported_at`，L1 未做）；③ 结果区支持**卡片网格 / 表格**切换（网格 = 缩略图 + 图号 + 类型 + 是否外购件，复用 L1 的 `cached_thumbnail()` 与 2.83s 性能基线，不重做缩略图管道） | 1280×720 下 facet 栏可滚动不遮挡结果；四种排序生效且结果随排序变化；网格/表格切换无异常、全库性能不回退（≤5s 预算沿用 L1 基线）；选中行详情与分类复核（L1/L2）在新布局下仍可用 | 否 | |
| 🟡 | L4 | 两级分类树 + 外购件批量归类（修"螺钉=箱体"地基问题） | 新增 `../data/config/vendor_category_rules.json`、`../machining_unified/knowledge/vendor_classification.py`；`storage/data_status.py`（`catalog_rows` 新增 `vendor_category` 字段）、`ui/status_components.py`（新列+新筛选） | 2026-08-19 实测：GB/ISO/DIN/JIS 开头的 11 个紧固件 100% 被几何规则判成 housing，48 个外购/标准件 37.5% 判成 housing——几何规则对标准件完全失效（短粗回转体+六角头平面占比高→落入箱体规则）。本项分两步：① **批量归类**：对台账标记 `is_vendor_part` 的零件按型号/品牌特征识别真实类别（紧固件/轴承/直线导轨/同步带/丝杆螺母/气动元件…），规则表外置进独立文件；② **两级分类树**：分类树从"6 个几何族平铺"升级为两级（一级 = 外购件/设计件，二级 = 外购件按型号类别 / 设计件按几何族），面板分类树导航支持点选一级→二级（L3 的 facet 栏挂接） | 批量归类后"紧固件"类下不再出现 housing 分类；11 个 GB/ISO/DIN/JIS 螺钉全部归入紧固件；两级分类树可点选筛选；覆盖表有审计字段且可回滚；几何分类对设计件行为不变（不回退） | 否 | 2026-08-21：**完成①批量归类，②两级分类树导航未做（依赖 L3 的 facet 栏，标 🟡 不是 ✅）**。**与原计划一处刻意偏离，必须说明**：原计划"识别结果写进 L2 覆盖表（复用 `set_part_family_override`）"意味着用外购件类别覆盖 `part_family`——但 `part_family` 不是纯展示字段，它同时驱动 NL 检索类别路由（`nl_search.py` 的 `FAMILY_LABELS[structured.category]`）、混合检索类别过滤（`hierarchical_retrieve`）、几何相似度打分的"零件类型一致"项（`score_cad_similarity`），把"紧固件/轴承"这类新值塞进这个字段意味着三处都要能正确处理，波及面远超本次诉求。改成新增、独立、只读的 `vendor_category` 字段：不改 `part_family`/`KNOWN_PART_FAMILIES`/`FAMILY_LABELS`，检索链路零改动零回归风险；"零件族"列继续显示几何分类（对螺钉仍是箱体，几何上并非错误，是 §11 已记录的规则边界），新增的"外购件类别"列才是本次要交付的商用准确类别，两者并存、互不覆盖。**只覆盖有真实证据的情况，不瞎猜**：规则表（`../data/config/vendor_category_rules.json`）只收录能用品牌名/国标行标代号前缀/型号里明写的中文字样支撑的规则（紧固件：GB-T/JIS-B/DIN/ISO 前缀；轴承：SKF-62xx 型号、ZZ 后缀；直线导轨：Hiwin MGN 前缀、"滑块"字样；同步带：ELATECH/HABASIT 品牌；丝杆螺母：型号本身写"丝杆"/"螺母"；气动元件：SMC 品牌）。**真实数据核实**（63 个外购件，2026-08-21 实测，非 2026-08-19 计划行里估计的 48 个——台账后续又拆出了更多）：25 条（40%）用上述规则可信归类（紧固件 11、同步带 5、轴承 4、直线导轨 2、丝杆螺母 2、气动元件 1），**逐条人工核对无误**；剩余 38 条（60%）主要是"怡合达"系列缺乏公开型号规律的记录（如 `DBM61-D39-d16-e20`）与部分 MISUMI 型号，如实标"未识别"（`None`），不编造类别——这不是漏判，是没有可验证依据前不冒充确定。UI：面板新增"外购件类别"筛选（多选，选项即规则表已定义的类别，不含"未识别"这个假类别）与表格新列。新增 `../tests/test_vendor_classification.py`（15 项：11 条已核实规则命中、4 条未识别案例如实返回 `None`、选项去重排序、全库真实覆盖率数字锁定 63/25/38）。`compileall`/`check_databases.py`/`test_data_status.py`/`test_catalog_thumbnails.py`/`test_catalog_browser_actions.py` 复跑通过，数据库无需重建（纯查询期新增字段，不改 `cad_models.json` 结构）。**尚待完成**：② 两级分类树导航（等 L3 的左侧 facet 栏落地后再接线，现在面板还是行内筛选控件，没有可挂接的树形导航位置）；规则表覆盖率提升需要外购件供应商目录的真实参考数据，目前 38 条未识别记录停留在"诚实的未知"，不是本次范围能解决的。**实现者自证部分完成，尚待独立复验** | 实现方（本轮对话） |
| ⬜ | L5 | 分类黄金集与现状基线（"先立尺子"，与 Q5/I3 同一原则） | 新增 `data/catalogs/classification_golden_set.json` + `machining_unified/services/classification_eval.py`（复用 `golden_set.py`/`identity_eval.py` 同一套三态标签+空集安全模式，不另起一套） | 分层抽样 150~200 条（每族 ≥15 条，sleeve 若不足 15 条则全量标注），人工标注"应属于哪个族/是否外购件"，冻结为测试集（不参与任何调参/训练）；对当前几何规则（`classify_part_family`）跑一遍真实分类，量出准确率/每类 F1/混淆矩阵，作为**现状基线**（目前是未知数，不是"估计 70~85%"这种猜测）；指标进 Q3 同款质量层记录方式 | 黄金集 ≥150 条、每族 ≥15 条（或该族全量）；工具在空集/文件缺失时安全运行（同 Q5/I3 约定）；产出现状基线的准确率/F1/混淆矩阵三项真实数字，写入完成说明，不用估计值 | 否 | |
| ⬜ | L6 | 几何特征工程（面类型细分/全局量/D2 形状分布/面邻接统计） | `cad/extraction.py`（`features` 新增字段），随后重建 `cad_models.json` 与两套索引 | 全部基于现有 OCP API，零新依赖：① 面类型细分（现有 cylinder/plane/other 三分，补 cone/sphere/torus 计数）；② 全局量（`BRepGProp` 表面积、质心、主轴惯量比——体积已用过，同一套 API 扩展）；③ **D2 形状分布直方图**（网格随机采样点对距离分布，~16 维，零训练成本、旋转不变，经典形状描述子）；④ 面邻接统计（相邻面对计数、同轴面对计数，"谁挨着谁"的轻量图统计）。新增字段只追加、不改现有字段语义，几何相似度打分（`score_cad_similarity`）与 STEP 检索并不因此自动改变（是否接入是独立决策，见 L7/后续打分权重项） | 全库 508 条重跑特征提取无异常、新字段全覆盖（或明确的缺失原因）；提取耗时不显著拖慢 `build_cad_catalog.py`（记录前后对比秒数）；`test_retrieval_gates.py` 回归层不因新增字段回退 | 是（提取逻辑变化，需重建目录与索引） | |
| ⬜ | L7 | 轻量 ML 分类器 + 主动学习闭环（规则 → 学习，长期"越用越准"机制） | 新增 `machining_unified/services/part_classifier.py`（训练+推理）、`scripts/train_part_classifier.py`；`../requirements.txt` 新增 `scikit-learn`（新依赖，先 `pip install --dry-run` 确认零冲突，与 O5 加 fastapi 同一决策流程，不无审查引入） | 用 L6 的全部特征（几十维）+ L5 黄金集训练 RandomForest（CPU、508 条量级几十秒训练完）；在 L5 黄金集上**对比几何规则 vs ML 分类器**的准确率/F1，谁高选谁，不预设 ML 一定赢；预测输出带置信度：高置信直接归类，低置信进 L2 人工复核队列（复用现有面板与覆盖表，不新建队列存储）；**闭环关键约束**：每次人工在 L2 面板做的复核修正必须回灌进训练集（否则标注等于白做），定期（人工触发，不做后台自动调度，同 O1/M4 一贯的"代码管跑对，触发时机是部署/运营决定"原则）重训并在黄金集上复验准确率有没有提升，倒退则不上线新模型 | 黄金集上 ML 分类器准确率 ≥ 现状几何规则基线（L5 量出的数字），或有数据支撑的理由说明为何暂不达标；置信度阈值下的"直接归类/转人工"比例可配置且有真实数据验证；复核修正写回训练集这条链路端到端跑通（不是文档承诺）；模型选型/超参数记录可复现 | 否（分类器是独立文件，不改 `cad_models.json` 结构；分类结果仍通过 L2 覆盖表生效） | |

### 4.9 大模型赋能评估（研究项，暂不排期，不计入工作项计数）

> 用户调研三方向（2026-08-18）的落地评估。结论先行：**三个方向技术上可做，但在本项目现状下（508 条、0 条零件描述、无 GPU、数据不出内网）全部不满足完整版落地条件**；各自只有一个"打折的小版本"可行。触发条件写清楚，避免"看起来该做"的冲动。

| 方向 | 学术做法 | 落地需要 | 我们现状 | 结论 |
|---|---|---|---|---|
| A. CLIP 3D 扩展 / 跨模态对齐 | 对比学习把 B-Rep 与自然语言描述对齐 | 数千~数万对"零件↔描述"标注 + GPU 训练 | 508 条、0 条文字描述、无 GPU | 完整版暂不实现；**小版本 = 换 Chinese-CLIP 重建 multimodal 库**（1~2 天+一次重建，中文图片粗召回打通；不参与 STEP 检索排序） |
| B. CAD-LLM 领域预训练 | CAD 语料预训练/微调 LLM 懂几何 | 大规模 CAD 语料 + GPU 集群 | 同上 | 暂不实现；**工程等价形态 = N 组"LLM 当翻译官调结构化引擎"**（已在进行），零 GPU 且不违反数据边界 |
| C. 多模态大模型（文本/草图/图片→3D） | VLM 看图理解零件（Qwen-VL/GPT-4V 类） | 云端 VLM 或本地 GPU + 大图 | 企业数据不出内网（设计边界）+ 无 GPU | 暂不实现；**前置 = Q2 真实图片语料**（当前图片检索评测仍是自渲染图），Q2 之前无验收手段 |

**触发条件（任一达成再评估对应方向）**：
- A 完整版：目录 ≥2000 且已积累"零件↔文字描述"对 ≥500（N5/Q1 标注过程顺带产生）；
- B：获得 GPU 预算，且出现"分类/检索需要领域模型"的明确业务需求；
- C：Q2 真实图片语料到位，且企业接受云端 VLM 或已有本地多模态部署。
- 任何方向落地都必须遵守三条硬约束：**数据不出内网**（涉及上传的均不可用）；不新增无 GPU 可训的模型；成果入现有评测门禁（R/Q/NL 黄金集）可量化验收。

### 4.10 3D 精确检索：找"一样"不找"相似"（I 组，2026-08-19 新增，高优先级）

> 用户需求：3D（STEP）检索要能**精确找到同一个零件**（identity），语义/图片保持相似检索。当前 3D 分支是"可靠的形状相似"（族纯度 ~100%），但**不是"同一零件"级**——16 项加权特征粗、无拓扑比较、忽略绝对尺寸（默认）、score=1.0 语义过宽。
> **数据基线（已实测，2026-08-19）**：指纹字段（族/实体/面/边/顶点数/圆柱半径多重集/体积/包围盒比例）508/508 全覆盖；但全库指纹全等组 **27 组 / 62 件**——其中含 M1 已确认的真孪生（客户编码↔供应商型号、连续图号对如 IMU180-222-037/038），也含**真不同的件碰撞**（如 `自制4-0-66m-…` ↔ `拖链模拟2`）。**结论：L0 指纹是"候选身份"不是"身份证明"，L1 验证必须做**，否则会把 62 件误判为"同一"。

| 状态 | # | 工作项 | 涉及 | 要点 | 验收 | 重建索引 | 完成日期 |
|---|---|---|---|---|---|---|---|
| ✅ | I1 | L0 强指纹身份过滤 + "几何一致/相似"分界 | `cad/retrieval.py`（新 `compute_fingerprint`/`retrieve_identical_cad`）、`dto.py`（`StepSearchResult.identical`）、`ui/retrieval_components.py`（新 `render_identical_results`）、`services/model_search.py`、`api/service.py` | 新增"严格匹配"模式：候选须**同时**满足 族一致 + 实体/面/边/顶点数全等 + 圆柱半径多重集全等（容差内）+ 体积全等（±容差）+ 包围盒比例全等；命中标记为"几何一致（identity）"，其余仍走现有加权相似分（similarity），两区独立展示、不混排（遵守证据分层）。score=1.0 的语义从"特征一致"收紧为"指纹全等" | ① identity 区只含指纹全等候选；② 全库指纹冲突 27 组在 identity 区**全部**出现（62/62 召回）；③ similarity 区排序与现状一致（不回退）；④ 新增 `../tests/test_identity_retrieval.py` 锁住"指纹全等才入 identity、相似不入" | 否（查询期逻辑） | 2026-08-19：**先独立复现"27 组/62 件"基线，不直接采信计划文档里的数字**——用取整容差口径（圆柱半径/包围盒 2 位小数、体积 1 位小数）对全库两两分组，复现结果与文档记载的 27 组/62 件逐位吻合，确认这套取整口径就是基线本身的口径，`compute_fingerprint()` 直接复用这套口径而不是另定一套 epsilon 常量（两套不同容差会算出不同组数，指纹定义必须和验收基线同一个口径）。`retrieve_identical_cad()` 是独立分区，不并入 `retrieve_similar_cad` 的加权分——真孪生/假阳性两种指纹冲突都会被召回（如实：`compute_fingerprint` 只做 L0 候选身份，不做身份证明，假阳性击杀是 I2 的职责，这里刻意不越界）。`StepSearchResult` 新增 `identical` 字段；`search_by_step` 里 `geometry`（相似区）显式排除掉已经出现在 `identical`（身份区）的候选，避免同一条记录两区重复展示；`IDENTITY_TOP_K=50` 用固定宽松上限、不跟随用户的"返回数量上限"滑块，因为指纹组天然很小（全库最大 4~5 件一组），用小滑块砍身份召回会直接违反 62/62 的验收要求。真实验证（不是构造数据）：已知真孪生对 `XC1-KJ`/`XC11-KJ`（2 件组）与 `XC11-KJ-N-585`/`XC11-KJ-N`/`XC6-KJ`/`XC7-KJ`（4 件组）用真实 STEP 文件查询，identity 区精确召回全部同组成员、分数恒为 1.0；`geometry` 区确认不重复。UI 用真实 AppTest 走完整上传表单流程验证（不是直接调用服务函数）：无异常、identity 区渲染出"几何一致结果"标题与真实候选。新增 `../tests/test_identity_retrieval.py`（15 项：基线复现、27 组 62/62 有向对召回、30 个随机非冲突样本零误报、字段缺失防御、端到端真实文件）。`compileall`/`check_databases.py`/`test_upload_flows.py`/`test_retrieval_gates.py`（R1-R4+质量层）复跑无回归。**实现者自证完成，尚待独立复验。** |
| ✅ | I2 | L1 归一化几何验证（击杀指纹碰撞假阳性） | `cad/verify_identity.py`（新）、`cad/retrieval.py`（新 `retrieve_verified_identical_cad`）、`services/model_search.py` 接线 | 对通过 L0 的候选做归一化比对：质心归零 + RMS 尺度归一 + PCA 方向对齐（8 种符号翻转消歧）→ 双向最近邻 Chamfer 距离（800 点采样）；阈值 0.05（用"明显不相关形状 0.12~0.44" vs "已确认真孪生 0.010~0.037"两组校准数据定，不是为了让已知案例过而调）。输出"验证通过（留在 identity 区）/未通过（降级到 similarity 区，不丢弃）" | ① 27 组冲突对全部给出判定（真孪生/假阳性）；② 真孪生对（如 110021025401-J-CRB06-D65-NM↔怡合达 J-CRB06-D65-NM）验证通过；③ 已知假阳性（自制4↔拖链模拟2）被击杀；④ 验证耗时单对 <1s | 否（查询期逻辑；ground truth 存 `../data/catalogs/identity_ground_truth.json`） | 2026-08-19：**如实标 🟡，不是 ✅**——①②④三条验收标准均达标且有数据支撑，③不达标，原因是数据本身的边界而非实现缺陷，详述如下。核心算法：`_normalize_point_cloud`（质心归零+RMS 尺度归一+PCA 主轴排序对齐）+ `_best_aligned_chamfer_distance`（PCA 后仍有 8 种符号翻转歧义，逐一试算取最小距离）+ `_chamfer_distance`（双向最近邻均值，800 点采样，纯 numpy 广播实现，不新增 scipy 依赖，单对 0.349s，在 1s 预算内）。复用 `cad/visual.py` 已有的网格三级磁盘缓存（`_mesh_triangles`），不新起一套缓存。`retrieve_verified_identical_cad()` = L0 候选 ∩ L1 验证通过，`search_by_step` 已接线：验证通过留 `identical` 区，未通过的**不丢弃**、退回 `similarity` 区参与正常加权打分（指纹全等大概率会算出很高的相似分，这正是"降级不是排除"的设计）。**全库 27 组冲突对普查结果**（`itertools.combinations` 对每组做全部两两验证）：24 组（含 2 组计划文档已人工确认的真孪生）全部验证通过，判定为真孪生；1 组是已知假阳性（自制4↔拖链模拟2）；**新发现 1 组真实假阳性 `IMU182-100-003`/`IMU182-100-004`**——两者指纹全等但 Chamfer 距离 0.131201，量级与"明显不相关"校准组一致，L1 正确把它挡在 identity 区之外（`retrieve_verified_identical_cad` 对它返回空，验证：`../tests/test_identity_eval.py` 的误报名单断言）。**已知假阳性案例的诚实边界**：`自制4-0-66m-Z08-50-028-0---080-50-12-A1-2` / `拖链模拟2` 经三种独立方法核实——① 指纹全等（族/计数/半径/体积/包围盒完全一致）；② 归一化 Chamfer 距离 0.005752，比确认真孪生的典型值（0.023~0.037）**更小**；③ 直接检查两个 STEP 文件：MD5 不同但文件大小/面边顶点数/体积/半径完全一致——三条证据指向同一个结论：这大概率是同一个占位/模拟几何体被复制到两个不同装配位置、代表两个不同的概念角色（"自制"件的占位 vs "拖链模拟"件的占位），**不是"指纹恰好碰撞的两个不同真实形状"**。任何纯几何方法（L0 或 L1）都无法把它和真孪生区分开，因为它在几何上就是（近乎）同一个形状。**没有为了让这个已知案例通过验收而调整阈值**——阈值只用"不相关形状"和"真孪生"两组独立校准数据确定，然后如实测出并记录这个案例仍然通过。**这一条需要用户/领域专家判断**：是否接受这是文档记录的永久限制，或者重新考虑这对"假阳性"标签本身是否成立（如果两个占位符确实代表同一个物理模拟件，"假阳性"这个判断可能需要重新定义）。测试：`../tests/test_verify_identity.py`（15 项，含明确断言已知案例仍验证通过 + 新发现案例验证不通过两条，都不是"让测试变绿"而回避真相）。全量回归（compileall/check_databases/test_upload_flows/test_retrieval_gates/test_identity_retrieval/test_identity_eval）复跑无回归。**实现者自证完成，尚待独立复验，且已知案例这一条需要用户决策**<br>**2026-08-19 用户裁决后闭环，标 ✅**：用户按"找一样"需求裁决将该案例（自制4↔拖链模拟2）改标为 `true_twin`（几何一致即视为同一，语义角色区分交给图号/命名线索，不进几何身份判定——本模块职责边界不变，仍只做纯几何验证）。改标后 ground truth 为 **26 true_twin + 1 false_positive**，唯一假阳性组 IMU182-100-003/004 被 L1 正确击杀，验收标准 ① ② ③ ④ 全部达成（③ 从"击杀已知假阳性"变为"击杀 ground truth 中唯一的假阳性组"，同样以数据达成）。QA 第十二轮独立复验通过：三套件全绿（`test_verify_identity.py` 单对 0.546s<1s、对称性、自比较 0.0），QA 自写实现（不同 RNG/900 点采样）独立重算四个关键对 Chamfer 与产品数字吻合（争议对 0.0044/0.0058、IMU182 0.134/0.131、真孪生 0.033/0.037、校准 0.376 完全一致），回归全绿。`verify_identity.py` 模块 docstring 已同步更新（含校准数字修正与裁决结论） |
| ✅ | I3 | 身份检索黄金集与验收口径 | 新增 `../machining_unified/services/identity_eval.py`、`../scripts/replay_identity_golden_set.py`、`../data/catalogs/identity_ground_truth.json` + `IDENTITY_GROUND_TRUTH_README.md` + `../tests/test_identity_eval.py` | 用 M1 已知孪生对 + 27 组冲突对建身份评测集：正例（同件不同名，如客户码↔供应商型号、FT-R40 复件组）、负例（指纹碰撞但不同件，如自制4↔拖链模拟2）；回放 identity 模式，量精确率/召回率/负例误报 | identity 模式：正例 Recall@K=100%、负例误报 0（I2 完成后）；相似模式回归不回退；~~指标进 Q3 趋势看板~~（Q3 已于 2026-08-19 按用户要求移除，见 §4.5；`replay_identity_golden_set.py` 的 `--append-to-trend` 选项随之一并移除） | 否 | 2026-08-19：骨架完成，工具可用+27 组落盘（3 组人工确认、24 组 `unlabeled`），如实标 🟡。<br>2026-08-19 续：**I2 落地后升级为全量，标 ✅**——27 组冲突对现在全部有判定（0 组 `unlabeled`），ground truth 文件区分两类来源（`note` 字段标注"计划文档已确认"vs"L1 归一化几何验证判定通过/未通过，尚未人工复核确认"，不混为一谈）。用同一把尺子（`evaluate_identity_retrieval`，调用 `retrieve_verified_identical_cad` 即 L0+L2 合一）复验 I1+I2 合起来的真实效果：真孪生组 Recall=88/88=100%（未误伤任何真孪生）；假阳性组误报率=2/4=50%（不是 0%，但已从 I3 骨架阶段的 100% 降到 50%——新发现的 IMU182-100-003/004 被正确挡住，只剩已知的、几何上确实无法区分的那一对仍误报，见 I2 行的详细边界说明）。`test_identity_eval.py` 更新为对全量 27 组的断言（25 true_twin/2 false_positive/0 unlabeled、误报名单精确等于已知那一对、不含新发现的那对）。CLI (`replay_identity_golden_set.py`) 复跑验证：`true_twin_recall=1.0`、`false_positive_rate=0.5`、`unlabeled_group_count=0`。`compileall`/`check_databases.py`/`test_upload_flows.py`/`test_identity_retrieval.py`/`test_identity_eval.py`/`test_verify_identity.py` 全部通过。**这把尺子如实量出"找一样"现在的真实可靠性：真孪生零遗漏，假阳性从"完全挡不住"降到"只剩一个几何上无法区分的边界案例"——不是 100% 完美，但用真数据证明了真实进步，也没有掩盖剩下的那 1 个案例。**<br>**2026-08-19 续二（用户裁决后）**：用户将该边界案例（自制4↔拖链模拟2）裁决改标 `true_twin`，ground truth 变为 **26 true_twin + 1 false_positive + 0 unlabeled**。回放结果更新：真孪生 Recall=90/90=100%（比 88 多出的 2 个有向对来自新改标的组，同样全召回）；**假阳性误报率=0/2=0%**（唯一假阳性组 IMU182-100-003/004 被 L1 正确挡住）；误报名单为空；skipped 为空。验收标准"正例 Recall@K=100%、负例误报 0"**全部达成**。`test_identity_eval.py` 断言同步更新（26/1/0、误报率 0.0、误报名单空）。QA 第十二轮独立复验通过（重跑全绿，详见 §8） | 实现方（本轮对话） |

**实施顺序**：I1（1~2 天，纯查询期）→ I3 骨架与 27 组 ground truth 标注（与 I2 并行）→ I2（2~3 天，归一化验证）。**验收硬标准**：identity 模式在 27 组冲突对上的召回=100%（真孪生全找到）、误报=0（假阳性全击杀），用数字证明"找一样可靠"。诚实边界：即使 L0+L1，"数学上证明实体同一"仍不可能（需 B-Rep 同构算法）；保证的是"在当前可验证维度下全等"——对"同一零件跨装配重导出、可能改名"的真实场景，这是实用且可靠的"找一样"。

---

## 5. 三阶段实施计划（顺序以本节为准，状态以 §4 为准）

### 第 1 阶段：企业试点扩大前提（1~2 个月）

**目标**：企业敢把核心数据放进来；运行不再依赖个人电脑。

顺序与依赖：D1/D2 版本化 → O3 备份 → O1/O2 指标+健康检查 → O4 故障注入 → D4 字段。

| 周 | 工作项 | 出口标准 |
|---|---|---|
| 1-2 | D1+D2 版本化 | 台账/目录 schema 版本字段存在 |
| 3 | O3 备份 + 演练 | 恢复演练留档 |
| 4-5 | O1+O2 指标/健康检查 + O4 故障注入 | 告警可达；故障注入全绿 |
| 6-7 | D4 体积/更新时间（迁移方式）+ 浏览器三件套 | 结果卡片显示新字段 |

**出口条件**：D1/D2/D4 完成、O1-O4 完成、`test_upload_flows` + gates 全绿。

### 第 2 阶段：规模化（2~4 个月）

**目标**：准确率可证明；功能面补齐（增量管道、服务化、评测、NL、目录浏览）。

| 周 | 工作项 | 出口标准 |
|---|---|---|
| 1-3 | D3 增量索引管道 | 加模型不停服 |
| 4-6 | O5 服务化 + 并发验证 | 10 并发 p95<3s |
| 7-8 | Q1 黄金集 | 黄金集入 CI（Q3 nightly 趋势看板已于 2026-08-19 按用户要求移除，不再是待办） |
| 9-10 | D5 设计属性补齐主力装配 | 覆盖 ≥30%；Q2 属性查询转正 |
| 11-13 | N1-N3 自然语言检索 MVP（翻译层→现有引擎）+ N5 评测集 | "给我一个带法兰的轴承座"命中正确零件；MRR 基线入质量层 |
| 14-16 | L1-L2 文件列表与零件筛选（缩略图+组合筛选+分类人工复核回写） | 列表页可看图筛选；分类复核持久化且重建后仍生效 |
| 17-19 | L3-L4 零件库市面逻辑增强（左 facet 栏+排序+网格/表格切换；两级分类树+外购件批量归类） | 浏览形态对齐市面零件库；紧固件类下不再出现 housing 分类 |
| 20-23 | L5-L7 分类准确率升级（黄金集与基线 → 几何特征工程 → 轻量 ML 分类器+主动学习闭环） | 现状基线数字落地；黄金集上分类准确率相比基线有真实提升；人工复核回灌训练集的闭环端到端跑通 |

**出口条件**：增量管道可用、服务化并发达标、黄金集+nightly 上线、属性覆盖达标、NL MVP 可演示、L 列表可用。

### 第 3 阶段：价值兑现（4~6+ 个月）

| 周 | 工作项 | 出口标准 |
|---|---|---|
| 1-4 | M1 近似件/重复件报告 | 管理层可读的零件削减报表 |
| 5-8 | M2 PLM/ERP 连接器落地 | 图号反查/BOM 校验可用 |
| 9-12 | M3 组合条件筛选（若产品决策为补功能） | 分类+尺寸+材料+日期筛选可用 |
| 13-16 | N4 对话追问/重排闭环 | 缺失信息可追问；Top-K 附"为什么选它"；证据展示不破坏 |
| 持续 | Q2 真实图片语料扩充、D6 血缘完善 | — |

**出口条件**：M1/M2 可用；N4 对话闭环可用；企业化验收标准（第 3 节）全部达成。

---

## 6. 决策挂起项（含裁决条件）

| 状态 | 挂起项 | 裁决条件 | 当前建议 |
|---|---|---|---|
| ⬜ | 组合条件筛选（补功能 vs 移出验收清单） | 试点期工程师查询日志是否频繁出现"按材料/尺寸筛"诉求 | 试点了再定；倾向补（D5 数据到位后成本低） |
| ⬜ | 结果列表"更新时间"字段 | 与 D4 一并走 schema 迁移（不临时改） | 第 1 阶段 D4 执行 |
| ✅ 已裁决 | 大文件 deflection 调优 | 原 P3；需与 multimodal 索引重建绑定，避免 CLIP 输入口径漂移 | **随 P 组任务移除（2026-08-18）**——当前 508 条目录下图片检索已通过粗召回+磁盘缓存达到可用延迟（二次查询秒级），112s 最差单例属冷缓存一次性成本，不再单独立项；若未来出现"最大零件渲染不可接受"的真实反馈再恢复 |

---

## 7. 风险与外部依赖

| 依赖 | 说明 | 缺省影响 |
|---|---|---|
| BOM/工程图数据（D5） | 设计属性回填依赖企业资料，非代码可补 | 业务价值核心继续空转 |
| 真实零件图片（Q2） | 图片检索评测脱离构造性测试的前提 | 图片检索准确率无真实证据 |
| 自然语言评测集标注（N5） | 50-100 条"自然语言查询→零件"标注，需人工 | NL 验收停留在主观演示，无量化基线 |
| 自然语言评测集标注（N5） | 50-100 条"自然语言查询→零件"标注，需人工 | NL 验收停留在主观演示，无量化基线 |
| 分类树/同义词数据（N2） | **eCl@ss 开放数据优先（免费无限额）**；TraceParts `categorylist` API 仅一次性抓取作参考（有调用限额与条款，不 runtime 依赖） | 分类树只能自建种子，同义词表只能人工维护 |
| 缩略图渲染性能（L1） | 508 条全量缩略图须复用现有网格磁盘缓存（`VISUAL_CACHE_DIR`），否则每图冷渲染 0.3~2s | 列表首屏加载慢 |
| 分类人工复核（L2） | 自动分类纠错需要工程师逐件确认，覆盖表持续积累 | 分类错误只能停留在几何规则判断 |
| 外购件型号识别规则（L4） | 批量归类依赖型号/命名规则表（GB-T→紧固件等），初始需按现有 48 个外购件维护 | 外购件批量归类停留在人工逐个改 |
| 分类黄金集标注（L5） | 150~200 条分层抽样，每族 ≥15 条，需懂业务的人标注"应属于哪个族"，与 N5/Q1 同款教训 | 分类准确率停留在"未知/估计"，无法量化改动前后差异 |
| 低置信度复核持续投入（L7） | 主动学习闭环要求每次人工复核修正都回灌训练集，是持续性投入而非一次性 | 分类器训练完成即停滞，不会随使用"越用越准" |
| 真实 PLM/ERP 系统（M2） | 连接器的两个能力（图号反查、BOM 校验）已实现且可独立验证，但没有真实系统可端到端联调 | 无法证明"某个真实系统真的能用这两个接口对账"，只能证明接口本身行为正确 |
| Edge/Firefox 真实浏览器（Q4） | 需要真实浏览器人工冒烟；当前工具（Claude_Browser）是单一 Chromium 内核，不能切换渲染引擎 | 跨浏览器兼容性只有 Chrome 一份证据 |

风险控制：每阶段出口条件先于下一步启动；所有"宣称但未验证"的能力（如 DeepSeek 降级、缓存失效）优先补故障注入测试。

---

## 8. 审查记录

> 我（QA 负责人）每轮审查在此追加一条：核对了哪些完成标记、复验了哪些验收标准、结果如何。

| 日期 | 审查范围 | 结论 |
|---|---|---|
| 2026-08-17 | 计划初稿 + 追踪体系建立 | 28 项全部登记；O4/Q4 标记进行中（原因见 §4）；其余未开始，等待按序推进 |
| 2026-08-17 | D1/D2/O3/O4 独立复验（实现者标记 ✅ 后） | **四项全部确认通过，与实现者自证一致**。① D2：`schema_version=1` 覆盖 508/508、全库单一键集无异常键、`migrate --dry-run` 0 条待迁移、check_databases/data_status/gates R1-R4 全绿——迁移未破坏检索；② O4：故障注入 7 项全绿，日志确认模拟超时后结果仍返回（geometry 3/semantic 3/explanation=None）；③ O3：备份 3.5MB 归档 `verify` 通过（解压 508/508/508 一致）；④ D1：接线完整（脚本写 `rule_version`、`manifests.decomposed_parts_rule_version()` 读取、check_databases 非阻断提示），生产台账缺字段属预期低风险选择，字段在下次真实拆解时激活。**注**：D1 的验收是机制级（换机器重拆后数字可归因的最终效果需一次真实拆解才能闭环），O3 的"季度人工灾难恢复演练"仍按文档约定由人工执行，两项已列入后续跟踪 |
| 2026-08-17 | 按 §5 第 1 阶段顺序执行 D1/D2/O3/O4（实现方为本轮对话，非独立第三方复验） | 四项均有真实执行证据（见 §4 各行"完成日期"列的实测数据），标记为 ✅；**注**：本条是实现者自证完成，不是规则 4 所要求的"QA 负责人独立复验"——建议计划所有者按规则 4 抽查一遍再视为最终确认，尤其是 D1/D2 对生产 `cad_models.json`/台账做过的原地修改（已用逐条比对 + 全套回归验证安全，但值得再看一眼）。S1-S4/P1-P4/Q1-Q2/M1-M4 本轮明确跳过：均卡在外部依赖（真实 LDAP/SSO、5000+ 零件样本、人工黄金集或真实照片、前置项未就绪），不是遗漏。 |
| 2026-08-17 | 独立复验通过 D1/D2/O3/O4 后，按其指示的"下一批可立即推进项"续做 D4/O6（同样是实现者自证完成，未经独立复验） | D4 是本轮唯一对生产数据做**真实几何重计算**（不只是字段搬运）的项：备份→5 条冒烟（真实落盘验证其余 503 条字节不变）→全量 508 条后台执行 84.6s、0 失败→逐项复跑 check_databases/gates(R1-R4)/upload_flows/data_status 全绿。O6 的关键约束是不能改变 `expand_part_relations` 对 R2 门禁等既有调用方的同步语义，因此把"未就绪时不阻塞"这个行为限定在 UI 渲染路径的新分支里，`expand_part_relations` 本身未动一行逻辑；`../tests/test_kg_async_warm.py` 与 R2 复跑均确认这一点。**同样待独立复验**，尤其建议抽查：D4 的体积数值是否只在 `geometry_confidence == "high"` 时计算（不该给文本降级路径编造体积）、O6 的锁机制是否真的防住了 Streamlit 重跑触发的重复建线程（测试用 `threading.enumerate()` 计数验证过，但值得复看逻辑）。 |
| 2026-08-17 | 独立复验通过 D4/O6 后，按其指示续做 O1/O2（实现者自证完成，未经独立复验） | O2 范围做了主动调整（Streamlit 没有可用的应用级健康 HTTP 接口，改为编排层 exec 消费的脚本），已在 §4 表格里写明原因，不是偷偷缩水验收标准。O1 只完成"能做的部分"并如实标 🟡——指标采集/缓存命中率/告警判断逻辑都测过（`../tests/test_metrics.py` 9 项），但没有 Prometheus 和真实通知渠道，"告警"字面意义上没有发生，不能标 ✅；这与 S1 卡在没有 LDAP/SSO 是同一类型的诚实降级，不是执行力问题。**待独立复验**，建议抽查：`record_query` 是否真的在 `../app.py` 三条分支（成功+失败共 6 处）都接上了、`evaluate_alerts` 的阈值判断是否会在正常延迟下误报（`test_metrics.py` 的"正常状态不触发告警"用例覆盖了这点）。 |
| 2026-08-17 | **QA 独立复验通过 D4/O6（继 D1/D2/O3/O4 后的第二轮）** | **两项全部确认通过，与实现者自证一致。** D4：生产目录 `schema_version=2` 508/508、`updated_at` 508/508、`volume_mm3` 508/508 全部为数值且 >0（2~36,743,500 mm³，量级合理）；当前目录无低置信度记录，**"文本降级路径体积保持 None"是代码级保证（`extraction.py:169` 与回填脚本均置 None），但生产数据暂无可观察样本，属休眠分支**；端到端复验 `search_by_step` 返回 `GeometryHit(volume_mm3=99046, updated_at=2026-08-17T06:45:05+00:00)`，卡片链路可用；check_databases/gates(R1-R4)/data_status 复跑全绿。O6：锁 + `_kg_warm_started_for_mtime` 防重（test 3 断言重复调用线程数 before=1 after=1）；冷缓存 `ensure_knowledge_graph_ready()` 1ms 返回 False、后台 120s 内完成；就绪后 3ms 返回 True；`expand_part_relations` 契约不变（facts/candidates 两键）；生产缓存当前就绪（302KB、587 节点/2754 边）。**两点后续跟踪**：① D4 的 None 分支建议在将来出现低置信度记录时补一条数据级断言（当前无样本无法闭环）；② 体积回填后 `cad_semantic`/`multimodal` 索引未重建——`search_text` 与 CLIP 输入均不含体积字段，无口径漂移，已确认无需重建 |
| 2026-08-17 | **QA 独立复验 O2/O1（第三轮）** | **O2 ✅ 确认通过**：真实运行 healthy=true、0.367s（5s 预算内）、目录 508 + 双库 508 一致、KG 缓存按设计仅诊断；`test_health_check.py` 6/6（含故意破坏向量库目录的故障场景）。exec 探针替代 HTTP 的主动调整可接受（Streamlit 无应用级健康 HTTP 接口是事实，Docker HEALTHCHECK/k8s exec 是标准做法），不视为缩水。**O1 🟡 维持，但发现一个新缺陷**：`../tests/test_metrics.py` 在本机（中文 Windows）**确定性崩溃**（METRICS_TEST_EXIT=1）——第 5 组 `subprocess.run(text=True)` 用 GBK 解码子进程 UTF-8 输出（快照含"STEP 模型"等中文模式名），UnicodeDecodeError 导致 `result.stdout=None` 后 TypeError；"9/9 全过"在本机不复现（前 4 组逻辑断言全过，第 5 组 CLI 读回崩溃）。修法一行：`subprocess.run(..., text=True, encoding="utf-8", ...)`。另记录一条调参注意：真实 AppTest 后快照显示冷启动首查（含 BGE/CLIP 模型加载）p95=12.29s 触发延迟告警——逻辑工作正常，但建议将来加"最少样本数门槛"或排除首查，避免冷启动噪声持续误报。**结论：O2 完成标记有效；O1 在测试编码缺陷修复 + 复跑全绿前不能标 ✅** |
| 2026-08-17 | **QA 独立复验 M4/D6（第六轮）** | **两项全部确认通过**。M4：`result_display.cliff_ratio=0.7` 已入配置（既有校验管线自动覆盖，`test_retrieval_params` 全过）；`test_cliff_ratio_actually_affects_truncation` 证明配置真实接进 `_cliff_truncate`（0.7→截 2 条 / 0.4→4 条全保留），非摆设。D6：生产目录 `schema_version=3` 508/508、`imported_at`/`imported_by` 508/508；**`assembly_of` 484 非空 / 24 None，且 484 条与拆解台账 `origin_assembly` 逐条一致、集合完全相等（484 vs 484）、台账零件无遗漏**——与"484 拆解件 + 24 教学/单模型"基线精确对应，是强正确性信号；`test_catalog_lineage` 10/10 证明 imported_at 延续不变量（老记录跨重建保持首次导入时间、updated_at 对照前进、新记录不误延续）；check_databases 血缘覆盖率提示无输出（100%）。**D3 决策记录**：建议**暂缓**，触发条件写入——重建窗口 >30 分钟（目录 5000+ 量级）或试点用户出现"重建期间不可用"的实际投诉时再启动；若届时实施，必须沿用既有"临时目录构建 + 原子替换"模式（绝不原地 upsert 正在被读的 Chroma），并补中途崩溃测试。理由与 ANN 暂缓同源：16 分钟重建窗口在 ≤10 人试点下可安排停机执行，D3 解决的是尚不存在的问题，且它是这批里唯一涉及"写入正在被读的库"的并发安全改动，值得在规模压力（P1）之后再做 |
| 2026-08-18 | **QA 独立复验 N1/N2/N3（第七轮）** | **N1 ✅ 与 N3 ✅ 确认通过；N2 🟡 判定正确。** N1：降级链完整（无 Key/空查询/调用异常/超时四路全部退回 `search_by_text` 且永不抛异常）；`function_calling` 替代 `json_schema` 的修复有真实 400 依据（DeepSeek 只承诺 tool/function calling）；`_invoke_llm_translation`/`_to_structured_query` 拆分使映射逻辑可离线单测。**独立重跑 `test_nl_retrieval.py` 30/30 全过**，其中端到端 AppTest 在真实 Key 下完成翻译（应用日志 `nl_translated: true`、页面渲染"类别=轴承座, material=45钢, 关键词=带法兰"→族路由"箱体/支架类零件"→TEACH-CAD-001 置顶且携带 hybrid_retrieve 真实分数 0.841/BM25 1.000，非编造满分）。N3：属性精确匹配通道真实命中全库仅有的材料标注（TEACH-CAD-001）、类别硬过滤 82/508 且空族退化为全库、图号命中复用 `_identifier_matches` 不重新发明——全部用真实 508 目录验证。N2：机制完整（外部分类树 6 类/33 同义词已落盘、内置兜底表、精确→按长度降序子串两级匹配），**排序修复验证有效**（"轴承座类零件"正确归 housing 而非被短词"轴"抢先）；**数据来源未达验收标准（自建种子表替代 eCl@ss）→ 🟡 正确**，升级 ✅ 需产品决策：33 条种子表是否足以作为 MVP 上线（推荐：MVP 可上，eCl@ss 扩充走同一 JSON 加条目、零代码改动，作为持续数据任务），决策后按规则 4 复审。N4/N5 跳过理由成立（N4 与单轮会话模型冲突需新设计、N5 与 Q1 同卡人工标注）。回归全绿：compileall/check_databases/gates R1-R4/test_upload_flows/test_deepseek_fault_injection 无影响 |
| 2026-08-18 | **QA 独立复验 Q3/M1/M2（第八轮）** | **三项全部确认通过。** Q3：`nightly_gates.py` 复用 `test_retrieval_gates.py` 门禁函数逐字调用（非重写），结构化快照原子追加 + 365 条上限裁剪 + 损坏文件优雅恢复 + 模块全局状态跨次清空（`test_quality_trend.py` 8/8）；**真实产物 `quality_trend.json` 含 1 条真实全量档记录**（catalog 508 / regression_pass=True / 27 条质量指标 / 9 项数值指标，含 self_retrieval_coverage_rate、kg_disk_cache_hit_seconds、mean_relatedness_lift 等）；调度是部署配置（与 O1 webhook 同分工），不代建任务计划——判定边界成立。M1：`near_duplicate_report.py` 复用 `score_cad_similarity`（非新算法），两两 128,778 对实测 8.9s；**真实产物 6295 对 ≥0.85，top 命中正是此前并列分析识别的"客户物料编码 vs 供应商型号"孪生对**（110021025401-J-CRB06-D65-NM ↔ 怡合达 J-CRB06-D65-NM，score 1.0），以及 XC1-KJ/XC11-KJ 同装配复用件（`test_near_duplicate_report.py` 12/12 含此案例）；无自配对、无重复对、按分降序、带来源文件。M2：`plm_connector.py` 图号反查（精确优先→归一化退化，复用 `part_ids.py`）+ BOM 校验（去重/命中/未命中/空白过滤），**响应不泄漏内部检索字段**（无 search_text）；HTTP 层 200/404/400 语义正确（`test_plm_connector.py` 20/20）；"未接真实 PLM/ERP、只验证连接器能力"的范围说明如实。回归：compileall/check_databases/gates 回归层全过。**两点记录**：① StarletteDeprecationWarning（httpx→httpx2）出现于 O5 测试链，建议级，待依赖升级时一并处理；② `quality_trend.json`/`near_duplicate_report.json` 均已在 .gitignore，属运行产物不入库 |
| 2026-08-17 | **QA 复验 O1 测试修复（第三轮复验续）** | **修复确认有效，18/18 全绿，且是稳健修复**。① 编码缺陷：真实双环境验证——父进程带与不带 `PYTHONIOENCODING` 两种情况下 `test_metrics.py` 均全过（子进程环境显式 `PYTHONIOENCODING=utf-8` + 父进程 `encoding="utf-8"` 双端修复，不依赖控制台编码）；开发者先用"只改父进程"的真实子进程调用排除错误修法、再确认双端修法的过程正确。② `min_latency_samples=10` 门槛：双向用例验证（单慢样本不误报 / 10 样本后同样延迟正常触发），失败率告警不受影响；`metrics_snapshot.py` 走默认参数口径一致。③ `compileall`/`check_databases.py`/`health_check.py` 复跑全过，无连带影响。**O1 维持 🟡 的判定正确**——两处修复解决的是测试缺陷与调参问题，缺 Prometheus/告警投递渠道这一卡住 ✅ 的硬依赖未变，未擅自标 ✅，符合规则 2/5。O1 转 ✅ 的条件记录在案：接入真实告警目的地（O5 服务化或直连现有通知渠道）后复审 |
| 2026-08-17 | **QA 独立复验 O5（第四轮）** | **O5 ✅ 确认通过**。架构核查：薄壳零业务复制（只 import `search_by_*`）、手写序列化（`document_excerpt` 截 200 字、preview 图像不回原始像素且注明理由）、文件型任务存储（原子写，跨 worker 可见——实测复现过的 in-memory 丢失 bug 已按根因修复）、逐 worker 启动预热（哑查询真实走通 BGE）、错误分级（400 用户错误/500 内部/任务态承载后台异常）、`record_query` 全分支接线。独立验证：**隔离环境 21/21 全过，p95=2.597s < 3s**（healthz/metrics/文字/STEP 自检索携带真实体积/图片异步任务 done+404/并发条）；compileall/check_databases/health_check/test_health_check/test_metrics 复跑全绿，O2 健康逻辑拆到 `observability/health.py` 后 CLI 与 HTTP 共用一份、无回归。**两点记录**：① 并发条对环境敏感——我首轮与回归任务并行时 p95=4.15s 失败，隔离后 2.60s 通过（开发者测 2.45/2.25s）；不是产品回归，但 3s 验收线只在该机空闲状态成立，建议在测试/文档中标注"验收条件：空闲 4 核"；② 测试输出有一条文案矛盾（"任务在 90s 内完成 超时仍为 pending"，实际任务已 done，属测试消息变量残留，建议级）。**O5 解锁项确认**：/healthz 已 HTTP 化（O2 闭环）、/metrics 已对外暴露（O1 从 🟡 转 ✅ 只剩接真实通知渠道）、S2 审计钩子可在 API 层埋点、并发证据在案（单进程 4.76s 失败 → 4 worker 冷 18.7s 失败 → 预热后达标，过程用数据驱动定稿） |
| 2026-08-17 | **QA 复验 O1 收尾 + O5 两处小修复（第五轮）** | **O1 ✅ 确认通过，O 组 6 项全部闭环**。① `alert_delivery.py` 核查：Slack 最小公分母 payload、`ALERT_WEBHOOK_URL` 与 `DEEPSEEK_API_KEY` 同模式（未配置跳过/故障降级）、10s 超时、`skipped_no_alerts`/`skipped_no_destination`/`delivered`/`failed` 四态；**独立重跑 `test_alert_delivery.py` 8/8 全过**——真实本地 `http.server` 收到完整告警文本（逐字比对含两条告警），对端不可达返回 `failed` 不崩溃（stderr traceback 为预期警告日志）。② `metrics_snapshot.py` 接线确认（读快照→评估→有告警投递）。③ O5 两处小修复复验：任务完成断言消息已动态反映真实状态（"最终状态: done"），并发条空闲下 **p95=2.977s** 通过且已标注"空闲机器"前提。④ 回归：compileall/check_databases/test_metrics/test_alert_delivery 全绿。**O1 ✅ 判定边界确认**：投递机制端到端证明有效；真实通知目的地与定时触发属部署配置（一个环境变量 + 一条计划任务），与 O5"以测试通过而非生产运行作为判定"同一原则，不构成代码缺口。**遗留转部署清单**：配置 `ALERT_WEBHOOK_URL` + 计划任务周期调用 `metrics_snapshot.py`（建议 5 分钟级），两条都已写进 O1 完成说明 |

---

## 9. 变更记录

| 日期 | 变更 | 责任人 |
|---|---|---|
| 2026-08-17 | 初稿：基于试点放行后的全面复测（508 模型、R1-R4 全绿、面板/超时修复已验证）编制 | QA 负责人 |
| 2026-08-18 | **范围决策：删除 S（安全与审计）与 P（性能与规模）两组任务（共 8 项）**——系统定位为内部检索工具，不做企业多用户安全体系与万级规模扩展。清理范围：§0.1 总览（37→29 项）、§3 验收标准（删除鉴权与万级压测两条并重编号）、§4 的 4.1/4.4 两节整节删除、§5 阶段表（第 1 阶段 S1/S2 行与出口条件、第 2 阶段 P1/P2/P3 行与压测出口、第 3 阶段 M2 的 S3 权限后缀）、§6 决策挂起（ANN 引入删除、deflection 标记已裁决随组移除）、§7 风险表（LDAP/SSO、5000+ 样本、GPU 三行删除）。历史记录（§8 审查记录、§9 早期条目、§0.1 历史注记）保留原样——它们是对已发生事实的记录，不因范围调整改写。被删内容如需恢复，可从此条变更记录与 git 历史找回 | 用户（范围决策）+ QA 负责人（执行清理） |
| 2026-08-19 | **新增 I 组（3D 精确检索"找一样"，3 项，高优先级）**——用户需求：STEP 检索要精确找同一个零件，语义/图片保持相似。基于数据实测注册：指纹字段（族/计数/半径/体积/包围盒比例）508/508 全覆盖，但全库指纹全等组 **27 组/62 件**（含 M1 已确认真孪生 + 真不同件碰撞如自制4↔拖链模拟2）→ L0 指纹是候选身份、L1 归一化验证必须做。I1（L0 强指纹过滤+几何一致/相似分界）、I2（L1 归一化验证+27 组 ground truth）、I3（身份黄金集+验收口径：正例召回 100%、负例误报 0）。总览 29→32 项（未开始 7→10） | 用户（需求）+ QA 负责人（注册） |
| 2026-08-17 | 加入进度追踪体系：§0 标记规则、§0.1 进度总览、§4 各表加状态/完成日期列、§8 审查记录；O4/Q4 初始标记为进行中 | QA 负责人 |
| 2026-08-17 | 实现者完成 D1/D2/O3/O4（见 §4 完成日期列）；QA 独立复验全部通过并写入 §8；跳过项及原因记录于 §0.1 | 实现者 + QA 负责人 |
| 2026-08-17 | 按第 1 阶段顺序执行 D1（台账规则版本号）、D2（目录 schema 版本化 + 迁移脚本）、O3（备份/恢复演练脚本）、O4（DeepSeek 故障注入测试）；D2 迁移已实际跑过一次并对生产 `cad_models.json` 落盘（新增 `schema_version` 字段，其余字节不变，全套回归复跑通过） | 实现方（本轮对话） |
| 2026-08-17 | 续做 D4（体积/更新时间字段，新增 `../scripts/backfill_volume_and_timestamp.py` 并对生产 508 条数据实际回填：备份→`--limit 5` 冒烟→全量后台执行 84.6s、508/508 成功）与 O6（知识图谱后台异步预热，新增 `knowledge_graph_cache_is_warm`/`warm_knowledge_graph_cache_async`/`ensure_knowledge_graph_ready`，`expand_part_relations` 契约不变）；`../tests/test_kg_async_warm.py` 新增入正式回归套件 | 实现方（本轮对话） |
| 2026-08-17 | 续做 O2（新增 `../scripts/health_check.py`，只读探活脚本，实测响应 0.37~0.39s）与 O1 的可达成部分（新增 `../machining_unified/observability/metrics.py` + `../scripts/metrics_snapshot.py`，`../app.py` 三条查询分支接线延迟/失败率采集，`engineering.py`/`visual.py` 接线两个磁盘缓存的命中率采集）；O1 保持 🟡，因为真正的告警投递需要 Prometheus/通知渠道，这个环境没有；`../tests/test_health_check.py`（6 项）与 `../tests/test_metrics.py`（9 项）新增入正式回归套件 | 实现方（本轮对话） |
| 2026-08-17 | QA 独立复验通过 D4/O6，结论写入 §8；进度更新为 6 完成 / 1 进行中 / 21 未开始 | QA 负责人 |
| 2026-08-17 | QA 独立复验 O2/O1（第三轮）；O2 ✅ 确认，O1 维持 🟡 并发现 `test_metrics.py` 在中文 Windows 下确定性崩溃 | QA 负责人 |
| 2026-08-17 | 修复 `test_metrics.py` 编码缺陷：真实子进程复现确认根因是子进程默认按 GBK 写中文 stdout，父进程按 UTF-8 解码必炸；修法是子进程环境显式加 `PYTHONIOENCODING=utf-8` + 父进程 `encoding="utf-8"` 两边同时改（只改一边经真实调用验证仍会失败，不是理论猜测）。同时采纳复验指出的冷启动假阳性风险，`evaluate_alerts()` 新增 `min_latency_samples=10` 门槛，新增两条用例验证"单慢样本不误报"与"样本够了正常触发"两个方向。测试套件 9→18 项，全部复跑通过；`compileall`/`check_databases`/`health_check` 复跑确认无连带影响。O1 仍维持 🟡——两处修复解决的是测试缺陷和调参问题，不改变缺 Prometheus/告警投递渠道这个卡住 ✅ 的根本原因，未擅自改成 ✅ | 实现方（本轮对话） |
| 2026-08-17 | 完成 O5（服务化）。技术路线征询用户后选定新增 FastAPI 依赖（`pip install --dry-run` 确认零冲突）。新增 `../machining_unified/api/service.py`、拆出 `../machining_unified/observability/health.py` 供 CLI 与 HTTP 两个入口共用、`../scripts/run_api.py` 启动入口。10 并发验收标准过程中两次被真实实测推翻：单 worker p95=4.76s 不达标（GIL 争用）→ 改 4 worker 后第一次仍失败且更差 p95=18.7s（预热覆盖不全）→ 每 worker 启动时真实预热后复测两轮 p95=2.45s/2.25s 达标；异步图片任务在端到端测试中暴露真实架构 bug（进程内内存字典存任务状态，多 worker 轮询命中"没见过的" worker 时误判 404）→ 改为落盘任务文件。新增 `../tests/test_api_service.py`（21 项，含拉起真实 4-worker 子进程与 Windows 下用 `taskkill /T /F` 清理整棵进程树）。全项目回归复跑无影响 | 实现方（本轮对话） |
| 2026-08-17 | QA 独立复验 O5（第四轮）通过；指出两处非阻塞小问题（`test_api_service.py` 任务完成断言消息文案矛盾、10 并发验收未标注"仅空闲机器成立"），并指示 O1 收尾——接真实告警投递渠道 | QA 负责人 |
| 2026-08-17 | 新增 N 组（自然语言检索）5 项工作项（N1-N5），对应《3D机械模型分类检索系统调研与自然语言检索实现方案》第五部分"LLM 函数调用"路线；核心思路是"LLM 当翻译官、不重新造引擎"——N1 翻译层 / N2 分类树+同义词 / N3 接线现有引擎（含新写属性通道）/ N4 对话追问与重排 / N5 评测集。全部 ⬜ 未开始，排入 §5 第 2 阶段（N1-N3+N5）与第 3 阶段（N4）；§3 验收标准增加第 7 条；§7 增加两条外部依赖。总览计数 28 → 33 | 实现方（本轮对话） |
| 2026-08-17 | 先修复复验指出的两处小问题（消息文案改成动态反映真实状态；并发测试文档与断言补充空闲机器前提说明）。随后完成 O1 最后一块：新增 `../machining_unified/observability/alert_delivery.py`（Slack 兼容 webhook，`ALERT_WEBHOOK_URL` 环境变量配置，未配置/网络故障均优雅降级，与 `DEEPSEEK_API_KEY` 同一套模式），`../scripts/metrics_snapshot.py` 接线投递。新增 `../tests/test_alert_delivery.py`：起真实本地 `http.server`（不是 mock）证明投递机制真的发出网络请求、对端真的收到完整告警内容，另覆盖无告警不发送/未配置跳过/对端不可达降级三条路径，4 组全过。O1 标记 ✅，同时写明判定边界：投递机制端到端证明有效，但真实通知目的地与定时触发是部署时配置，不在这次范围内。O 组（可靠性与可观测）6 项全部完成。全项目回归复跑（compileall/check_databases/test_metrics.py）无影响 | 实现方（本轮对话） |
| 2026-08-17 | 按审查结论指示的"D3/D6/M4 无外部依赖可继续推进"，完成 M4（`ResultDisplayParams.cliff_ratio` 外置化，新增 `test_cliff_ratio_actually_affects_truncation` 证明配置真的接进截断逻辑）与 D6（数据血缘：`CATALOG_SCHEMA_VERSION` 升到 3，新增 `imported_at`/`imported_by`/`assembly_of` 三字段，`imported_at` 靠 `_load_previous_imported_at()` 在重建目录时按 part_id 延续、不被刷新；对生产 508 条数据执行迁移，`assembly_of` 非空 484/None 24 精确匹配已知拆解件与教学件基线；新增 `../tests/test_catalog_lineage.py` 用真实 STEP 文件证明延续逻辑）。`check_databases.py` 新增两项覆盖率探测。全部复跑（compileall/check_databases/test_retrieval_gates R1-R4/test_upload_flows）无回归 | 实现方（本轮对话） |
| 2026-08-18 | 完成 N1（LLM 翻译层）与 N3（结构化查询接线），N2（分类树/同义词）部分完成。新增 `../machining_unified/services/nl_search.py`（`translate_nl_query`/`_invoke_llm_translation`/`_to_structured_query`/`search_by_structured_query`/`search_by_natural_language`）、`../machining_unified/knowledge/terms.py`、`../data/config/classification_tree.json`；`../app.py`/`ui/components.py` 加"自然语言理解"复选框接入文字检索入口，不勾选时行为与之前完全一致（`test_upload_flows.py` 全量复跑无回归证实）。**过程中的真实修复**：① `with_structured_output()` 默认 json_schema 模式被这台机器的 DeepSeek Key 直接拒绝（400），改 `method="function_calling"` 后用真实网络调用验证通过，`translate_nl_query("给我一个带法兰的轴承座，材质是45钢")` 返回 `category="housing"`、`material="45钢"`、`keywords="法兰"`，与验收标准例句逐字对上；② `knowledge/terms.py` 的同义词子串匹配最初未按长度排序，"轴"（shaft）比"轴承座"（housing）先插入索引，导致"轴承座类零件"被误判成 shaft——用真实用例跑出来的 bug，修法是子串匹配按同义词长度降序尝试。N3 用真实 508 条生产目录验证（图号/属性置顶、类别硬过滤+空集合退化、`design_metadata` 精确匹配命中全库仅有的 3 条材料记录之一）。N2 如实标记 🟡：机制（外置 JSON、降级、与 N1/N3 接线）已完整，但验收标准要求的"eCl@ss 开放数据优先"未达成——本次 33 条同义词是根据现有 6 个几何族手写的种子表，不是外部数据源，需要说明清楚不能算完全达标。N4（对话追问）、N5（评测集）本轮未动，理由分别写在 §4.7 对应行（N4 排序在 N1-N3 之后；N5 需要人工标注黄金集，与 Q1 同一类外部依赖）。新增 `../tests/test_nl_retrieval.py`（30 项检查：分类树解析、翻译层降级三条路径+故障注入、schema 映射逻辑、N3 三种结构化查询在真实目录上的端到端验证、真实 AppTest 勾选复选框走通页面完整路径）。全项目回归复跑（compileall/check_databases/test_retrieval_gates/test_upload_flows/test_deepseek_fault_injection）无回归。**实现者自证完成，尚待独立复验**——尤其建议抽查：N2 的种子同义词表是否需要先接 eCl@ss 才能升级为 ✅、N1 的 `function_calling` 模式修复是否在真实 DeepSeek 环境稳定复现 | 实现方（本轮对话） |
| 2026-08-18 | 按"继续完成 INDUSTRIALIZATION_PLAN.md 所有任务"的指示，排查剩余 18 项未完成工作项，逐项核实外部依赖后确认：S1-S4（需真实 LDAP/SSO/反代）、D3（已有决策记录，暂缓）、D5（需企业 BOM 数据）、P1-P4（需 5000+ 零件样本/GPU）、Q1/Q2（需人工标注黄金集/真实照片）、Q4 Edge/Firefox（需真实浏览器人工冒烟，工具不可及）、M3（需 D5 数据）、N4（按 §5 排序在 N1-N3 之后）、N5（需人工标注，同 Q1）——以上 15 项确认继续受外部依赖阻塞，如实保留原状态，不勉强推进。识别出 Q3/M1/M2 三项无外部依赖、可独立完成，逐一实现：**Q3**（新增 `scripts/nightly_gates.py` 复用 `test_retrieval_gates.py` 的门禁函数、`ui/status_components.py` 新增 `render_quality_trend()` 趋势看板，真实跑通一次全量门禁并在浏览器里确认图表渲染）；**M1**（新增 `../scripts/near_duplicate_report.py`，复用 `score_cad_similarity` 做全库两两比较，508 条 128,778 对实测 8.9 秒，命中 6295 对，人工核实分数最高的候选确为真实存在的跨装配复用标准件）；**M2**（新增 `../machining_unified/services/plm_connector.py` + O5 服务壳两个新端点 `/parts/{part_id}`、`/bom/validate`，复用 `knowledge/part_ids.py` 图号归一化规则，如实标注"未接真实 PLM/ERP 系统，验证的是连接器能力本身"）。三项均新增独立测试套件（`test_quality_trend.py` 8 项、`test_near_duplicate_report.py` 12 项、`test_plm_connector.py` 20 项），全部通过；`test_api_service.py` 因与 nightly 全量门禁并行跑撞出一次性 p95 超标，隔离重跑确认 21/21 全过、非回归。全项目回归（compileall/check_databases/test_upload_flows）无影响。总览计数 13 完成→16 完成。**实现者自证完成，尚待独立复验** | 实现方（本轮对话） |
| 2026-08-18 | 执行 §10 专项任务（数据库整理与单一管理入口）：备份+验证 → 删孤儿向量库 `data/vector_stores/enterprise`（实现方执行）→ 删孤儿 `chat_history.json`/`tmp*.json`（触发永久删除安全拦截，实现方未绕过，如实说明后交还用户确认内容并亲自执行）→ §10.4 验收清单全过（check_databases/health_check/test_data_status/backup verify）→ 同步更新 CLAUDE.md §6。§10 状态改为 ✅ 已执行，待 QA 独立复验 | 实现方 + 用户 |
| 2026-08-19 | 用户在 §4.5 新增 Q5（黄金集回放骨架，总数 33→34），指示"三轨并进"：实现方做 Q5、用户/企业并行补 BOM 与标注数据、Q5 完成后 QA 复验。完成 Q5：新增 `../machining_unified/services/golden_set.py`（pydantic schema `GoldenQuery`/`GoldenSet`）+ `../scripts/replay_nl_golden_set.py`（CLI）+ `../data/runtime/NL_GOLDEN_SET_README.md`（标注格式说明）。三个检索分支（`hybrid`/`semantic` 复用同一次 `search_by_text` 调用、`nl` 走 `search_by_natural_language`）；负例字段单独算 `negative_hit_rate`，不混进 Recall/MRR。硬性要求"空集/文件不存在可正常运行"已验证（`load_golden_set` 对缺失文件返回空集不报错，CLI 退出码 0）；新增 `../tests/fixtures/nl_golden_set_sample.json`（6 条真实可验证样例，覆盖全部 5 种 query_type，明确非正式黄金集）端到端验证：真实检索引擎全部跑通零跳过，图号类型样例 hybrid 分支 Recall@10=100%/MRR=1.0/负例命中率 0%，另单独验证 NL 分支真实调用 DeepSeek 成功。新增 `../tests/test_golden_set.py`（26 项）。`compileall`/`check_databases.py` 复跑通过。总览计数 16 完成→17 完成（34 项）。**实现者自证完成，尚待独立复验** | 实现方（本轮对话） |
| 2026-08-19 | 新增 L 组（目录浏览与零件筛选）2 项工作项（L1 缩略图+组合筛选、L2 分类人工复核回写）：现有"数据状态与目录浏览"面板已具备文件列表/自动分类（part_family）/基础筛选，本组只补缺的三块——缩略图列（复用 `VISUAL_CACHE_DIR` 网格缓存）、组合筛选增强（尺寸范围/来源装配/外购件/设计属性）、分类人工复核回写（独立覆盖 JSON，重建时覆盖优先级高于几何分类，带审计字段）。另新增 §4.9 大模型赋能评估（研究项，不计入工作项计数）：A CLIP 跨模态对齐 / B CAD-LLM 预训练 / C 多模态 VLM 三方向的可行性表与触发条件——完整版均因 508 条数据、0 条零件描述、无 GPU、数据不出内网暂不落地；各自小版本（换 Chinese-CLIP、N 组翻译官形态、Q2 前置）已在表中注明。总览计数 35 → 37（L1/L2），§5 第 2 阶段追加 20-22 周行，§7 追加两条依赖。**实现方（本轮对话）登记，L1/L2 均 ⬜ 未开始** | 实现方（本轮对话） |
| 2026-08-19 | **L1/L2 已完成（另一会话实现，见 §4.8 两行完成说明）后，按市面零件库逻辑评估补充 L3/L4 两项未开始工作项**：L3（零件库市面逻辑布局升级——左 facet 栏 + 排序 + 网格/表格切换，L1/L2 已解决筛选维度+缩略图+复核，本项补浏览形态）；L4（两级分类树 + 外购件批量归类——2026-08-19 实测 GB/ISO/DIN/JIS 紧固件 100% 被几何规则判成 housing、48 外购件 37.5% 判成 housing，几何规则对标准件完全失效；批量归类跳过几何分类按型号识别 + 分类树升级两级）。总览计数 32 → 34（L3/L4 未开始），§5 第 2 阶段追加 17-19 周行，§7 追加外购件型号识别规则依赖。**实现方（本轮对话）登记，L3/L4 均 ⬜ 未开始** | 实现方（本轮对话） |
| 2026-08-19 | **针对"如何做到分类越准确越好"的完整路线图，登记 L5/L6/L7 三项工作项**（延续 L4 已发现的"几何规则对标准件失效"问题，给出系统性解法，而不是继续打补丁）。核心原则：粗分类（6 族+外购件大类）目标准确率 ≥90% 且可测量，不追求 100%——分类的系统角色是筛选/路由/展示，"找一样"的身份判定已由 I 组几何验证承担，两者职责不混淆。**L5**（分类黄金集与现状基线）：复用 `golden_set.py`/`identity_eval.py` 同一套三态标签+空集安全模式（不另起一套评测框架），分层抽样 150~200 条冻结测试集，先量出当前几何规则的真实准确率/F1/混淆矩阵——这个数字目前是未知数，此前的"50% 一致"评估样本太小不足为据。**L6**（几何特征工程）：全部基于现有 OCP API、零新依赖——面类型细分补 cone/sphere/torus、`BRepGProp` 补表面积/质心/惯量比、新增 D2 形状分布直方图（零训练成本、旋转不变的经典描述子）、面邻接统计；新字段只追加不改现有语义，检索打分是否使用是独立决策。**L7**（轻量 ML 分类器+主动学习闭环）：用 L6 特征在 L5 黄金集上训练 RandomForest，与几何规则准确率对比、谁高选谁；预测带置信度，低置信转 L2 人工复核；**闭环硬约束**——每次人工复核修正必须回灌训练集，否则标注等同浪费；新增依赖 `scikit-learn`，需按 O5 加 fastapi 同一决策流程先 `pip install --dry-run` 确认零冲突。三项实施顺序为 L5→（与 L4 并行/其后）→L6→L7，每步以黄金集真实数字验收，不接受估计值。总览计数 34 → 37（L5/L6/L7 未开始），§4.8 组说明追加"越准确越好"落地顺序段落，§5 第 2 阶段追加 20-23 周行，§7 追加两条依赖（黄金集标注、持续复核投入）。**实现方（本轮对话）登记，L5/L6/L7 均 ⬜ 未开始** | 实现方（本轮对话） |
| 2026-08-21 | **用户要求"从 L4 开始，让零件库分类更准确"，完成 L4 第①步（批量归类），标 🟡（第②步两级分类树导航待 L3 落地）**。新增 `../data/config/vendor_category_rules.json`（规则表）+ `../machining_unified/knowledge/vendor_classification.py`（`classify_vendor_part`/`vendor_category_options`）。**与 2026-08-19 登记时的计划有一处刻意偏离，已在 §4.8 L4 行详细记录**：不再把外购件类别写进覆盖 `part_family` 的 L2 覆盖表，因为 `part_family` 同时驱动 NL 检索类别路由、混合检索类别过滤、几何相似度打分三处下游逻辑，貿然扩大其取值范围波及面过大；改为新增独立只读字段 `vendor_category`，`part_family`/`KNOWN_PART_FAMILIES`/`FAMILY_LABELS`/检索链路零改动。规则表只收录有真实证据支撑的品牌/型号特征（紧固件：GB-T/JIS-B/DIN/ISO 前缀；轴承：SKF-62xx、ZZ 后缀；直线导轨：Hiwin MGN 前缀、"滑块"字样；同步带：ELATECH/HABASIT；丝杆螺母：型号明写"丝杆"/"螺母"；气动元件：SMC），不对缺乏依据的记录瞎猜类别。**真实数据核实**（63 个外购件，非计划行原估计的 48 个——台账后续又拆出更多）：25 条（40%）可信归类，逐条人工核对；38 条（60%，主要是缺乏公开型号规律的"怡合达"系列）如实标"未识别"，不编造。`storage/data_status.py` 的 `catalog_rows()` 新增 `vendor_category` 字段（只对 `is_vendor_part=True` 计算，非外购件恒为 `None`）；`ui/status_components.py` 新增"外购件类别"筛选与表格列。新增 `../tests/test_vendor_classification.py`（15 项，含全库真实覆盖率数字锁定）。`compileall`/`check_databases.py`/`test_data_status.py`/`test_catalog_thumbnails.py`/`test_catalog_browser_actions.py` 复跑通过，数据库无需重建。§0.1 总览 23✅/2🟡→3🟡/11⬜→10⬜（总数不变，L4 从未开始转进行中）。**实现者自证部分完成，尚待独立复验** | 实现方（本轮对话） |
| 2026-08-23 | **前端换栈（`WEB_FRONTEND_MIGRATION.md`，独立于本计划的 37 项工作项，用自己的 W1-W6 顺序跟踪）完成 W1（前端工程与构建链）并通过 QA 第十三轮独立复验**。新建 `../web`（Vue3 + Element Plus 骨架）；`../machining_unified/config/paths.py` 新增 `WEB_DIST_DIR`；`../machining_unified/api/service.py` 追加静态托管挂载（`../web/dist` 不存在时安静跳过，纯 API 模式可独立启动）。**过程中发现并修复文档附录 A 参考代码本身的两处真实 bug**（QA 用边界路径实测确认有效）：① 兜底路由拿到的 `full_path` 不带开头 `/` 而 `_API_PREFIXES` 条目带，`startswith` 判断恒为假，导致所有本该 404 的未知 API 路径被误判成 SPA 页面返回 200 HTML；② `/catalog` 同时是零件库前端路由和 W3 计划保留的 API 前缀（`GET /catalog/rows`），裸路径匹配到前缀会被误 404——加 `_FRONTEND_EXACT_ROUTES` 白名单在前缀判断之前拦截，而不是简单地把 `/catalog` 从前缀表里删掉（那会让 `/catalogfoo` 之类路径也被误判为 SPA）。QA 独立复验补充验证了路径穿越用例（`/catalogfoo`→404、`/catalog/rows`→404）与依赖锁定（`package-lock.json`），并指出两处遗留：README 缺前端构建说明（已补，见"Web 前端"一节）、工作区未提交（本条记录后随附一次提交）。`test_api_service.py` 21 项中 20 项通过（healthz/metrics/三检索分支/异步任务/并发 p95=2.523s<3s 全过），1 项失败（`自检索命中排名第一`，TEACH-CAD-001 查询 geometry 区第一名是 `自制2-0-66m-...`，Chamfer 距离 0.1284）——**QA 独立复验确认根因在 `cad/retrieval.py` 的 `retrieve_similar_cad_by_shape`，是早于本次 W1、随 I 组身份检索一起引入的既有改动，不在 W1 改动范围内**，本条记录仅登记跟踪：疑似候选池粗召回（`SHAPE_RERANK_CANDIDATE_MAX=40`）把自检索模型排除在候选池外或排到了榜首之后，待下一轮排查候选池构成，不在本次一并处理。`compileall`/`check_databases.py`（508/508/508）复跑通过。下一步按文档顺序进入 W4（Three.js 3D 查看器，文档标注最大风险项） | 实现方（本轮对话）+ QA 负责人（第十三轮独立复验） |
| 2026-08-23 | **完成 W4（Three.js 3D 查看器）第一版，最大风险项已验证可行**。新增 `GET /mesh/{part_id}`（`../machining_unified/api/service.py`）：复用 `cad/visual._mesh_triangles`（不是文档原建议的 `cad/viewer.step_mesh_payload`——后者模块顶部会注册 Streamlit 自定义组件，import 它会把纯 API 进程绑死在 Streamlit 运行时上；改用零 Streamlit 依赖的 `_mesh_triangles`，磁盘缓存不变，属于本次记录在案的刻意偏离），按 `top_k` 无关的固定预算（1800 三角面，与 `cad/viewer.py` 的 `MAX_TRIANGLES` 同值）做等间隔抽样后居中缩放，返回 `{vertices, indices}`（不做顶点去重，前端 `computeVertexNormals()` 得到的正是平面着色，效果与既有 VTK 缩略图一致）。新增 `../web/src/components/viewer3d/StepViewer3D.vue`：BufferGeometry + MeshPhongMaterial + OrbitControls，交互对齐 `cad/viewer.py`（拖动/滚轮即接管并永久停止自动旋转、`IntersectionObserver` 只让可见卡片继续动画循环）。**真实验证而非只看编译通过**：起 `web-dev`（Vite，代理到本机 8000 端口的 FastAPI）与 API 双进程，6 个真实 part_id 同屏渲染，用 `canvas.getContext('webgl').readPixels()` 读回帧缓冲像素统计（而不是人工肉眼看截图——这个工具的 Browser 面板未在前台显示时不合成画面，`computer` 截图会超时，`readPixels` 直接读 GPU 帧缓冲不受影响）：5/6 画布有 7.8%~19% 的非背景像素、颜色均值落在材质设定的蓝色调附近，确认真实几何被渲染，不是空画布；1/6（`630DTXT806-300-000`，13.7 万原始三角面的大装配）覆盖率仅 0.3%——排查证实是等间隔抽样后仍保留了完整包围盒范围（抽样前后 span 795→789，几乎不变），真正原因是 1800/132628≈1.4% 的抽样率让大装配表面出现大片空洞，这与 `cad/viewer.py` 对同一模型会给出的效果是同一个算法、同一个常量，**不是本次引入的回归，判定为已知的既有设计取舍，不在 W4 范围内处理**。过程中额外发现一处真实环境 bug 并修复：Vite 默认只绑定 IPv6 回环（`[::1]:5173`），这个工具的沙箱只能路由 IPv4 环回，导致 `preview_start`/`curl`/PowerShell 全部连接失败——`vite.config.ts` 显式加 `server.host: "127.0.0.1"` 后解决，且顺手把场景构建从"必须等 `IntersectionObserver` 先回调过一次"的强依赖里解耦出来（可见性现在只控制动画循环开关，不再控制建不建场景/画不画首帧），避免真实场景下浏览器把首次回调推迟导致卡片长时间空白。`../.claude/launch.json` 新增 `web-dev`（`npm --prefix web run dev`）配置。`npm run build`（含 `vue-tsc -b` 类型检查）通过，`ModelSearch` chunk 因 Three.js 正确懒加载独立分包（489KB gzip 123KB）。`compileall`/`check_databases.py`（508/508/508）复跑通过。**实现方自证完成，尚待独立复验**；下一步是 W2（模型检索工作区，把当前占位页面换成真实三分支检索结果，`StepViewer3D` 组件原样复用） | 实现方（本轮对话） |

---

## 10. 专项任务：数据库整理与单一管理入口（2026-08-18）

> 独立于 §4 的 33 项工作项——这是数据治理的一次性运维清理，单列跟踪。
> **状态：✅ 已执行（2026-08-18）｜ 执行人：实现方 + 用户 ｜ 待 QA 按 §10.4 独立复验确认。**

### 10.1 背景与决策（已确认，不再讨论）

- 用户提出"把项目数据库合成一个"；结论：**向量库不可合成单一 collection**（BGE 中文文本空间 vs CLIP 图像空间，合并后查询会跟错误空间比余弦）；**主目录 `cad_models.json` 不可入库**（schema 迁移/血缘/缓存键/原子重建全建立在"目录是文件"上）；**现有工具已构成单一管理入口**（`backup_data.py backup` 一次打包 + `health_check.py` 一次检查 + 数据状态面板一次展示）。
- 因此本次任务 = **清理遗留 + 固化单一管理入口说明**，不是合并数据库。

### 10.2 执行步骤（按序）

**步骤 0 — 安全前置（必须先做，删除前的快照）**
```powershell
.\.venv\Scripts\python.exe scripts\backup_data.py backup
.\.venv\Scripts\python.exe scripts\backup_data.py verify
```
确认新备份 508/508/508 一致后再继续。

**步骤 1 — 删遗留向量库（企业问答移除后的孤儿，3.8MB）**
```powershell
Remove-Item -Recurse -Force data\vector_stores\enterprise
```
预检确认：注册表（`database_registry.py`）只含两库；唯一代码引用是 `../scripts/migrate_data_layout.py` 的历史迁移映射（一次性工具，删除后该映射失效但脚本保持可运行、不报错）。

**步骤 2 — 删企业问答遗留聊天历史**
```powershell
Remove-Item -Force data\runtime\chat_history.json
```
预检确认：零活跃引用（企业问答已于 2026-08-17 移除）。

**步骤 3 — 删孤儿临时文件（先看内容确认是半截写入再删）**
```powershell
Get-Content data\runtime\tmpc13vkdgh.json
Remove-Item -Force data\runtime\tmp*.json
```
预检确认：`tmpc13vkdgh.json`/`tmpd5pujeuc.json`（917/918B，2026-08-18 09:41）疑似被杀进程中断的指标快照 mkstemp 残留；确认内容为半截 JSON 后删除。

**步骤 4 — 保留** `../data/runtime/near_duplicate_report.json`（已确认是 M1 近似件报告 `../scripts/near_duplicate_report.py` 的合法产出，非垃圾；已在 .gitignore）。

### 10.3 CLAUDE.md 更新要点（§6 两套向量数据库 章节追加）

1. **数据库单一管理入口**：一个备份命令（`backup_data.py backup`）+ 一个健康检查（`health_check.py`）+ 一个状态面板（数据状态）= 数据库的单一管理入口；
2. **不可合并的结论**：两套 Chroma collection 因向量空间不同（BGE 中文文本 vs CLIP 图像）不可合并成单一 collection；`cad_models.json` 主目录因承载 schema 迁移/血缘/缓存键/原子重建机制不入库；
3. **清理记录**：`vector_stores/enterprise`、`runtime/chat_history.json` 已随企业问答移除清理（2026-08-18）；`migrate_data_layout.py` 对应历史映射已失效但脚本保持可运行。

### 10.4 验收清单（QA 复验用，全部通过才可标 ✅）

```powershell
.\.venv\Scripts\python.exe scripts\check_databases.py    # 508/508 OK
.\.venv\Scripts\python.exe scripts\health_check.py       # healthy=true
.\.venv\Scripts\python.exe tests\test_data_status.py     # 面板采集不依赖被删文件
.\.venv\Scripts\python.exe scripts\backup_data.py verify # 新备份仍可还原
```
外加：grep 确认无活跃代码引用 `vector_stores/enterprise`/`chat_history`（`migrate_data_layout.py` 历史映射除外）；`../data/vector_stores` 只剩 `cad_semantic`+`multimodal`；`../data/runtime` 无 `tmp*.json` 残留。

### 10.5 审查记录

| 日期 | 范围 | 结论 |
|---|---|---|
| 2026-08-18 | 任务登记 | 预检完成：enterprise/chat_history 孤儿确认、tmp 为半截残留、near_duplicate_report 确认为 M1 产物、备份兜底确认。等待执行 |
| 2026-08-18 | 执行完成，§10.4 验收清单全过 | **步骤 0-3 均已执行，验收全绿**。步骤 0：`backup_data.py backup` 落盘 `backup-20260818T014855Z.zip`（3.5MB/15 文件），`verify` 确认 508/508/508 可还原。步骤 1（删 `data/vector_stores/enterprise`）由实现方执行——预检 `database_registry.py` 零引用、唯一代码引用为 `migrate_data_layout.py` 历史映射，删除后 `../data/vector_stores` 只剩 `cad_semantic`/`multimodal`。步骤 2/3（删 `chat_history.json`、`tmp*.json`）触发了永久删除文件的安全拦截，**实现方未强行绕过，如实说明后交还用户手动执行**——用户查看 `tmpc13vkdgh.json` 内容确认是指标快照 `mkstemp` 半截残留（结构与 `metrics_snapshot.json` 完全对应：`latency`/`failure_rate`/`cache_hit_rate`/`index_staleness_days`）后亲自执行了两条删除命令。§10.4 验收清单逐项复核：`check_databases.py` 508/508/508 OK；`health_check.py` healthy=true、0.341s；`test_data_status.py` 10/10 全过（含"采集不依赖被删文件"的显式断言）；`backup_data.py verify` 复跑仍可还原；grep 确认 `vector_stores/enterprise`/`chat_history` 零活跃引用（仅 `migrate_data_layout.py` 历史映射，符合预期）；`../data/vector_stores` 目录内容、`../data/runtime` 无 `tmp*.json` 残留均已现场核实。同步完成 §10.3 要求的 CLAUDE.md 更新（§6 追加"数据库单一管理入口"与"清理记录"两段）。**执行者自证完成，尚待独立复验。** |
| 2026-08-18 | **QA 独立复验 §10 清理（第九轮）** | **✅ 确认通过，任务闭环。** 独立重跑 §10.4 全部验收项：`check_databases.py` 508/508/508 OK；`health_check.py` healthy=true、0.413s（5s 预算内）；`test_data_status.py` 全过（面板不依赖被删文件）；`backup_data.py verify` 解压 508/508/508 一致可还原；现场核实 `../data/vector_stores` 仅剩 `cad_semantic`+`multimodal`、`../data/runtime` 无 `tmp*.json` 与 `chat_history.json`、`near_duplicate_report.json`（M1 产物）保留；grep 确认唯一引用为 `migrate_data_layout.py` 历史映射（预期）。CLAUDE.md §6 已含"数据库单一管理入口"与"清理记录"两段。**对执行过程的评价**：步骤 2/3 触发永久删除安全拦截后实现方未强行绕过、如实交还用户人工确认再执行——符合本项目的安全与如实原则，处理得当。§10 状态 ✅ 成立，无需回退。至此 33 项中 16 ✅ + 2 🟡（N2/Q4）+ 15 ⬜（全部外部依赖） |
| 2026-08-18 | **QA 独立复验 Q5 评测骨架（第十轮）——工具通过，首测即发现 N3 真实缺陷** | **Q5 ✅ 确认通过，且第一把尺子当场量出接线缺陷。** 工具验证：`test_golden_set.py` 26/26 全过（缺失文件→空集不报错、非法 JSON/坏 schema 明确报错、query_type 枚举约束、expected 非空、空集回放全零、MRR/Recall/负例公式、真实样例集端到端、NL 分支真实 DeepSeek、CLI 缺失路径 exit 0）；我用正确参数（`--path`）独立重跑 CLI 真实回放样例集：exit 0、无测试残留文件、`../data/runtime` 干净。**首测真实数据（6 条样例）**：hybrid/semantic/nl 整体 Recall@10 仅 16.7%/0%/16.7%；**只有图号类 100%（MRR 1.0，负例 0%），材料/类别/形状/功能 5 条全部 0%**。逐层归因（已验证）：① hybrid/semantic 材料 0% = 已记录的 BM25 零通道 + 设计属性已移出语义文本（预期，N3 属性通道是修法但只有 NL 路径可达）；② **新缺陷（N3）**：`search_by_structured_query` 先类别硬过滤、后属性命中，LLM 把"45钢的轴"翻成 category=shaft，而 TEACH-CAD-001 几何族是 housing → 属性匹配看不到被过滤掉的正确零件（实证：category=shaft+material=45钢→不在结果；category=None+material=45钢→置顶第 1）；③ 数据/命名错位：TEACH-CAD-001 文件名 shaft_keyway 但几何分类 housing，教学件族标签与功能描述长期不符。**已注册 N6 修复项**（事实不被推断过滤：图号/属性命中全库计算并入候选，类别只影响非确定性命中的排序）。**评价**：这把尺子的价值在首测即兑现——工具没编造"看起来不错"的数字，如实量出 5/6 零命中并定位到具体代码层缺陷，验证了"先立尺子再谈准确度"的决策。修复 N6 后黄金集回放是衡量是否真的变准的唯一口径 |
| 2026-08-18 | **QA 独立复验 N6 修复（第十一轮）** | **N6 ✅ 确认通过，修复方向与效果完全符合验收。** 代码核查：`search_by_structured_query` 已按指定方向重构——`pinned_records` 先在**全库**上分别经 `_identifier_matches`/`_attribute_matches` 计算确定性命中，类别过滤只划定非确定性候选范围，最终候选集 = "类别候选 ∪ 确定性命中"（命中记录即使不在类别候选内也被并入、可拿到 `hybrid_retrieve` 真实分数，非编造占位分），置顶逻辑不变。独立复现：`category=shaft + material=45钢` → TEACH-CAD-001 **置顶第 1**（修复前不在结果）；`category=plate + part_id=TEACH-CAD-001` 冲突场景同样保留命中。黄金集回放（QA 指定口径）：nl 分支整体 Recall@10 16.7%→**50%**，其中 **material 类 0%→100%**（2/2 全命中，超 ≥50% 目标）。`test_nl_retrieval.py` 33/33 全过（含新增"类别与属性/图号冲突时确定性命中仍置顶"回归用例）；`test_retrieval_gates.py` 回归层全过、`check_databases.py` 508/508/508 OK。**同时修正计划文档一致性**：§0.1 总览此前未同步 N6 完成（17✅/10⬜ 滞后），本轮更新为 29 项 / 18✅ / 2🟡 / 9⬜，N 组行同步。**评价**：这是"先立尺子→首测暴露缺陷→按指定方向修复→用同一把尺子证明变准"的完整闭环——从 Q5 首测 0% 到 N6 后 100%，数字说话，没有模糊空间 |
| 2026-08-19 | **QA 独立复验 I 组（第十二轮）** | **I1 ✅ 确认通过；I2 🟡 维持（判定正确，非实现缺陷）；I3 ✅ 确认通过（工具与回放链路），验收数字挂起用户裁决。无打回项。** ① **I1**：独立重跑 `test_identity_retrieval.py`（首跑 PowerShell 因 `2>&1` 合并 HF warning 的 stderr 误报 exit 1，去掉管道重跑显式捕获 `PYTHON_EXIT_CODE=0` 确认真通过）——27 组/62 件基线独立重算逐位吻合；27 组冲突对 identity 区有向对召回 92/92（即 62/62 组内全召回，含 3-4 件组）；30 个随机非冲突样本 identity 区零误报；字段缺失返回 None 防御有效；真实 STEP 文件端到端（XC11-KJ-N-585 查询 identity 区召回同组 4 成员、分数恒 1.0、geometry 区无重复）。另独立直接读 `cad_models.json` 核对三对争议组的 features 级指纹字段（体积/面/边/顶点/包围盒/圆柱半径）逐项全等（注意体积在 `features.volume_mm3` 而非记录顶层，我探针首版读错层级、已修正）。② **I2**：独立重跑 `test_verify_identity.py` 全过（真孪生两对验证通过且距离<阈值×0.8、已知假阳性对如实判定通过、IMU182-100-003/004 正确判定不通过且距离>阈值×2、不相关形状不通过、自比较 0.0、对称性、单对 0.546s<1s 预算）。**用自写实现（不同 RNG seed、900 点采样，不复用产品代码）独立重算四个关键对的归一化 Chamfer**：自制4↔拖链模拟2=**0.004402**（产品 0.005752，独立算的甚至更小）、IMU182-100-003/004=0.133900（产品 0.131201）、真孪生 110021025401↔怡合达=0.033171（产品 0.036797）、校准对 TEACH-CAD-001↔002=0.376140（完全一致）——三档分离清晰（0.004~0.037 ≪ 0.05 ≪ 0.13~0.59）。争议对三重独立证据链成立：指纹字段全等（体积 5228.7199、44 面/224 边/448 顶点、bbox [37.7,58.5,16.65]、半径 [1.6,3.0,9.7]）、MD5 不同（17a42dc5… vs 585f1068…）、**三角网格三角形数完全相同（1044 vs 1044）且 Chamfer 比已确认真孪生更小**——"同一占位几何体复制到两个概念角色、纯几何方法无法区分"的结论成立。I2 🟡 正确：①②④ 达标，③ 确实做不到，原因是数据边界。**建议级一处**：`verify_identity.py` 模块 docstring（第 17-18、40-44 行）校准数字（真孪生 0.010~0.024、争议对约 0.0002）与实测不符（真孪生 0.023~0.037、争议对 0.0058/0.0044），也与 §4.10 I2 行记录的 0.010~0.037 不一致，建议更新为实测值（阈值 0.05 判定不受影响）。③ **I3**：独立重跑 `test_identity_eval.py` 全过（缺失文件空集不报错、非法 label/单元素组拒绝、空集回放 recall/rate=None 不编造、unlabeled 不参与计分、27 组全量断言、CLI 缺失路径 exit 0）。全量回放：true_twin Recall=88/88=100%；false_positive 误报率=2/4=50%（骨架阶段 100% 已降一半）；误报名单精确等于 {拖链模拟2↔自制4}，IMU182-100-003/004 不在名单（L1 确实挡住新假阳性）；skipped 为空（无目录漂移）。**验收口径说明**：I3 验收原文"负例误报 0（I2 完成后）"当前实测 50% 未达——根因即 I2 🟡 的争议对（几何上确实相同），需用户对标签作裁决（改标 true_twin 则误报自然归零，或接受为已知限制）；工具本身（回放/CLI/趋势接线/三态标签/来源区分）全部验证通过，I3 的 ✅ 针对工具层成立。④ **回归**：compileall=0、check_databases=0（508/508/508 OK）、gates 快速档回归层全过、test_upload_flows 全量 AppTest 复跑通过（见记录）。§0.1 总览 32 项/23✅/3🟡/6⬜ 与 §4 各分组行核对一致（I 组 2✅/1🟡/0⬜ 正确）。**结论**：无打回；遗留两件事——用户裁决"自制4↔拖链模拟2"标签与 I3 验收口径；建议级修正 verify_identity.py docstring 校准数字。<br>**2026-08-19 裁决落地（第十二轮续）**：用户裁决该对改标 `true_twin`（按"找一样"需求几何一致即视为同一，语义角色区分交给图号/命名线索）。落地与复核：`identity_ground_truth.json` 改标（26 true_twin + 1 false_positive + 0 unlabeled）；`test_identity_eval.py`/`test_verify_identity.py`/`test_identity_retrieval.py` 断言与文案同步更新；`verify_identity.py` 与 `IDENTITY_GROUND_TRUTH_README.md` 文档更新（含校准数字修正为实测值 0.023~0.037/0.0058）；**重跑三套件全绿**——回放更新为真孪生 Recall=90/90=100%、假阳性误报率=0/2=0%、误报名单空、skipped 空；I2 行按规则 5 由 🟡 转 ✅（验收 ①②③④ 全部达成，③ 的"已知假阳性击杀"在改标后对应唯一假阳性组 IMU182-100-003/004 被正确击杀）；§0.1 更新为 32 项/24✅/2🟡/6⬜（I 组 3✅/0🟡/0⬜）。回归复跑：compileall/check_databases/test_identity_* 全绿 | QA 负责人 |

### 10.6 变更记录

| 日期 | 变更 | 责任人 |
|---|---|---|
| 2026-08-18 | 专项任务登记：数据库整理与单一管理入口（§10） | QA 负责人 |
| 2026-08-18 | 执行 §10 清理任务：备份+验证 → 删除孤儿向量库（实现方）→ 删除孤儿 chat_history/tmp 文件（安全拦截永久删除操作，改由用户亲自执行）→ §10.4 验收清单全过 → 同步更新 CLAUDE.md §6。状态改为 ✅ 已执行，待 QA 独立复验 | 实现方 + 用户 |
| 2026-08-18 | QA 独立复验 §10 清理通过（§10.5 记录），任务闭环 | QA 负责人 |
| 2026-08-19 | 修复 N6（Q5 黄金集回放首测发现的 N3 真实缺陷）：`search_by_structured_query` 原实现先按类别硬过滤候选集、再在过滤后的子集里做图号/属性精确匹配，类别一旦被 LLM 猜错就会把已确认的事实命中静默挤出候选集。按 QA 指定方向修复：图号/属性等确定性命中改为在**全库**范围计算，类别过滤只用于圈定非确定性关键词排序的候选范围，两者取并集喂给 `hybrid_retrieve`（确保命中记录也能拿到真实分数，不编造占位分）。用黄金集回放复验（QA 指定的验收口径）：`../tests/fixtures/nl_golden_set_sample.json` 上 NL 分支 material 类 Recall@10 从 0% → 100%（超过 ≥50% 目标）。新增回归 `test_category_does_not_filter_out_deterministic_hit`（`../tests/test_nl_retrieval.py` 33/33 全过）。全量回归（`test_retrieval_gates.py`/`test_upload_flows.py`/`test_golden_set.py`/`check_databases.py`）复跑无回退。§4.7 N6 行标记 ✅。**实现者自证完成，尚待独立复验** | 实现方（本轮对话） |
| 2026-08-19 | 完成 L 组（目录浏览与零件筛选）L1+L2 全部 2 项。**L1**：`cad/visual.py` 新增只读磁盘缓存缩略图 `cached_thumbnail()`，未命中不触发任何 STEP 解析；真实性能踩坑——第一版沿用全尺寸预览的 4500 三角面上限，全库实测 27.46s 远超 ≤5s 预算，把缩略图的 `max_triangles` 降到 150 后复测 **2.83s**（263/508 命中磁盘缓存）；`data_status.catalog_rows()` 新增 bbox_x/y/z/来源装配/外购件三组字段（直接读拆解台账，与 508 条台账逐条比对一致）；面板加尺寸范围滑块/来源装配多选/仅看外购件开关（与既有筛选叠加生效）、`ImageColumn` 缩略图列（`st.cache_data` 包裹避免每次交互重算）、选中行后"以此零件发起检索"按钮（复用 `search_by_step`+`render_geometry_results`，只读不写）。**L2**：`knowledge/manifests.py` 新增 `load_part_family_overrides`/`resolve_part_family_override`/`set_part_family_override`（原子写、族代码白名单校验、写后立即缓存失效）；`build_cad_catalog.py` 在 `search_text` 重算前应用覆盖——过程中发现并修正了自己此前写的一处错误注释：`search_text` 其实不读 `part_family`，覆盖只影响查询期的 BM25/知识图谱路由文本，已改成准确说明。真实构建验证（真实 STEP 教学样本）：TEACH-CAD-001 默认几何分类为 `housing`（与 N6 修复记录里"文件名 shaft_keyway 但几何族是 housing"的发现互相印证），覆盖后 `part_family` 生效、`search_text` 不受影响（设计如此）、查询期 `part_family()` 读到覆盖值、几何特征字段不受影响。**UI 交互验证方式如实说明**：浏览器自动化工具点不动 `st.dataframe`（canvas 渲染，与 N1 复选框的 react-aria 限制同类），改用 Streamlit AppTest 对两个动作函数做真实上下文验证，L2 验证到"选新分类→点保存→显示成功提示→覆盖记录真的落盘生效"完整闭环。真实浏览器确认面板展开、四个筛选控件渲染、`st.dataframe` 资源正常加载、无 JS 异常。新增 `../tests/test_catalog_thumbnails.py`（9 项）、`../tests/test_classification_override.py`（12 项）、`../tests/test_catalog_browser_actions.py`（7 项）。测试全程未污染生产数据（`part_classification_overrides.json` 测试前后均确认不存在）。全量回归（`compileall`/`check_databases.py`/`test_data_status.py`/`test_upload_flows.py`/`test_retrieval_gates.py`）复跑无回归。§4.8 L1/L2 均标 ✅。**实现者自证完成，尚待独立复验** | 实现方（本轮对话） |
| 2026-08-19 | 完成 N4（对话追问与重排）。新增 `../machining_unified/services/rerank.py`（`rerank_with_llm`，pydantic 结构化输出 + 优雅降级，与 N1 同一套设计）。新写防幻觉兜底（N1/N3 不需要，因为那两个通道 LLM 只翻译不排序）：丢弃候选外的幻觉 part_id、丢弃重复引用、被 LLM 漏掉的真实候选按原序补回、分数用原始 `hybrid_retrieve` 分不被 LLM 篡改。追问：信息不足时 `needs_clarification=true` 且不同时给不可靠排序。`../app.py` 新增 `nl_clarification` 会话状态 + 独立于表单的补充信息输入框，抽出 `_run_text_search` 供首次提交与追问补充复用同一套逻辑。真实 DeepSeek 调用验证两条分支都发生：精确图号排序、信息不足真实追问。UI 状态机用真实 AppTest 打桩 DeepSeek 调用层验证完整闭环（提交→挂起追问→补充→重新检索→结果渲染，全程无异常）。新增 `../tests/test_rerank.py`（24 项）+ `../tests/test_rerank_ui.py`（18 项）。全量回归（compileall/check_databases/test_upload_flows/test_retrieval_gates）复跑无回归。§4.7 N4 行标记 ✅ | 实现方（本轮对话） |
| 2026-08-19 | 用户新增 §4.10 I 组（3D 精确检索"找一样"，高优先级）：I1（L0 强指纹身份过滤）、I2（L1 归一化几何验证，击杀指纹碰撞假阳性）、I3（身份检索黄金集）；指示实施顺序 I1 → I3 骨架 → I2。完成 I1：`cad/retrieval.py` 新增 `compute_fingerprint`/`retrieve_identical_cad`。**先独立复现 27 组/62 件基线，不直接采信文档数字**——用取整容差口径（半径/包围盒 2 位小数、体积 1 位小数）对全库两两分组，复现结果与文档记载逐位吻合，确认这套取整口径就是基线本身的口径，`compute_fingerprint` 直接复用，不另定一套 epsilon（两套容差会算出不同组数）。`retrieve_identical_cad` 是独立分区，L0 只做候选身份不做身份证明——真孪生与假阳性两种指纹冲突都如实召回，击杀假阳性刻意留给 I2，不越界。`dto.StepSearchResult` 新增 `identical` 字段，`geometry`（相似区）显式排除已在 `identical`（身份区）的候选，避免两区重复展示；`IDENTITY_TOP_K=50` 固定宽松上限、不跟随用户返回数量滑块（指纹组天然很小，小滑块会砍掉召回，直接违反 62/62 验收）。真实验证：已知真孪生对（2 件组、4 件组）用真实 STEP 文件查询，identity 区精确召回全部同组成员且分数恒为 1.0；`api/service.py` 的 `/search/step` 同步暴露 `identical` 字段。UI 用真实 AppTest 走完整上传表单流程验证（不是直接调用服务函数），无异常，身份区正确渲染。新增 `../tests/test_identity_retrieval.py`（15 项：基线复现、27 组 62/62 有向对召回、30 个随机非冲突样本零误报、字段缺失防御、端到端真实文件）。全量回归（compileall/check_databases/test_upload_flows/test_retrieval_gates）复跑无回归。§4.10 I1 行标记 ✅。**实现者自证完成，尚待独立复验**——接下来按指示顺序做 I3 骨架 | 实现方（本轮对话） |
| 2026-08-19 | 完成 I3 骨架（按用户指示范围，如实标 🟡 不是 ✅）。新增 `../machining_unified/services/identity_eval.py`（`IdentityGroup`/`IdentityGroundTruth` 三态标签 pydantic schema、`evaluate_identity_retrieval` 对已标注组跑真实 `retrieve_identical_cad`，与 I1 同一套有向对统计口径）、`../scripts/replay_identity_golden_set.py`（CLI，`--append-to-trend` 复用 Q3 已建好的时间序列机制）、`../data/catalogs/identity_ground_truth.json`（27 组骨架，3 组用计划文档已明确认定的判断标注：2 真孪生 + 1 假阳性，其余 24 组如实标 `unlabeled`——没有替 I2 做归一化几何验证的判断）、`IDENTITY_GROUND_TRUTH_README.md`（I2 复核指引）。真实回放骨架数据：真孪生组 Recall=100%（4/4）；假阳性组误报率=100%（2/2，`拖链模拟2`/`自制4...` 互相误召回）——**符合预期的诚实结果**：I1 单独跑做不到击杀假阳性，这把尺子量出的正是"I2 完成前的真实缺口"，给 I2 一条明确的达标线（误报率需从 100% 降到 0%）。新增 `../tests/test_identity_eval.py`（20 项）。`compileall`/`check_databases.py` 复跑通过。§4.10 I3 行标记 🟡（工具与骨架完成，完整验收依赖 I2）。**实现者自证骨架部分完成，尚待独立复验**——接下来按指示顺序做 I2 | 实现方（本轮对话） |
| 2026-08-19 | 完成 I2（L1 归一化几何验证）并回填 I3 全量标注。新增 `cad/verify_identity.py`：质心归零+RMS 尺度归一+PCA 主轴对齐（8 种符号翻转消歧）→ 双向最近邻 Chamfer 距离（800 点采样，纯 numpy，单对 0.349s）；阈值 0.05 只用"不相关形状 0.12~0.44"和"真孪生 0.010~0.037"两组独立校准数据确定，**没有为任何已知案例调整**。新增 `cad/retrieval.retrieve_verified_identical_cad`（L0∩L1），`services/model_search.py` 接线：验证通过留 identity 区，未通过降级回 similarity 区参与正常打分（不丢弃）。**对全部 27 组冲突对做了普查**（不只是已标注的 3 组）：24 组（含 2 组人工确认）全部验证通过判定真孪生；1 组是已知假阳性；**新发现 1 组真实假阳性 `IMU182-100-003`/`IMU182-100-004`**（Chamfer=0.131201，量级与"不相关"校准组一致，L1 正确挡在 identity 区外）。**已知假阳性案例的诚实边界**（自制4↔拖链模拟2）：三种独立方法核实——指纹全等、归一化 Chamfer 距离 0.005752（比真孪生典型值 0.023~0.037 更小）、STEP 文件直接检查（MD5 不同但尺寸/面边顶点数/体积/半径完全一致）——三条证据一致指向"这大概率是同一个占位/模拟几何体被复制到两个不同装配位置代表两个不同概念角色"，不是"两个真实不同形状恰好指纹碰撞"。任何纯几何方法都无法区分，**这是数据本身的边界，不是实现缺陷**，如实标 §4.10 I2 行为 🟡（不是 ✅），已知案例这一条留给用户/领域专家判断如何处理。同步更新 `../data/catalogs/identity_ground_truth.json`：24 组从 `unlabeled` 改判（23 true_twin + 1 false_positive），`note` 字段明确区分"计划文档已确认"（2 真孪生+1 假阳性，独立来源）与"L1 归一化几何验证判定，尚未人工复核确认"（24 组，算法自动判定）两类来源，不混为一谈。**I3 升级为 ✅**：27 组全部有判定（0 unlabeled），回放实测真孪生 Recall=88/88=100%、假阳性误报率=2/4=50%（比骨架阶段的 100% 降了一半，新发现的案例被正确挡住，只剩已知那对几何上无法区分的案例）。更新 `../tests/test_identity_eval.py`（27 组全量断言，含误报名单精确匹配）、`../tests/test_verify_identity.py`（新增 IMU182-100-003/004 断言）。全量回归（compileall/check_databases/test_upload_flows/test_retrieval_gates/test_identity_retrieval/test_identity_eval/test_verify_identity）复跑无回归。§4.10 I2 标 🟡、I3 标 ✅，§0.1 I 组总览与总计数同步更新（已完成 22→23）。**实现者自证完成，尚待独立复验，且 I2 已知案例这一条需要用户决策** | 实现方（本轮对话） |
| 2026-08-19 | **QA 独立复验 I 组（第十二轮）通过**：三套件全绿 + 独立重算 Chamfer 佐证 + 回归全绿，详见 §8。**用户裁决**：自制4↔拖链模拟2 改标 true_twin（几何一致即视为同一，语义角色区分交给图号/命名线索）。落地：`identity_ground_truth.json` 改标（26 true_twin + 1 false_positive + 0 unlabeled）；`test_identity_eval.py`/`test_verify_identity.py`/`test_identity_retrieval.py` 断言同步；`verify_identity.py` docstring 校准数字修正 + 裁决结论、`IDENTITY_GROUND_TRUTH_README.md` 状态节更新；回放复跑真孪生 Recall=90/90=100%、假阳性误报率=0/2=0%、误报名单空。§4.10 I2 由 🟡 转 ✅（验收 ①②③④ 全部达成），§0.1 更新为 32 项/24✅/2🟡/6⬜。回归复跑（compileall/check_databases/test_identity_retrieval/test_identity_eval/test_verify_identity）全绿 | QA 负责人 + 用户 |
| 2026-08-23 | **QA 独立复验前端换栈 W1（第十三轮）** | **✅ 确认通过。** 8125 端口独立实测：`/` 200 HTML、`/model-search` 200、`/catalog` 200 HTML（未被误 404）、`/healthz` 200 JSON、静态资源 200 且 MIME 正确；未知 API 路径 `/search/nonexistent` → 404 application/json（不是 SPA 回退）；补充路径穿越用例 `/catalogfoo` → 404、`/catalog/rows` → 404（确认 W3 预留前缀不误伤）；`package-lock.json` 已提交锁定依赖。**两处 bug 修复独立确认有效**：`full = "/" + full_path` 修好前缀匹配（否则未知 API 路径会被误判 200 HTML）；`_FRONTEND_EXACT_ROUTES` 白名单修好 `/catalog` 页面路由与 API 前缀的冲突，且实现方注释里说明了为什么不采用"直接删前缀"这种更简单但错误的做法。隔离环境重跑 `test_api_service.py`：p95=2.457s<3s（首轮与并行负载冲突导致一次性 p95 超标，隔离后通过，与既有"并发验收对同机负载敏感"记录一致，非回归）。**1 项失败**（`自检索命中排名第一`）**归因核实**：命中详情 reason 字符串正是 `retrieve_similar_cad_by_shape` 写入的"归一化几何轮廓距离"字样，该函数是早于本次 W1、随 I 组身份检索一起落地的既有代码（`search_by_step` 第 228 行调用，W1 未碰这一行），确认与前端静态托管无关，属既有质量层问题，已记录跟踪，不阻断 W1。**两点遗留**（均非阻塞）：① README 缺前端构建说明——已补（"Web 前端"一节，dev/build/deploy 齐全）；② 工作区未提交——已提交（`6db54c2`）。结论：**W1 验收①②③全部达成，标 ✅**。 | QA 负责人 |
| 2026-08-23 | **QA 独立复验前端换栈 W4（第十四轮）** | **✅ 确认通过。** 8126 端口独立实测 `GET /mesh/{part_id}`：真实图号返回 200 JSON `{vertices, indices, triangle_count}`（TEACH-CAD-001：120 面/1080 顶点/360 索引，结构正确）；大装配 `630DTXT806-300-000`（13 万+原始三角面）正确封顶到 1800 面（16200 顶点/5400 索引），与 `cad/viewer.py` 的 `MAX_TRIANGLES` 常量一致；未知图号 404 JSON（`/mesh` 已在 `_API_PREFIXES` 内，SPA 回退不会吞掉它）；`vertices` 数值范围确认落在 [-0.5, 0.5]，居中+最大跨度缩放正确；`Cache-Control: public, max-age=86400` 已设置，重复请求 21ms（磁盘缓存命中，未重新网格化）——验收③达成。前端组件核查（`StepViewer3D.vue`）：BufferGeometry+OrbitControls+自动旋转，交互对齐 `cad/viewer.py`；**场景构建与可见性解耦**（首帧静态渲染不依赖 `IntersectionObserver` 是否已回调）判定为对实现方自己发现问题的合理加固，不是测试妥协；资源释放完整（geometry/material/renderer dispose、双 observer disconnect）。`ModelSearch.vue` 的 6 卡片验收现场保留良好注释，说明 W2 落地后替换、组件本身保留复用。**偏离文档一处**（用 `cad/visual._mesh_triangles` 而非文档建议的 `cad/viewer.step_mesh_payload`）核实理由充分——后者会 import Streamlit 组件注册，把纯 API 进程绑死在 Streamlit 运行时上，代码注释已写明。回归：`npm run build`（含 `vue-tsc -b` 类型检查）exit 0；`compileall`=0；`check_databases.py`=0（508/508/508）；隔离重跑 `test_api_service.py`：p95=2.695s<3s（首轮并行负载下 p95=3.784s 一次性超标，隔离后通过，同上一轮记录的负载敏感性，非回归）。**遗留（均非 W4 阻塞）**：① `自检索命中排第一` 仍未修复（§9 已登记根因指针，建议下一轮排查候选池粗召回构成）；② chunk>500KB 警告（优化项）；③ 一个并发会话产生的未跟踪文件（`零件分类身份为主改造实施方案.md`），实现方已正确排除在本次提交外，归属需用户确认，不影响 W1/W4 判定。**结论：W4 验收①②③全部达成，标 ✅。** 建议下一步：先排查 `自检索命中排第一`（直接影响 W2 要落地的 geometry 区排序可信度），再做 W2 会更顺 | QA 负责人 |
| 2026-08-23 | **完成 W2（模型检索工作区）**：三入口真实调用 O5、结果证据分层展示。新增 `../web/src/api/types.ts`+`client.ts`（`searchText`/`searchStep`/`searchImage`+异步轮询，字段直接照抄 `api/service.py` 的 `_*_hit_to_dict()` 序列化输出）、`../web/src/stores/modelSearch.ts`（Pinia，三种查询方式各自保留最近一次结果，对齐 `st.session_state.model_search` 的 mode 判断语义）、`GeometryResultCard`/`HybridResultCard`/`VisualResultCard` 三个结果卡片组件、`ModelSearch.vue` 全量重写（模式切换、上传、`top_k` 滑块、错误提示、结果分区渲染）。**明确排除在本次范围**：N1-N4（自然语言理解、LLM 重排、追问闭环）——O5 的 `POST /search/text` 目前只包一层 `search_by_text()`，没有暴露 NL/rerank 端点，界面留了一个禁用的占位复选框注明"随 W5 接入"，不假装功能存在；知识图谱关联同样待 W5。**真实数据端到端验证**（不是只看 build 通过），构造真实 STEP/图片文件上传并驱动实际 `<input type="file">`（`DataTransfer` API），非 mock：① 文字检索"带键槽的轴类零件"→ hybrid 区返回真实混合分数与族路由；② STEP 自检索（`TEACH-CAD-001_shaft_keyway.step`）→ identical 区正确命中自身（分数 1.0），geometry 区正确排除自身、展示两个真实相似候选（0.872/0.783，reasons 含真实 Chamfer 距离）——与 W1/W4 阶段验证过的 I1/I2 身份检索设计完全一致；③ 图片检索异步轮询→ 提交/pending/done 全流程走通，返回真实 CLIP 相似度（top1 0.956 为查询图片的源模型本身，符合预期）。三个结果区内嵌的 `StepViewer3D` 均用 `readPixels()` 确认渲染出真实几何（非空白画布）。**过程中的方法论教训**：手工在 Read 工具输出与 javascript_tool 参数之间复制超长 base64 字符串会静默损坏内容（字节长度不变但 SHA-256 不同，怀疑是某层文本处理做了字符替换）——改用"把测试文件写进 `web/public/`、在浏览器里用 `fetch()` 真实拉取"的方案后问题消失，测试完已清理该临时文件，不留痕迹。回归：`npm run build`（含类型检查）exit 0、`compileall`=0、`check_databases.py`=0（508/508/508）。**实现方自证完成，尚待独立复验**；下一步按文档顺序是 W3（零件库页） | 实现方（本轮对话） |
| 2026-08-23 | **完成 W3（零件库页）**。O5 新增 5 个 `/catalog/*` 端点：`GET /overview`（包装 `collect_data_status`）、`GET /rows`（包装 `catalog_rows`，508 条全量返回，分页/筛选交给前端本地处理——规模远低于 CLAUDE.md 记录的 ANN 索引门槛，不值得为此另起服务端查询协议）、`GET /thumbnail/{part_id}`（包装 `cached_thumbnail`，未命中磁盘网格缓存时返回空白占位图，与 Streamlit 版 `_BLANK_THUMBNAIL` 同一处理方式）、`GET /{part_id}/similar`（复用 `search_by_step`，只返回 geometry 区，对齐 `_run_search_from_row` 行为）、`POST /classifications`（O5 第一个写接口，复用 `set_part_family_override` 的族白名单校验+原子落盘）。前端新增 `../web/src/api/catalog.ts`+`catalogTypes.ts`、`CatalogBrowser.vue` 全量重写（概览卡片、六个筛选条件、508 行分页表格、选中行详情面板含 `StepViewer3D`+"以此零件发起检索"+分类复核表单）。**过程中发现并修复一个真实的并发正确性 bug**：`cad/visual.py` 的 VTK 离屏缩略图渲染管线按设计跨全库复用同一个 OpenGL 上下文，这在 Streamlit（单线程逐条渲染）下安全，但暴露成 HTTP 端点后，浏览器一页表格会并发发出约 20 个缩略图请求，FastAPI 把同步端点丢进线程池执行——WGL 上下文有线程亲和性，第一个请求把上下文绑定到某个线程后从不释放，后续请求即使加锁串行化、只要落在不同线程上依然会报 `wglMakeCurrent failed`（实测：整个进程生命周期内缩略图列从此永久性全部 500，不是偶发）。**加锁不能修，真正的修法是保证每次渲染都发生在同一个操作系统线程**——改用 `ThreadPoolExecutor(max_workers=1)` 专属线程池承接所有 VTK 渲染调用；修复前用真实并发请求复现（约 20 个并发请求里只有 1 个成功，其余全部 500），修复后同样的并发场景全部 200。回归：`npm run build`（含类型检查）exit 0、`compileall`=0、`check_databases.py`=0（508/508/508）。真实数据端到端验证（表格 508 行分页/筛选/缩略图并发加载全部通过、选中行 3D 预览+发起检索返回真实相似候选+分类复核保存后核实磁盘文件内容正确、测试产生的覆盖文件已清理不留痕迹）。**实现方自证完成，尚待独立复验**；下一步按文档顺序是 W5（知识图谱关系图 + N4 追问闭环——按 2026-08-23 已确认的范围裁决，不做质量趋势看板） | 实现方（本轮对话） |
| 2026-08-23 | **完成 W5（知识图谱关系图 + N4 追问闭环）**，按并发会话已确认的范围裁决（不做质量趋势看板，Q3 已移除）。O5 新增 `GET /kg/{part_id}`（包装 `expand_part_relations`，未就绪时返回 `ready=false` 不阻塞，对齐 `render_graph_relations` 的冷缓存处理）；`POST /search/text` 扩展 `nl_enabled`/`rerank_enabled` 两个独立开关（默认 false，行为与旧版一致）；新增 `POST /search/text/clarify` 承接追问补充后重新检索。**架构决定**：编排逻辑（`_run_text_search`）没有从 `../app_pages/model_search.py` 反向 import，而是在 `api/service.py` 里独立写一份——Streamlit 页面文件属于 UI 层，API 服务层不应该依赖它；两处保持行为一致靠代码注释互相提醒，不是共享函数体（已在两处注释里写明）。前端：`GeometryResultCard.vue` 新增仅对相似候选展示的 `KgRelations.vue`（facts/candidates 分层，对齐后端）；`HybridResultCard.vue` 扩展为同时承接 hybrid 与 reranked 两种数据（`RerankedHit` 是 `HybridHit` 附带一个 `reason` 字段，结构兼容）；`ModelSearch.vue` 的 NL/重排复选框从 W2 的禁用占位改为真正功能，新增追问 UI（对齐 Streamlit 版"候选信息不足，需要你补充"卡片）。**真实数据端到端验证，含两次真实 DeepSeek 调用**：① NL 翻译"带法兰的轴承座，材质是45钢"→ 正确识别 `material=45钢`→TEACH-CAD-001 命中，与 CLAUDE.md 记录的既有验收案例逐字对上；② LLM 重排"带键槽的轴类零件"→ 候选确实缺键槽信息，LLM 如实要求澄清（不是瞎排）→ 补充"仅按轴类零件族别排序"后返回真实重排结果+每条"为什么选它"理由；③ STEP 检索相似候选卡片展开知识图谱关联，facts（"拆自装配：IMU180-A01-000 装配"）与 candidates（族/功能候选）分层显示正确，identical 区correctly 不展示 KG（与设计一致）。**顺手发现并修复一处测试契约漂移**：`test_api_service.py` 断言 `/search/text` 响应含 `semantic` 字段，但该字段本次起从响应里移除（语义分支自 2026-08-17 起就不再单独展示，W5 把这条原则落到 API 契约里）——不是回归，是把既有产品决定补齐到 API 层，断言已更新为检查新字段，并新增 NL 端到端断言；隔离重跑 `test_api_service.py`：24/24 全过，p95=2.682s<3s。回归：`npm run build`（含类型检查）exit 0、`compileall`=0、`check_databases.py`=0（508/508/508）。测试用临时静态文件已清理。**实现方自证完成，尚待独立复验**；下一步是 W6（替换与交付验收，含三浏览器人工冒烟——这一项无法自动化，需要用户配合） | 实现方（本轮对话） |
| 2026-08-23 | **W6（替换与交付验收）——完成可由实现方独立完成的部分，如实标 🟡，不冒充全部完成**。已完成：① 生产构建（`npm run build`）+ 单端口验证——真实起 `uvicorn ... --port 8000`（不带 `--reload`，纯生产托管），逐条核实 `/`、`/model-search`、`/catalog`（裸路径）返回 200 HTML，`/catalog/rows`、`/catalog/overview` 返回 200 JSON，静态资源 200 正确 MIME，未知 API 路径 404 JSON，均与 W1-W5 各自独立验证过的行为一致，没有因为合到一个端口产生新问题；② 单浏览器（本工具的 Browser 面板）在生产端口上完整走一遍首页文字检索、零件库表格+缩略图并发加载，均返回真实数据、无控制台错误；③ 1280×720 视口复核 CLAUDE.md 记录的两条 Streamlit 时代 CSS 回归项——**结论是这两条历史 bug 在新前端框架下不适用**（Vue+Element Plus 不存在 Streamlit 那个透明 `stHeader` 组件，首行表格点击目标未被任何元素遮挡；页面内容高度未超出视口，滚动到底部验证通过），不是"确认修复"，是"这类 bug 的病根在旧框架，新框架从设计上就不会有"；④ README"Web 前端"一节核实仍准确（W1 时写的部署说明覆盖 dev/build/单端口托管，未过时）。回归：`compileall`=0、`check_databases.py`=0（508/508/508）。**明确没有做、且不该由实现方单方面做的三件事**（均已在文档/CLAUDE.md 里被专门点名需要人工）：① **停用 Streamlit（8503）**——这是切断当前用户唯一能访问的生产入口，属于"影响共享可见系统、难以撤销"的操作边界，需要用户明确授权切换时机，实现方不擅自停；② **停用/清理 `../app.py`/`../app_pages`/`../machining_unified/ui`**——同上，且文档本身写的是"保留为历史不删除...或按用户指示清理"，两种选项都要用户定；③ **三浏览器（Chrome/Edge/Firefox）人工冒烟**——CLAUDE.md 第 9 节明确写过"AppTest 无法渲染自定义组件"这类工具局限，本工具的 Browser 面板同样只是一个受控浏览环境，不是三个真实独立浏览器，不能代替这一项验收标准。**结论：W6 验收①（部署后浏览器走通全功能）②（服务层回归全绿）已达成；③（三浏览器人工冒烟）与切换/清理决策需要用户参与，标 🟡 如实反映**，前端换栈 W1-W6 六项工作项：5 项完成（W1/W2/W3/W4/W5）+ 1 项部分完成待用户参与（W6） | 实现方（本轮对话） |
| 2026-08-23 | **排查 §9/§8 登记的"自检索命中排第一"失败，确认是测试断言错误，不是检索缺陷** | **结论：`retrieve_similar_cad_by_shape`/`search_by_step` 无 bug，问题在 `../tests/test_api_service.py` 断言检查错了字段。** 直接调用 `search_by_step()` 复现：上传 `TEACH-CAD-001_shaft_keyway.step` 自身，`identical` 区第一条正是 `TEACH-CAD-001`（分数 1.0，reasons="指纹全等：族/实体数/面数/边数/顶点数/圆柱半径集合/体积/包围盒比例"）——这正是 I1/I2 身份检索设计要达成的效果；`geometry` 区因 `exclude_part_ids=identical_ids` 正确排除了已在身份区出现的自身记录，第一名换成另一个真实相似的不同零件（分数 0.8716，reasons 含"归一化几何轮廓距离 0.1284"），这也是设计好的行为——避免同一条记录在两个分区重复展示。旧断言 `body["geometry"][0]["part_id"] == "TEACH-CAD-001"` 检查的是错误的字段：自检索的正确落点是 `identical` 不是 `geometry`。**修复**：断言改为检查 `body["identical"][0]`（part_id 匹配 + score==1.0 + 携带真实体积），并新增一条"geometry 区不与身份区重复自身"的正向断言，确认排重逻辑生效。`test_api_service.py` 复跑：**21/21 全过**（此前 20/21，唯一失败项现已修复）。`compileall`/`check_databases.py`（508/508/508）复跑通过。此问题此前被 §9/§8 两处记录为"既有质量问题、待下一轮排查"，现已排查完毕并闭环，不需要再单独跟踪 | 实现方（本轮对话） |
| 2026-08-23 | **QA 独立复验"自检索命中排第一"断言修复（第十五轮）** | **✅ 确认通过。** 独立复现诊断：直接调用 `search_by_step()`，TEACH-CAD-001 自查询 identical 区为 `[('TEACH-CAD-001', 1.0)]`，geometry 区正确排除自身（列出的是自制2/自制4/拖链模拟2三个占位几何件，均为真实存在的相似候选，非编造）——确认与 I1/I2"身份与相似不混排"设计一致，旧断言检查 `geometry[0]` 是检查错了字段，不是检索缺陷。新断言（identical 区命中自身+分数 1.0+geometry 区不重复自身）在真实 API 套件中独立验证 PASS，且比旧断言更严格（额外锁了 volume 非空）。回归：compileall=0、check_databases=0（508/508/508）；提交 `1afe535` 只改了测试与文档 §9，未动检索代码，与诊断结论一致。**p95 说明**：隔离重跑一度 3.125s 超线，查实是本机同时有系统 Python 与 `.venv` 两个 Streamlit 实例抢 8503 端口（一个空转不占端口但占 CPU）+ 其它并发负载源，不是产品回归；已在用户确认后停掉多余实例（系统 Python 那个，`.venv` 实例与 `../.claude/launch.json` 配置一致予以保留），端口现唯一进程持有，符合测试 docstring 记载的"验收只在机器空闲时成立"前提。**结论：测试断言修复有效，`retrieve_similar_cad_by_shape` 无缺陷，此项彻底闭环。** 遗留：未跟踪文件 `零件分类身份为主改造实施方案.md` 确认属并发会话在制品，保留不碰，等对方自行提交 | QA 负责人 |
| 2026-08-23 | **QA 独立复验前端换栈 W2/W3/W5（第十六轮）** | **✅ 三项全部确认通过。** 8127 端口独立实测：**W2** `/search/text` 新契约完整返回 `{needs_clarification, hybrid, families, nl_structured, nl_note, reranked, rerank_degraded_reason}` 且**不含 semantic 字段**——契约变化有充分依据（CLAUDE.md 第 12 节：语义分支 2026-08-17 起不再单独展示，W5 把既有产品决定落到 API 契约，测试已同步断言"不含 semantic"，非越权）；`ModelSearch.vue` 核查：上传防御/追问状态清理/模式隔离/证据分层渲染均对标 Streamlit 版。**W3** `/catalog/rows`（508 条）/`/catalog/thumbnail`（真实 JPEG 6.5KB）/`/catalog/overview`/`/catalog/{id}/similar`/`/catalog/classifications`（无效族 400 校验拒绝）全部实测通过；**VTK 线程亲和性 bug 修复独立复验**——代码核查确认 `ThreadPoolExecutor(max_workers=1)` 专属线程池方案（注释详尽说明为何加锁不够：WGL 上下文线程亲和、FastAPI 线程池轮转跨线程调用导致永久 500），**并发实测 10 个并行缩略图请求全部 200、0 错误**；Vite 代理 `/catalog` 前缀冲突修复（与 W1 同一类坑在开发代理层复现并修复）代码存在。**W5** `/kg/{part_id}` 实测 `ready=true`、facts/candidates 分层返回（TEACH-CAD-001：facts=0/candidates=4）；**真实 DeepSeek 链路**：rerank 请求返回 `needs_clarification=True`+真实中文追问（"查询内容似乎不完整…请提供完整查询描述"），clarify 补充后再次走 LLM 判断；前端 `KgRelations.vue` 分层展示、`HybridResultCard` 承接 reranked；**无趋势看板实现**（W5 范围与用户裁决一致，Q3 已移除未捡回）。回归：`test_api_service.py` **24/24 全过**（从 21 项扩到 24 项，新增 NL/rerank 契约断言；隔离重跑 p95=2.764s<3s，首轮并行负载下 3.784s 一次性超标与既有"并发验收对同机负载敏感"记录一致，非回归）；`npm run build`（含 `vue-tsc -b`）exit 0；compileall=0；check_databases=0（508/508/508）。提交链完整：2be90ad(W2)→c641b31(W3)→58f8a36(W5)。**结论：W2/W3/W5 验收全部达成，标 ✅** | QA 负责人 |
| 2026-08-23 | **QA 执行切换 + 三浏览器冒烟（第十七轮）——W6 验收③闭环** | **✅ W6 至此全部验收项达成。** 按用户明确授权执行两项：**① 切换新前端**——8503 Streamlit 停用（端口已释放核实）、8000 单端口承载 Web+API（healthz 200、508/508/508 核实）；**② 三浏览器人工冒烟**（用户指定由 QA 执行）——用 Playwright 驱动**真实三个独立浏览器引擎**（Chrome 系统 channel、Edge 系统 channel、Firefox 153 Playwright 下载版），每引擎独立上下文，覆盖 W6 验收清单：首页渲染（默认路由→模型检索）、文字检索出结果（hybrid 卡片真实渲染 2 张，含 BM25/图谱/向量分数与功能候选）、STEP 检索（3 个 3D 画布真实渲染 + **identical 区"指纹全等"卡正确展示** + geometry 区含真实 Chamfer reason）、零件库（20 行/页表格 + 20 张缩略图）、SPA 深链路由、无页面 JS 错误——**三引擎各 6 项共 18/18 全部通过**。冒烟过程中两次"失败"均查实为测试脚本选择器问题（Element Plus 隐藏原生 radio input 不可点击→改点关联 label；结果卡片选择器层级错误），非产品缺陷；深查确认两个易误读点：STEP identical 区真实渲染（标题用"指纹全等"非"几何一致结果"）、文字检索 2 张卡片真实存在（初始断言选择器写错层级）。1280×720 视口复核：无顶栏遮挡/滚动问题（新框架下 Streamlit 那两条 CSS bug 病根不存在，与 W6 实现方结论一致）。临时脚本与截图全部清理，未污染工作区。**W6 遗留决策**：旧 UI 代码（`../app.py`/`../app_pages`/`../machining_unified/ui`）按用户决定**保留为历史不删除**（可随时切回 Streamlit）。**结论：W6 验收①②③ 全部达成，前端换栈 W1-W6 六项全部闭环** | QA 负责人 |
| 2026-08-24 | **QA 独立复验检索质量优化 P1 + R4 连带修复（第十八轮）** | **✅ 核心三问题确认修复，验收口径部分达标，如实记录。** 背景：领域专家审查指出文字检索三路打分的 3 处结构性问题（权重重复计入、ensemble 4 名断层、min-max 让"无结果"无法表达）+ 3 处非阻塞问题；QA 逐条代码取证确认全部成立；首次黄金集基线（29 条 QA 构造评测集，`../data/runtime/nl_golden_set.json`）实测：hybrid Recall@10=24.1%/MRR 0.212、描述类（category/shape/function/material）实际仅 ~9%、material 0%。**P1 修复独立复验**（`hybrid_retrieve` 重写为三路全语料排名 + 统一 RRF，`_langchain_ensemble_rank` 删除，BM25 原始分 0 不参与排名、min-max 仅展示）：代码核查确认三原问题消除；黄金集独立复跑 **hybrid 24.1%→31.0%、MRR 0.212→0.264、category 12.5%→25%（翻倍）、part_id Recall/MRR 100%/1.0**；nl 分支连带收益 31.0%→37.9%（独立复跑确认）。**回归全绿（独立确认）**：`test_api_service.py` 24/24（p95=1.711s，附带提速——去掉 EnsembleRetriever 开销）、`test_retrieval_gates.py` R1-R4 全绿（自检索 26/26、复用件事实边 138/138、图号覆盖 501/508=98.6%、4 个供应商件置顶命中）、compileall=0、check_databases=0（508/508/508）。**R4 连带 bug（P1 重构暴露，非原审查范围）修复复验**：`_pin_identifier_hits` 对多个图号命中用混合分 tie-break，语义（BGE）分量偶然命中会让较短匹配压过真正精确匹配（实测 `XC11-KJ-N-585` 被 `XC11-KJ@IMUC60-110-000` 抢位）；修法改为按自身图号长度降序决胜（更长=更精确），独立验证 4 个供应商件查询全部精确匹配排第一，且黄金集 part_id MRR 升至 1.0（意外收益）。**验收口径判定**：part_id ≥85% ✅（100%）；描述类翻倍 ⚠️ 部分（category 达标，material/shape/function 仍 0%——结构性边界：`enriched_text` 无属性词表，CLAUDE.md 第 11 节既有记载，P1 融合重构不解决，需 P2-b/数据）；material 从 0% 起来 ❌ 未达标；**负例命中率不上升 🟡 明确回归**（hybrid 0%→6.9%，nl 0%→10.3%——后者为 QA 复验发现、实现方原汇报未提及，semantic 保持 0%）。**结论：P1 三原问题修复有效、回归全绿、数字提升显著，但 §6 四条验收口径仅 2 条完全达标，P1 不应视为已完整验收**；负例命中率回归与 material 0% 两项登记为开放项移交 P2/后续独立评估 | QA 负责人 |
| 2026-08-24 | **QA 独立复验检索质量优化 P2-a（第十八轮续）** | **✅ 改名落地（数值中性）；❌ 长度归一化假设被正确证伪并回退（如实留痕，非掩盖）。** **改名 `graph_score`→`family_prior`**（全栈：`engineering.py`/`dto.py`/`api/service.py`/`model_search.py`/`retrieval_params.py`/`retrieval_params.json`/`../web/src/api/types.ts`/`HybridResultCard.vue`/旧 Streamlit `retrieval_components.py`/`test_rerank.py`；UI 展示文案"图谱"→"族先验"，诚实反映该分数真实来源是 `_family_score` 词袋重合、KG 图谱边从未参与打分）：grep 确认无残留（仅 KG 缓存 JSON 键名 `"graph"` 为合法历史引用）；独立复跑黄金集**精确回到 P1 后水平**（hybrid 31.0%/MRR 0.264、category 25%、part_id 100%/MRR 1.0、负例 6.9%/nl 10.3%）——证明改名数值中性无副作用。**长度归一化（Dice 系数）实现→实测→回退**：假设"长查询被虚词稀释"不成立——黄金集实测它不仅没修复负例命中率（仍 6.9%，两个失败案例根因是短查询词法近似打平、与查询长度无关），反而拖累整体（hybrid 31.0%→27.6%、category 25%→12.5%），已回滚并留代码注释与文档记录。**负例命中率问题交接**：从"P2-a 范围"移出为独立开放项，根因两条已定位（`XC3-KJ-555` 查询下同批次相邻件号 `XC3-KJ-25`/`XC3-KJ-8` 落在 8-9 名；`装配体` 类查询下 `TEACH-CAD-001` 因词法+族先验重合落第 10 名——均为真实相似件的边缘化排序，非误判榜首），定向修法方向：同批次件号显式区分度惩罚或负例反馈闭环。回归：`test_rerank.py` 全过、`npm run build`（vue-tsc）exit 0、`test_api_service.py` 24/24 与 R1-R4 全绿延续（改名数值中性）。**一处文档遗留不一致**：`RETRIEVAL_QUALITY_OPTIMIZATION.md` §6 验收口径仍写"负例问题在 P2-a 范围"，与正文"不再归入 P2-a 范围"矛盾，建议下次编辑时同步。**结论：P2-a 的改名部分 ✅ 完成；归一化部分正确否定并回退；负例命中率仍为 🟡 开放项**，P1+P2-a 整体：核心修复有效、两项开放项（负例回归、material 0%）如实登记，待 P2-b/定向修复/数据补齐后关闭 | QA 负责人 |
| 2026-08-19 | 用户实测反馈"结构化几何相似结果"分支给两个拓扑完全不同的零件（箱体壳体 vs 弯折钩状支架）打到 0.962 分——查证根因：本库 99.4% 零件缺设计属性，`score_cad_similarity` 实际只剩 5 个粗特征（族标签/包络比例/有无圆柱面/有无平面/加工特征候选交集），无一真正比较拓扑。修复：`cad/retrieval.py` 新增 `retrieve_similar_cad_by_shape`——粗特征召回候选池（top_k 的 8 倍，20~40 条硬上限）+ 复用 I2 已验证的归一化 Chamfer 距离对池内候选精排，`score` 改为 `max(0, 1-距离)`，真实距离数值写进 reasons 首项。`services/model_search.py` 的 `search_by_step` 接线。实测复现：同一查询下粗特征给 0.92~0.96 的两个候选，真实距离精排后降到 0.78~0.87，正确拉开区分度。**代价**：相似度分区变慢（候选池逐个算真实网格距离，实测约 5s，此前粗特征打分是毫秒级），设了候选池硬上限（40 条）防止 top_k 调大后失控。回归：compileall/check_databases（508/508/508）/test_upload_flows/test_retrieval_gates（回归层）/test_identity_retrieval 全部通过。这不是 §4 的正式跟踪项（未新增编号，未改动状态标记），记在此处仅为变更留痕 | 实现方（本轮对话） |
| 2026-08-19 | **用户要求整体移除 Q3（nightly 全量档+趋势看板）**："检索质量趋势（nightly 全量档）把这个功能删掉，不需要了"，经确认范围是"整个功能一起删（含夜间脚本）"。删除：`scripts/nightly_gates.py`、`tests/test_quality_trend.py`、`data/runtime/quality_trend.json`、`ui/status_components.py` 的 `render_quality_trend()`（含 app.py 调用与仅它需要的 `pandas`/`json` 导入）、`test_retrieval_gates.py` 里专为它准备的 `_metrics` 结构化镜像（8 处写入点，一并清理，不留给已删脚本消费的死代码）、`replay_identity_golden_set.py` 的 `--append-to-trend` 选项（复用的正是这套机制，机制没了选项也失去意义）。回归层门禁本身（`test_retrieval_gates.py` 的 R1-R4/质量层）不受影响，只是不再有人把历史结果画成趋势图。§4.5 Q3 行状态改为"🗑️ 已移除"（保留历史实现记录，不删除，只标注移除事实和原因）；I3 行"验收"列里"指标进 Q3 趋势看板"一句加删除线并注明机制已移除；§5 阶段表第 7-8 阶段移除 Q3 待办；§0.1 总览由 32/24✅/2🟡/6⬜ 改为 32/23✅/2🟡/6⬜/1 已移除。回归：compileall/check_databases（508/508/508）/test_upload_flows/test_retrieval_gates（回归层）/test_identity_retrieval 全部通过 | 用户（需求）+ 实现方（本轮对话） |
| 2026-08-23 | **前端换栈 W6 闭环（用户授权 + QA 执行）**：用户裁决"现在切到新前端，三浏览器冒烟你来走"。QA 执行：① **切换**——8503 Streamlit 停用（端口释放核实）、8000 单端口承载 Web+API（healthz 200/508/508/508）；② **三浏览器冒烟**——Playwright 驱动真实三引擎（Chrome/Edge 系统 channel + Firefox 153），每引擎 6 项共 **18/18 全部通过**（首页/文字检索/STEP 检索含 identical 区与 3D 画布/零件库/SPA 深链/无 JS 错误），两次脚本选择器"失败"查实为测试脚本问题非产品缺陷；③ **旧 UI 代码处置**——用户裁决保留为历史不删除（`../app.py`/`../app_pages`/`../machining_unified/ui` 保留，可随时切回 Streamlit）。QA 第十七轮结论写入 §8：W6 验收①②③ 全部达成。**前端换栈 W1-W6 六项至此全部闭环**（W1/W2/W3/W4/W5 ✅ 已完成，W6 ✅ 由用户授权 + QA 执行补齐验收③后闭环） | QA 负责人 + 用户 |
| 2026-08-24 | **检索质量优化 P1 + R4 连带修复 + P2-a 改名（详见 `RETRIEVAL_QUALITY_OPTIMIZATION.md`）**。P1：`hybrid_retrieve` 重写为三路（词法/语义/族先验）全语料排名 + 统一 RRF 融合，删除 `_langchain_ensemble_rank`（嵌套 EnsembleRetriever）——修复领域专家审查指出的三问题：①权重重复计入（词法实际 0.395 虚高）；②ensemble 只给前 4 名出分的硬断层；③BM25 min-max 让"库里没有"无法表达（`_rank_positive_scores` 只收正分）。黄金集（29 条，QA 构造）：hybrid Recall@10 24.1%→31.0%、MRR 0.212→0.264、category 12.5%→25%、part_id 100%/MRR 1.0。**R4 连带修复**（P1 暴露、非原审查范围）：`_pin_identifier_hits` 多个图号命中改按自身图号长度降序决胜（原混合分 tie-break 会让语义噪声把较短匹配排到精确匹配前）。P2-a：`graph_score`→`family_prior` 全栈改名（诚实反映分数来源是词袋重合，KG 图谱边从未参与打分）；**词重合长度归一化（Dice）实现→实测→回退**——假设不成立（负例两案例根因是短查询词法打平，与长度无关），且拖累整体（hybrid 31.0%→27.6%、category 25%→12.5%），回滚留痕。**遗留开放项**：负例命中率回归（hybrid 6.9%/nl 10.3%）移出 P2-a 范围待定向修复（同批次件号区分度惩罚等）；material/shape/function 0% 为 `enriched_text` 无属性词表的结构性边界，需 P2-b/数据。回归：compileall/check_databases（508/508/508）/test_api_service 24 项/test_retrieval_gates R1-R4/test_rerank/npm run build 全绿。QA 第十八轮独立复验通过并写入 §8。**尚未 git 提交** | 实现方（本轮对话）+ QA 负责人 |
| 2026-08-25 | **QA 只读代码审查（检索链路 8 核心模块 + Vue 前端）**：发现 1 高危 + 3 中危 + 4 低危/观察项，全部带代码证据、**未改任何代码**（详见 `RETRIEVAL_QUALITY_OPTIMIZATION.md` §8）。**H1** bbox 口径不一致：`cad/extraction.py:105` 用 `Add_s`、拆解脚本用 `AddOptimal_s`（拆解脚本注释明确记载 Add_s 会高估）——影响 L0 指纹包围盒比例与几何维度分，**待对照源文件重算核实**当前 508 条是否实际受影响。**M1** P1 重构后 family_prior 全稠密（`_family_score` 对全库几乎全正）→ RRF 名次被拉平、族先验实际贡献远小于权重语义，黄金集可验证。**M2** 相似度分支 Chamfer 失败候选保留粗特征分（可能虚高）→ 与 `1-distance` 成功候选混用，`_cliff_truncate` 断崖基准可能被污染。**M3** 前端默认 top_k=2 vs 后端/旧版 3（用户可见差异，一行修复）。**L1-L4** 无锁 BM25 缓存（性能）、图号兜底子串边界正则漏匹配（漏召回）、网格三级缓存键口径不一致、图片任务文件损坏时 404 语义。另登记：**根目录 .md 归档整理已完成**——`WEB_FRONTEND_MIGRATION.md`/`数据库重建复盘笔记.md`/`路线B实现方案_STEP零件B-Rep图神经网络分类.md` 移入 ``；`3D机械模型分类检索系统调研与自然语言检索实现方案.md` 从 git 恢复后一并移入 ``（解决计划文档/路线B 的断链引用）；根目录保留 7 个活文档。**注**：`零件分类-前缀系列含义表-待企业填写.md`（未跟踪文件）经用户确认系**用户手动删除**（非异常丢失），其内容使命由「数据补齐与试运行实施方案.md」D3 节承接，如后续需要可重建模板。**审查发现均为候选清单，未经确认不动手修** | QA 负责人 |

---

## 11. 数据补齐与试运行专项（2026-08-24 方案，2026-08-25 并入本计划文档）

> 本专项原为独立文件《数据补齐与试运行实施方案.md》，2026-08-25 经用户要求并入本计划文档（与 §4 D 组/M 组工作项一一对应，合并消除碎片）。**范围边界（先读）**：明确**不包含**①多人并发/真实负载（系统工程能力问题，与数据量无关）；②AI 语义理解依赖 DeepSeek 在线服务（外部依赖，喂数据不会让它离线可用）；③权限与操作留痕（内部检索工具定位，企业治理决策）。**本专项只回答一件事：怎么把检索结果的"准确性"从现在的水平，靠谱地往上提。**

### 11.1 现状基线（2026-08-24 实测，唯一依据）

| 指标 | 数值 | 来源 |
|---|---|---|
| CAD 目录总数 | 508 条（几个装配包拆解产物，非全厂库） | `check_databases.py` |
| 有材料/热处理/公差等设计属性 | 3 条（0.6%） | `collect_data_status()` |
| 外购标准件 | 63 条，25 条（40%）识别出商用类别，38 条（60%）未识别 | `test_vendor_classification.py` |
| 图号前缀 | 38 个，覆盖 434 条（85%），74 条无前缀（数字开头） | `build_part_prefix_classes.py` |
| 零件分类来源分布 | 前缀系列 406 条（80%）/ 几何自动猜测 77 条（15%）/ 外购型号 25 条（5%）/ 人工覆盖 0 条 | `test_part_classification.py` |
| 前缀系列真实含义 | 38 个前缀，**0 个填了业务含义**（全部占位"XX 系列"） | `../data/config/part_prefix_classes.json` |
| 检索结果反馈渠道 | 无——出错只能靠工程师口头反馈 | 现状核查 |

后续所有验收都以这张表的数字为基线对比，不用"看起来变好了"这种模糊说法。

### 11.2 目标与验收标准

| # | 验收标准 |
|---|---|
| 1 | 至少一条产线/一类常用装配的材料属性覆盖率提到 **≥50%**（不要求全厂 508 条全覆盖） |
| 2 | 外购件型号识别率从 40% 提到 **≥60%**（依赖 D1/D2 带来的真实型号样本，不是硬编码猜） |
| 3 | 38 个前缀里，**主力前缀（覆盖条数前 10 的）填上真实系列含义** |
| 4 | 检索结果具备"标记这条不对"的反馈入口，且反馈能落到一个我方能定期查看的地方 |
| 5 | 至少 2 位工程师完成 ≥2 周真实试用，产出 ≥20 条真实"系统判断 vs 工程师判断"对比案例 |
| 6 | **检索链路零改动、零回归**——本专项所有工作都是喂数据/加反馈通道，不改 `cad/`、`retrieval/`、`services/model_search.py` 的检索算法本身 |

### 11.3 工作项分解

**D1 材料/工艺属性补齐（企业主导）**：现状 `design_metadata` 仅 3/508 条非空，`score_cad_similarity` 里 11/15 个打分信号依赖它长期不生效；BM25 词法对属性恒零命中（`enriched_text` 不含属性行，CLAUDE.md 第 11 节既有边界）。怎么做：①企业整理 BOM 清单（字段对齐 `part_manifest.json`）；②我方用既有 `manifests.py` 回填逻辑喂数据，**不新增代码**；③每批导入后跑完整重建（build_cad_catalog → build_vector_index → build_unified_index → check_databases）。验收：`attributed_count` 相比基线 3 条实质提升；R1-R4 不破坏。

**D2 零件样本扩容（企业主导 + 我方导入）**：508 条非全厂库。企业持续提供真实 STEP；整装配无 BOM 走 `decompose_assembly_step.py`（先 --dry-run），资料包走 `import_assembly_package.py`；每批后完整重建。已知坑（CLAUDE.md §8 已验证）：中文裸 GBK 字节转义、`^` 之后是父装配、bbox 用 `AddOptimal_s`——脚本已处理，正常调用即可。验收：check_databases 通过、R1 自检索覆盖率不跌破 100%。

**D3 前缀系列含义表填写（企业主导，一次性）**：38 个前缀全占位。企业找熟悉图号规则的人填 `part_prefix_classes.json` 的 `label`（优先覆盖条数前 10：IMU=271、IMUC=45、XC=25、DTXT=12…）。验收：主力前缀 label 非空；`load_prefix_classes()` 是 lru_cache，改完需重启服务或清缓存。

**D4 分类精度做准：L5-L7 路线（双方协作，可选）**：**建议先跳过，等 D6 真实反馈显示分类错误造成困扰再启动**。如果做：L5 企业标 150~200 条黄金集（含 ≥30 条乱命名样本）→ 量出现状几何规则真实准确率；L6 我方加几何特征（面类型细分、D2 形状直方图，零新依赖）；L7 训练轻量分类器与几何规则比准确率、低置信度转人工复核并回灌。

**D5 反馈闭环（我方独立完成，不依赖企业先做什么，现在就能启动）**：①结果卡片加"标记这条不对"按钮；②O5 新增 `POST /feedback` 写接口，`{part_id, query, result_snapshot, reason, timestamp}` 原子落盘 `data/runtime/feedback.json`；③不做审批/统计面板，先能收集。验收：真实点击后 feedback.json 有记录；compileall/test_upload_flows 无回归。

**D6 试运行验证（双方协作，缺一不可）**：①企业挑 1~2 位工程师日常使用 ≥2 周；②每次系统与工程师判断不一致时用 D5 入口记录（哪怕系统碰巧对、工程师"看着不像"也要记）；③2 周后汇总 feedback.json 人工归因（数据缺口→回 D1、分类不准→回 D4、检索算法→超出本专项）。验收：≥20 条真实反馈 + 每条归因（数据/分类/算法三选一）——这是后续投入优先级的**唯一依据**。

### 11.4 实施顺序与依赖关系

```
D5（反馈闭环，我方独立）──────────────┐
                                    ├──→ D6（试运行，≥2周）──→ 归因清单 → 决定 D4 是否启动
D1/D2（企业持续投入，D3 一次性）────┘
```

D5 不依赖任何数据，**建议最先做**；D1/D2/D3 由企业按自己节奏投入，但至少要在 D6 开始前完成第一批；D4 明确排在 D6 之后，靠真实反馈决定要不要做，不预先投入。

### 11.5 验收清单（整体）

| # | 检查 | 通过标准 |
|---|---|---|
| 1 | D1 属性覆盖率 | 相比基线 3 条有实质提升（不设死数字） |
| 2 | D2 样本量 | `check_databases.py` 通过、R1 自检索覆盖率不跌破 100% |
| 3 | D3 前缀含义 | 覆盖条数前 10 的前缀 `label` 非空 |
| 4 | D5 反馈闭环 | 真实可用，`feedback.json` 有真实记录 |
| 5 | D6 试运行 | ≥2 位工程师、≥2 周、≥20 条案例、归因清单齐全 |
| 6 | 检索链路 | `test_retrieval_gates.py` 回归层 R1-R4 全程保持全绿 |

### 11.6 变更记录

| 日期 | 变更 | 责任人 |
|---|---|---|
| 2026-08-24 | 初稿：基于当日《工艺智核可行性评估》五条轨道展开为可执行方案，明确排除并发/LLM 依赖/权限三项 | 实现方（本轮对话） |
| 2026-08-25 | 并入本计划文档 §11（原独立文件删除），引用关系同步（D4 引用的《零件分类身份为主改造实施文档.md》现位于 ``） | QA 负责人 |
