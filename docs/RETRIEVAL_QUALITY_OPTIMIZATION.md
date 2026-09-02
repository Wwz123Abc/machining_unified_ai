# 检索质量优化方案（文字检索三路打分）

> 状态：**待实施**（2026-08-24 由 QA 编制；基于领域专家审查意见 + 首次黄金集基线实测，全部结论有代码/数据证据，非主观推测）
>
> 背景：文字检索主路径是"三路打分加权合并"——字面（BM25）+ 意思（向量/Ensemble）+ 常识（知识图谱类别分）。领域专家审查指出 3 处影响排序质量的结构性问题 + 2 处非阻塞问题 + 1 个根本问题（无评测依据）。QA 逐条独立取证确认**全部成立**，且首次黄金集基线实测数字与审查意见逐条对应。

---

## 0. 执行边界

- 本方案涉及 `../machining_unified/knowledge/engineering.py`（`hybrid_retrieve`/`_bm25_rank`/`_langchain_ensemble_rank`/`_family_score`）、`../data/config/retrieval_params.json`（权重）、必要时 `../data/runtime/nl_golden_set.json`（评测集）
- **改动会改变排序结果**，必须走完整验收：黄金集回放前后对比（Recall/MRR/负例命中率）+ 回归层全绿 + `test_api_service` 全绿 + QA 独立复验
- 权重调参（0.7/0.15/0.15、0.35/0.65）**当前无评测依据**——本方案第一步就是建立评测集基线，之后所有调参才有数字依据

## 1. 现状：三路打分与权重（代码证据）

```
主路径（hybrid_retrieve，engineering.py）:
  score = ensemble×0.7 + lexical×0.15 + graph×0.15

其中 ensemble 内部（_langchain_ensemble_rank）:
  EnsembleRetriever(BM25×0.35 + Chroma语义×0.65)  → RRF 融合 → 排名派生分
```

权重来源：`../data/config/retrieval_params.json` 的 `hybrid` / `ensemble` 两段，全部为手写值，无标定记录。

## 2. 审查发现的问题（全部经 QA 代码取证确认成立）

### 问题一：权重被重复计入（P1）

- `ensemble` 内部已含 `lexical 0.35 + semantic 0.65`，外层又单独加 `lexical×0.15`
- **实际生效**：词法 ≈ 0.7×0.35 + 0.15 = **0.395**（且外层 lexical 与内层 BM25 是同一 BM25 的两种形态，各计一次）；语义 ≈ 0.7×0.65 = **0.455**；常识 = 0.15
- 后果：配置里的数字不代表真实权重，调参者改 0.15 只动总权重三分之一

### 问题二：ensemble_score 硬断层（P1）

- `_langchain_ensemble_rank`：`ensemble.invoke(query)` 未指定 k，BM25Retriever **默认只取前 4 名**；RRF 只对两个 list 的并集出分 → **第 5 名之后 ensemble_score 直接归零**
- 占总分 0.7 的项只有前 4 名有分，其余 500+ 零件全靠 0.3 权重竞争
- 且 ensemble 分是排名派生的，N 变化绝对分漂移，与"断崖截断建立在绝对分上"互相污染

### 问题三：min-max 让"无结果"无法表达（P1）

- `_bm25_rank` min-max 归一后**最匹配的恒为 1.0**，哪怕完全不相关
- 后果：搜库里不存在的零件，榜首混合分仍被词法顶到高位，0.7×榜首截断形同虚设，永远"给 5 个凑数的"

### 问题四：graph_score 名不副实（P2）

- `_family_score` = 查询词 ∩ 族描述词 / 查询词数——**纯词袋匹配**，与 BM25 高度共线（同一分词、同一文本来源），等于把词法权重又抬一次
- 知识图谱（`build_knowledge_graph` 的圆柱接口边）**完全没参与打分**，图的构建只服务 `expand_part_relations`（KG 关系展示）
- 更准确的叫法是**族先验（family prior）**；且词重合未做长度归一，长查询被系统性压低

### 问题五：尺寸数值约束走文本匹配（P2）

- "内孔45""200 以内的板件"这类**数值约束**全链路走文本匹配，`design_metadata` 的尺寸/孔径从未进入打分
- 机械检索区别于通用 RAG 的本质需求：数值约束应走 metadata 硬过滤，而非 BM25 碰运气匹配 token

### 问题六：权重无评测依据（P0，根本问题）

- 0.7/0.15/0.15、0.35/0.65 全部手写，无任何基于评测集的标定记录
- 工具链已就绪（Q5 黄金集回放），只差标注数据——本方案用 QA 构造的初始评测集先立基线

## 3. 首次基线实测（2026-08-24，29 条评测集，top_k=10）

评测集：`../data/runtime/nl_golden_set.json`（29 条，五种 query_type 覆盖，每条含 source 来源标注；QA 按真实目录数据构造，**非真实工程师口述，数字会偏高**）

```
hybrid    Recall@10=24.1%  MRR=0.2118  负例命中率=0.0%
semantic  Recall@10=3.5%   MRR=0.0069  负例命中率=0.0%
nl        Recall@10=31.0%  MRR=0.3103  负例命中率=3.5%

按类型（hybrid）:
  part_id    85.7%  ← 图号通道基本正常
  material    0.0%  ← 全灭（BM25 零通道 + 语义窄带）
  category   12.5%  ← 几乎全灭
  shape       0.0%  ← 全灭
  function    0.0%  ← 全灭
```

**关键读数**：
- 剥掉 7 条天然容易的 part_id，描述类 22 条 hybrid Recall ≈ **9%**——真实水平比 24% 更难看
- semantic 3.5% 坐实"裸 BGE 分数在本库无排序能力"（问题二的天花板效应）
- nl material 75% 证明 N6 修复的属性通道有效，但 **hybrid 0% 意味着不勾翻译的用户搜"45钢的轴"就是 0%**

## 4. 修复方案（按优先级）

| 优先级 | 修复 | 说明 |
|---|---|---|
| **P0** | 评测集与基线 | ✅ 已完成（第 3 节）；需登记进计划文档 Q1 行/§9 |
| **P1** | 三路统一为一次 RRF（去嵌套 + 去重复加权） | 一石三鸟：解决权重重复、4 名断层、分数可解释 |
| **P1** | ensemble 全量出分（BM25 侧 k 放大到候选集规模） | 消除第 5 名后 ensemble_score=0 |
| **P1** | BM25 绝对下限门槛（min-max 只用于加权、不用于判断有无） | 让"库里没有"能被正确表达 |
| **P2** | `graph_score` 改名 `family_prior` + 词重合长度归一 | 诚实命名 + 修长查询偏差 |
| **P2** | 数值约束（尺寸/公差）走 metadata 硬过滤 | 召回质量肉眼可见提升 |
| **P3** | bge-reranker 重排 top20 | 评测集就绪后 1 小时可验证值不值得 |

## 5. TODO 清单（当前状态）

| # | 任务 | 状态 |
|---|---|---|
| 1 | 登记评测集与基线到计划文档 Q1 行/§9（注明"QA 构造、非真实工程师标注、会偏高"） | ⬜ 未做，仍留在本文档 §3，尚未搬到计划文档 |
| 2 | P1-a 统一融合：去 EnsembleRetriever 嵌套 + 外层重复加权，三路统一一次 RRF | ✅ 已完成（`hybrid_retrieve` 重写为三路全语料排名 + 统一 RRF；`_langchain_ensemble_rank` 已删除） |
| 3 | P1-b ensemble 全量出分：BM25 侧 k 放大到候选集规模 | ✅ 已完成（`_bm25_raw_scores` 对全部候选出分，RRF 排名不再受 k=4 截断） |
| 4 | P1-c BM25 绝对下限：min-max 只用于加权，另设绝对阈值表达"库里没有" | ✅ 已完成（`_rank_positive_scores` 只对 score>0 参与排名，score=0 恒不获得 RRF 贡献） |
| 5 | P1 修复后复跑黄金集：part_id ≥85% 不退化、描述类从 ~9% 上升、material hybrid 从 0% 起来 | ⚠️ 部分达标：part_id Recall@10 100%（≥85% 达标）；category 12.5%→25%（翻倍，达标）；**material/shape/function 仍为 0%，未达标**——根因是 `enriched_text` 结构性不含属性词（CLAUDE.md 第 11 节既有边界），P1 只重构了融合方式，没有新增属性通道，需 P2-b 或数据补齐才可能改变 |
| 6 | P2-a：`graph_score` 改名 `family_prior` + 词重合长度归一 | ⚠️ 部分完成，且改名≠修复：**改名部分已落地**（`hybrid_retrieve`/`dto.py`/`api/service.py`/`services/model_search.py`/`../web/src/api/types.ts`/`HybridResultCard.vue`/`ui/retrieval_components.py`/`retrieval_params.py`/`retrieval_params.json`/`../tests/test_rerank.py` 全部同步改名，UI 展示文案"图谱"改为"族先验"，独立复验：`compileall`+`vue-tsc -b`+`test_api_service.py` 24 项+`test_retrieval_gates.py` R1-R4 全绿）；**词重合长度归一被证伪并已回滚**——Dice 系数假设查询虚词稀释命中率，但黄金集实测它不仅没修复负例命中率（仍 6.9%，两个失败案例根因是 BM25 层面的问题，与查询长度无关），反而拖累整体（hybrid Recall@10 31.0%→27.6%、category 25%→12.5%），已改回原公式，代码内注释记录了这次证伪过程 |
| 7 | P2-b：数值约束（尺寸/公差）走 metadata 硬过滤 | ⬜ 未做，本轮明确推迟（见下方说明） |
| 8 | 回归：compileall / check_databases / test_api_service 24 项 / gates 回归层全绿 | ✅ 已完成，`test_retrieval_gates.py` R1-R4 全绿（含修复图号快速通道置顶排序的连带回归，见下） |
| 9 | QA 独立复验：重跑黄金集对比基线 + 回归 + 抽查降级路径，写 §8 第十八轮 | ✅ 已完成：QA 独立复跑黄金集（P1 后 hybrid 31.0%/MRR 0.264、category 25%、part_id 100%/MRR 1.0，nl 37.9%，均与实现方一致）+ 独立确认 R1-R4/24 项/compileall/check_databases + 独立验证 R4 连带修复 4 案例 + P2-a 改名数值中性复验；**§8 第十八轮已由 QA 本人落笔**（P1+R4 一行、P2-a 一行），此前实现方代填 ✅ 的流程越权已纠正 |

**本轮新发现并修复的连带 bug（不在原审查范围内）**：P1 重构后，`test_retrieval_gates.py` 的 R4 供应商件定向回归用例 `'XC11-KJ-N-585'` 从 PASS 变 FAIL——`_pin_identifier_hits` 对多个图号命中排序时依赖 `hybrid_retrieve` 的混合分，而混合分含语义（BGE）分量；BGE 在本库上已证实没有排序能力（CLAUDE.md 第 11 节），RRF 重构后语义分量偶然命中某个候选就会把它排到真正精确匹配前面。修法：图号命中之间改按自身图号长度降序排序（更长更具体的匹配优先），不再用混合分做 tie-break。修复后回归转绿，且黄金集 part_id MRR 从 0.9048 进一步升到 1.0000（意外收益）。

**QA 独立复验新增发现**：`nl` 分支黄金集指标同样受益（Recall@10 31.0%→37.9%，MRR 0.3103→0.3391，独立复跑确认），但其 `negative_hit_rate` 同步从 3.5%→**10.3%**（3/29），比 hybrid 分支的 6.9% 更高，实现方原汇报未提及这一项。三个分支（hybrid/semantic/nl）里 semantic 仍是唯一 `negative_hit_rate` 保持 0% 的分支，与"裸 BGE 无排序能力→分数普遍偏高、不会被词法/图谱证据带偏"的既有结论一致。

**本轮识别但仍未解决的问题**：黄金集负例命中率从 0.0%→6.9%（2/29 条），根因两条均已定位：① `'XC3-KJ-555'` 查询下，同批次真实相似的相邻件号 `XC3-KJ-25`/`XC3-KJ-8` 落在第 8-9 名（目标件稳居第 1-2 名，非误判榜首，但违反 §6 "负例命中率不上升"的硬性验收口径）；② `'装配体'` 类查询下，教学示例 `TEACH-CAD-001` 因强词法+族先验重合落在第 10 名（榜尾边界）。**P2-a 的词重合长度归一化已被验证不是这两个案例的解法**（见上方 TODO 6 的证伪记录）——两个案例都是短查询、词法层面的近似打平，与"长查询被稀释"无关。收敛这两个案例需要更定向的手段（例如同批次相邻件号的显式区分度惩罚、或负例本身进入训练/规则的反馈闭环），本轮未处理，移交给后续独立评估，不再归入 P2-a 范围。

## 6. 验收口径（修复是否有效，用数字说话）

- **P1 修复后黄金集对比**：
  - part_id Recall@10 保持 ≥85% —— ✅ 达标（100%）
  - 描述类（category/shape/function/material）hybrid Recall 从 ~9% **显著上升**（目标：至少翻倍）—— ⚠️ 部分达标（category 12.5%→25% 翻倍；material/shape/function 仍 0%）
  - material hybrid 从 0% 起来（BM25 下限 + 融合修复应让它受益）—— ❌ 未达标（仍 0%，`enriched_text` 无属性词表这一结构性边界，P1 融合方式改动不解决，需 P2-b/数据）
  - 负例命中率不上升 —— 🟡 **未达标，登记为待修复的独立开放项**（hybrid 0%→6.9%，nl 0%→10.3%，semantic 保持 0%；根因已定位为短查询下词法/族先验在相似件之间的边缘化排序，详见下方"本轮识别但仍未解决的问题"——该问题已于 2026-08-24 从 P2-a 范围移出，改为独立评估；在收敛前不得对外宣称此项验收通过）
- **回归全绿**：compileall / check_databases（508/508/508）/ `test_api_service` 24 项 / `test_retrieval_gates` 回归层 —— ✅ 全部通过（含 R4 图号快速通道置顶排序连带 bug 修复，QA 独立复核确认）
- **诚实边界**：评测集为 QA 构造，绝对数字会偏高；提升幅度比绝对值更有参考意义；真实工程师标注到位后需重新标定
- **本轮总体结论**：P1 三个原始问题（权重重复计入、4 名断层、min-max 无下限）已修复并有代码+数字双重证据，回归全绿；但 §6 四条验收口径里只有 2 条完全达标，1 条部分达标，1 条（负例命中率）明确未达标——**P1 不应被视为已完整验收，材料/负例两项需 P2 跟进后才能关闭本方案**。

## 7. 降级路径保持（重构不得破坏）

- 向量库不可用 → 退化为 BM25+族先验（既有 try/except，warning 随结果返回）
- **（2026-08-24 P1 重构说明）** 原"LangChain EnsembleRetriever 不可用 → 独立加权混排"这条独立降级分支已随重构取消——不是少做一层保护，是它要应对的中间组件（嵌套的 EnsembleRetriever）已不存在；真正的两条降级路径（向量失败→BM25+族先验、BM25 失败→族相似度）原样保留，代码注释已写明
- 图号置顶只调位置不改分数（既有原则，不得因融合改动丢失；2026-08-24 R4 连带修复后，多个图号命中之间改按自身图号长度决胜，语义分不再参与 tie-break）
- 断崖截断（cliff_ratio）与 top_k 语义不变

## 8. 代码审查发现（2026-08-25 QA 只读审查，全部带代码证据，未改任何代码）

> 背景：对检索链路 8 个核心模块（api/service、knowledge/engineering、cad/retrieval、cad/verify_identity、cad/extraction、cad/visual、services/nl_search、services/rerank + Vue 前端）做只读审查。发现 1 高危候选 + 3 中危 + 4 低危/观察项。**均为候选清单，未经确认不动手修。**

### 🔴 高危候选

**H1. bbox 口径不一致：`cad/extraction.py:105` 用 `BRepBndLib.Add_s`，拆解脚本用 `AddOptimal_s`**
- 证据：`scripts/decompose_assembly_step.py:209-214` 注释明确记载"必须用 AddOptimal_s：Add_s 在没有缓存三角网格时改用曲面控制点包络，会高估"（CLAUDE.md §8 同样记载实测 3180×2348×1952 vs 852×240×20 的差异）；但 `extraction.py`（目录构建路径）用 `Add_s` 且无任何说明
- 影响：教学/单模型件（build 路径）与拆解件（decompose 路径）的 bbox 口径可能不同 → 影响 `compute_fingerprint` 的包围盒比例（L0 指纹身份）与 `score_cad_similarity` 维度分
- 待核实：当前 508 条数据是否已实际受影响（需对照源文件重算才能定论；当前数据两类 bbox 精度模式不同——教学件整数如 40.0/80.0、拆解件带小数如 45.0/48.5/33.0——但可能源于源文件本身，不能据此断言已污染）

### 🟡 中危候选

**M1. P1 重构后 family_prior 全稠密 → RRF 权重语义失真**（engineering.py:501/504-505）
- `_family_score`（交集/查询词数）对全库几乎全部 >0（中文短查询总与某族描述词重合）→ `family_prior_ranks` 500+ 条全有名次 → RRF 名次差异被拉平（第 1 名 1/61≈0.0164 vs 第 500 名 1/560≈0.0018）→ 族先验实际贡献远小于配置权重 0.15 显示的语义
- 对比 lexical（BM25 原始分，很多为 0）与 semantic（Chroma 只返回 top-k）的稀疏性，三路信号不对称稀疏 → 融合权重语义失真。P1 的"正分才参与排名"对族先验这种"几乎总为正"的分数退化为人人有份
- 验证手段：黄金集对比（调 family_prior 稀疏性后看 category/shape 分层变化）

**M2. 相似度分支降级时分数语义混用 → 断崖截断基准被污染**（retrieval.py:372-375）
- Chamfer 计算失败的候选保留粗特征分（可能 0.9+），成功候选用 `1-distance`（实测 0~0.87）——同一结果列表混两种分数语义
- 若第一名是失败候选（粗特征分虚高），`_cliff_truncate` 以它为榜首基准（×0.7）会把真实几何候选全部截掉
- 触发条件：候选网格化失败（极端退化几何、源文件缺失）时

**M3. 前端默认 top_k=2 vs 后端/旧版默认 3**（web/src/stores/modelSearch.ts:29）
- 新前端 store 默认 `topK = ref(2)`，slider 绑定它（ModelSearch.vue:232）；后端 `TextSearchRequest.top_k=3`、Streamlit 版滑块默认 3
- 影响：新前端首次使用默认返回 2 条，与旧版 3 条不一致——用户可见的 UX 差异

### 🟢 低危/观察项

- **L1. `_bm25_index_for` 无锁进程内缓存**（engineering.py:416）：单进程多线程并发时可能重复建索引（性能损耗；CPython GIL 保证 dict 操作原子，不会读坏数据）
- **L2. `_identifier_matches` 兜底子串的边界正则**（engineering.py:556-567）：`(?<![0-9A-Za-z]){pattern}(?![0-9A-Za-z])` 要求自身名前/后不是字母数字——own_name 后紧跟字母数字时（如查询 "XC11-KJ-N-585-2" 匹配零件 "XC11-KJ-N-585"）会漏匹配，属漏召回非误召回
- **L3. `_mesh_triangles` 的 lru_cache 键是路径、磁盘缓存键是文件内容 MD5**（visual.py:112）：同路径文件被替换时进程内缓存不失效，三级缓存口径不一致（性能/一致性）
- **L4. 图片任务文件损坏时 `_read_job` 返回 None → `get_job` 判 404**（api/service.py:98-101/448-450）：语义上是"任务出错"却显示"job_id 不存在"；`_mesh_triangles` 大装配内存峰值（lru 128 × 单装配 ~28MB，多用户并发渲染大装配时需关注）

### ✅ 审查中确认扎实的部分（无问题）

- rerank.py 防幻觉设计（丢弃候选外 part_id、漏掉的真实候选按原序补回、空结果/空追问回退、degraded_reason 不冒充重排）
- api/service.py 任务存储（原子写临时文件 + replace、跨 worker 可见、异常收窄）
- verify_identity.py Chamfer 算法（QA 此前用自写实现独立重算吻合）
- 降级链：每条外部依赖（Chroma/BM25/DeepSeek）失败有明确降级目标 + `logger.exception` + 用户可见 warning，不静默

### 处理状态

| 项 | 状态 | 建议 |
|---|---|---|
| H1 | ⬜ 待核实 | 对照源文件重算几个教学件/拆解件 bbox，确认是否实际偏差；若偏差则统一口径（AddOptimal_s）并评估是否需重建目录 |
| M1 | ⬜ 待评估 | 黄金集对比验证 family_prior 稀疏性调整的效果 |
| M2 | ⬜ 待评估 | 降级候选分数语义分离（失败候选不参与断崖基准或标注降级） |
| M3 | ⬜ 待修 | 前端默认 topK 对齐后端 3（一行改动） |
| L1-L4 | ⬜ 观察 | 记录不阻塞；L4 的任务 404 语义可顺手修 |
