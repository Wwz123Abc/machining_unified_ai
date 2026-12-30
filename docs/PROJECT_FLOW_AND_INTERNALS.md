# 工艺智核（`machining_unified_ai`）项目流程与底层原理说明

> **文档说明**：本文档汇总整理了项目 **Text-to-CAD 参数化建模全流程** 与 **底层技术原理**，所有代码示例、字符长度、体积、面数与接口数据均基于项目真实源码与实测结果编写，适合新手快速建立完整、准确的底层心智模型。  
> **线上地址**：`https://cad.wwz.hk.cn` | **相关文档**：[PROJECT_OPTIMIZATION_PLAN.md](./PROJECT_OPTIMIZATION_PLAN.md)

---

## 一、一句话定位与全链路总览

**工艺智核（`machining_unified_ai`）**是一个集 **「3,091 历史 CAD 零件多模态智能检索（STEP / 中文 / 图片）」** 与 **「Text-to-CAD 参数化三维建模（国标知识注入 → AI 生成 `build123d` 代码 → 沙箱编译与自愈 → DFM 体检与多格式导出）」** 于一体的工业级 AI 辅助机械设计平台。

```mermaid
flowchart TD
    U["① 用户输入自然语言<br/>例：4040铝型材支架，带2个M6沉头孔"] --> KB["② 规则/关键词查表增强<br/>standards_kb.py (15 张卡片打分)"]
    KB --> MSG["③ 拼装 messages JSON<br/>固定 _SYSTEM_PROMPT + 国标卡片 → system<br/>原始需求 → user"]
    MSG --> LLM["④ 流式调用大模型 API<br/>generator.py (DeepSeek / Gemini)"]
    LLM --> EXT["⑤ 提取回复<br/>extract_python_code() → (中文规划, code 字符串)"]
    EXT --> AST["⑥ AST 静态安检 & SHA-256 缓存<br/>sandbox.py"]
    AST --> IPC["⑦ 临时派工单 request.json<br/>交给常驻热核子进程 _runner.py"]
    IPC --> EXEC["⑧ 静音 exec() 运行死文字 code<br/>在内存 namespace 造出 PARAMS 字典和 build() 函数"]
    EXEC --> BUILD["⑨ 调用 build(resolved_params)<br/>build123d → OCP → C++ OpenCASCADE 算出 shape"]
    BUILD --> CHECK{"⑩ 硬校验 & 可选 VLM 审图<br/>solids / is_valid / 四视图"}
    CHECK -- "不通过 (最多 2 次)" --> REPAIR["自动回炉 repair_cad_code()"] --> AST
    CHECK -- "通过" --> OUT["⑪ DFM 体检 + 导出 STEP/STL/mesh.json/SVG<br/>存档 session.json & 版本快照"]
    OUT --> UI["⑫ Three.js 网页 3D 展示<br/>支持旋转 / 剖切 / 爆炸视图 / 3,091 库查重"]
```

---

## 二、环节 1：规则/关键词查表增强（`standards_kb.py`）

### 2.1 它是不是 RAG？
* **按广义定义**：算 RAG（先 Retrieval 检索，再 Generation 增强生成）。
* **按狭义习惯**：不是典型向量 RAG。最准确的叫法是 **「规则/关键词驱动的轻量 RAG（Rule-based RAG）」** 或 **「动态查表 + 提示词注入」**。
* **为什么不用向量库查国标？** 因为 `M8`、`6205`、`4040` 需要 **100% 精确、零延迟**，用向量反而可能把 `M8` 误召回成 `M10`。而项目另一半查 3,091 个历史零件的 [cad_rag.py](../machining_unified/retrieval/cad_rag.py) 才使用 **`BGE + ChromaDB + BM25` 混合向量 RAG**。

### 2.2 标准分类说明（并非全是“国际标准”）
| 类别 | 代号 / 例子 | 真正属于什么 |
| :--- | :--- | :--- |
| 中国国家推荐性标准 | `GB/T 5277`、`1095`、`196`、`119`、`893/894`、`3452` | 中国国标（大多与 ISO 高度兼容，但不是国际标准） |
| 国际 / 北美行业标准 | `6xxx` 深沟球轴承、`NEMA 17/23/34` | 轴承代号通用 ISO；NEMA 为北美电气协会标准（行业通用） |
| 行业通用规范 / 经验值 | `2020/3030/4040/4080` 欧标铝型材、60 伺服、钣金折弯 | 厂商/行业约定，投产前需对照手册复核 |
| CAD 建模代码技巧 | `snippet_*`（加强筋、散热片、抽壳、齿轮、T型槽、装配体） | 不是标准，只是 `build123d` 防报错的稳健写法 |

### 2.3 现有全部 15 张卡片清单
1. `gb_metric_bolts` — **GB/T 5277 螺栓过孔与沉头孔**（M3~M16）
2. `gb_keyway` — **GB/T 1095 平键槽**（轴径 12~58mm）
3. `gb_bearings` — **深沟球轴承常用尺寸**（6004~6305）
4. `gb_tapped_drill` — **GB/T 196 螺纹攻丝底孔速查**（M3~M16）
5. `gb_alu_profile` — **常用工业铝型材规格**（2020 / 3030 / 4040 / 4080）
6. `gb_sheet_metal` — **钣金折弯工艺规范**（板厚 1.0~3.0mm、最小折弯半径/孔边距）
7. `gb_motor_flange` — **步进/伺服电机安装法兰**（NEMA 17 / 23 / 34、60 伺服）
8. `gb_dowel_slot` — **GB/T 119 定位销与调节腰型孔**（Ø3~Ø10 + `SlotOverall` 示例）
9. `gb_oring_circlip` — **GB/T 3452 O 型圈沟槽与卡簧槽**（含 GB/T 893/894 提示）
10. `snippet_rib` — 加强筋建模规范（嵌壁 `0.5mm` 防悬空）
11. `snippet_heatsink` — 散热片阵列模板
12. `snippet_shell_enclosure` — 壳体/盒体减法腔模板
13. `snippet_gear` — 高阶渐开线直齿轮 API（`machining_cad.spur_gear`）
14. `snippet_tslot` — 高阶 T 型槽工作台 API（`machining_cad.t_slot_profile`）
15. `snippet_assembly` — 多零件装配体规范（`Compound` + `.label`）

### 2.4 检索打分规则与建模策略库
* **正则精准命中**：`+3` 分（全部英数型号已采用 ASCII 负向环视，完美支持中文混排如 `"4040铝型材带2个M6沉头孔"`）
* **长关键词命中（长度 ≥ 3）**：`+2` 分
* **短关键词命中**：`+1` 分
* 按总分降序取前 `max_snippets = 4` 条（受 `2200` 字符预算控制）。
* **13 项建模策略知识库（`MODELING_STRATEGY_KB`）**：同步检索优先/备用几何构造方法（如开口卷筒、L 形弯杆、螺旋弹簧、反面沉孔、腰形槽等），供首次生成与第二轮策略切换修复使用。

---

## 三、环节 2：`system_text` 与 `messages` 真实拼接

以 **`"4040铝型材支架，带2个M6沉头孔"`** 为例（全程纯 Python 字符串处理，**`< 1 ms`，零提前调用 AI**）：

* **`_SYSTEM_PROMPT`（固定部分）**：人工提前写死在 [generator.py:30-75](../machining_unified/text_to_cad/generator.py#L30-L75)，共 **`3,580` 字符**，规定安全白名单、`machining_cad` 8 个高阶函数、`PARAMS` + `build()` 格式、`build123d 0.15` API 规范与“先规划再写代码”要求。
* **`kb_context`（动态部分）**：本次命中 3 张卡片（常用工业铝型材规格 5 分、GB/T 5277 螺栓 2 分、加强筋 1 分），共 **`1,148` 字符**。
* **拼接结果**：`system_text` 共 **`4,749` 字符**（约 `2,000~2,500` tokens，仅占大模型 `64K~1M` 上下文的 **2%~4%**，非常健康）。

最终发给大模型 API 的 `messages` JSON（首轮无历史对话时共 2 条）：
```json
[
  {
    "role": "system",
    "content": "<3580字固定_SYSTEM_PROMPT>\n\n## 自动检索到的工程标准与参考代码\n<1148字kb_context>"
  },
  {
    "role": "user",
    "content": "4040铝型材支架，带2个M6沉头孔"
  }
]
```
*(若为第 2 轮修改，中间会自动插入最近 12 条历史对话，并在末尾 `user` 中附上当前代码与参数值。)*

---

## 四、环节 3：流式调用大模型 & 拆分回复（`generator.py`）

* **`_invoke_chat()`**：统一使用 OpenAI 兼容接口（可自由切换 `deepseek-chat`、`deepseek-reasoner`、`gemini-4-hydrogen`、`gemini-3.5-flash-lite`、`gemini-4-carbon`）。
  * 推理模型超时 `180s` 且不传 `temperature`；普通模型超时 `90s`、`temperature=0.2`；
  * 开启 `stream=True` 流式接收，每累计 `180` 字回调 `on_progress` 更新网页进度，并记录 `prompt_tokens` / `completion_tokens`。
* **`extract_python_code(reply)`**：
  * 用正则抽取最后一个 ` ```python ... ``` ` 代码块作为可执行 **`code`**；
  * 其余中文文字（《建模规划》）作为 **`summary`** 展示在对话区；
  * 实测 `deepseek-chat` 对上述示例返回：`summary = 373 字符`，`code = 6,340 字符`（准确采用了 `40×40` / 槽口 `8.0` / 中心孔 `Ø8.5` / M6 过孔 `Ø6.6` / 沉头 `Ø11.0×6.5`）。

---

## 五、环节 4：沙箱执行与 `exec()` 的真实作用（`sandbox.py` + `_runner.py`）

从拿到 `code` 字符串到算出 `shape`，依次经过 **6 步**：

1. **AST 静态安检**：`ast.parse(code)` 扫描语法树，限制长度 ≤ `65,536` 字符，强制 `import` 白名单，禁用 `open`/`eval`/`exec`/`__import__`/`getattr` 及 `__class__`/`__globals__` 等反射属性。
2. **SHA-256 指纹 LRU 缓存**：用 `code + params + part_name` 计算 24 位哈希；命中则直接复用 `_build_cache/<指纹>/` 下的成品（上限 100 条），**0ms 秒回**。
3. **一次性派工单 `request.json`**：为避免超长代码和中文/引号撑爆 `stdin` 管道，主进程将任务写进临时 `request.json`，只往常驻子进程管道里发路径 JSON；用完后 `TemporaryDirectory` 自动销毁 `request.json` 与 `result.json`。
4. **常驻热核子进程（Warm Worker）**：后台长期保持一个已导入 `build123d` / `nanocct` 的子进程（将重算耗时从 `2~6s` 压到 **`0.2~0.8s`**），配有 5 道保险：背压限流 `BoundedSemaphore`（可通过 `T2C_MAX_QUEUE` 配置）、超时 `60s` 强杀重启、每 50 单主动轮换防内存泄漏、空闲自动释放内存（`T2C_WORKER_IDLE_TTL`）、断管自动重连。
5. **静音 `exec()` + 参数规整 + 调用 `build()`**：
   * `redirect_stdout(io.StringIO())` 捂住脚本里的 `print()`，防止污染 JSON 通信管道；
   * **`exec(compile(code, "<cad_model.py>", "exec"), namespace)`**：把“死文字”字符串 `code` 执行进隔离字典 `namespace`，在内存里**造出活字典 `PARAMS` 和活函数 `build()`**（这一步仍是纯 Python，尚未碰到 C++）；
   * 将 `PARAMS` 规整为前端滑块用的 `params_schema`，再把滑块覆盖值按 `int`/`bool`/`float` 强转合并为 **`resolved_params`**（最终基础尺寸数值）；
   * **调用 `build(resolved_params)`**，并通过 `_unwrap_shape()` 拆包得到真正的 **`shape`**。
6. **落盘产物**：导出 `model.step`、`model.stl`、`model.brep`、`mesh.json`（及按需 `model.dxf` / 四视图 `drawing.svg`），写回 `result.json`。

---

## 六、环节 5：最底层真相 — Python 如何驱动 C++ `OpenCASCADE` 生成 `shape`

### 6.1 三层调用链（不是把 Python 翻译成 C++，而是实时调用）
```text
你/AI 写的 build()   ──▶   build123d (Python 库)   ──▶   OCP (Python↔C++ 桥梁)   ──▶   OpenCASCADE (C++ .dll/.so)
```

| Python 代码（`build123d`） | 底层调用的 C++ `OCC` 类 | 底层干的几何/拓扑活 |
| :--- | :--- | :--- |
| `Box(l, w, h)` | `BRepPrimAPI_MakeBox` | 生成 8 点、12 边、6 平面，缝成闭合方盒 |
| `Cylinder(r, h)` | `BRepPrimAPI_MakeCylinder` | 用圆柱方程生成侧面 + 上下圆面 |
| `extrude(amount)` | `BRepPrimAPI_MakePrism` | 把 2D 线框沿法向扫掠成 3D 棱柱 |
| 叠加实体（`Mode.ADD`） | `BRepAlgoAPI_Fuse` | 并集：求交线 → 删重合面 → 重缝合 |
| 挖孔（`Mode.SUBTRACT`） | `BRepAlgoAPI_Cut` | 差集：求交线 → 裁剪 → 缝上孔内壁 |
| `chamfer()` / `fillet()` | `BRepFilletAPI_MakeChamfer` / `MakeFillet` | 沿边裁剪并补斜面/圆弧过渡面 |
| `shape.is_valid` | `BRepCheck_Analyzer` | 检查拓扑闭合、无自相交、法向正确 |
| `shape.volume` | `BRepGProp::VolumeProperties` | 边界三维积分算出精确体积 |

### 6.2 `shape` 的实测演变过程（4040 支架 + 2×M6 沉头孔）
| 步骤 | `build()` 动作 | 实测体积 (`mm³`) | 面数 (`faces`) | 实体数 (`solids`) |
| :---: | :--- | :---: | :---: | :---: |
| 0 | 进入 `with BuildPart() as part:` | `0` | `0` | `0` |
| 1 | `Rectangle(40, 40)` → `extrude(160)` | **`256,000.0`** | **`6`** | `1` |
| 2 | 顶上叠加 `40×40×8.5`（嵌 `0.5mm`） | **`269,200.0`** | **`10`** | `1` |
| 3 | 差集挖 2 个 `Ø6.6` 过孔 | **`268,567.1`** | **`13`** | `1` |
| 4 | 差集扩 2 个 `Ø11.0` 沉头窝 | **`267,715.6`** | **`17`** | `1` |

最终 **`shape`**（`Part at 0x...`）就是躺在内存里、装着 **1 个实体 / 17 个数学面（含 4 个 `r=3.30 / 5.50 mm` 圆柱面）/ 36 条边 / 24 个顶点** 的 3D 零件本人！

> **可靠性结论**：`OpenCASCADE` 内核本身达微米级工业标准（FreeCAD 底层也是它）；规则参数化机械件生成很靠谱，但复杂配合公差、受力强度和自由曲面在正式投产前仍需人工在 FreeCAD/SolidWorks 中复核。

---

## 七、环节 6：硬校验、两阶段自愈、可选 VLM 审图与 DFM 评分

### 7.1 错误分类与两阶段自愈闭环（`service.py`，`MAX_REPAIR_ATTEMPTS = 2`）
1. **编译报错**：语法或 API 错误 → 将 `error` + `traceback` 喂回 `repair_cad_code()` 自动修复；
2. **隐性几何与特征级硬核验**：拦截 `solids == 0`、`solids > 1`（非装配体意图时的悬空碎片或孔径切穿立板）、`is_valid == False`、装配体实体穿模干涉，以及图纸结构化规格核验（外包尺寸、竖直/水平轴孔数、盲孔深、显式 XY 孔位、正反面沉孔方向、Z 平台分层、L 弯杆圆环关系）；
3. **两阶段修复策略**：第 1 轮执行局部精准修复（`local_fix`），若同类错误延续则第 2 轮自动切换备用建模策略（`switch_strategy`），全程携带完整融合规格与结构化尺寸；
4. **可选 VLM 四视图审图（`visual_critic.py`）**：**默认关闭（`T2C_VISUAL_CRITIC=0`）**以避免额外耗时与误判打回；如需开启请在 `.env` 设置 `T2C_VISUAL_CRITIC=1`（支持 `VLM_API_KEY` / `DASHSCOPE_API_KEY (qwen-vl-max)` / `GEMINI_API_KEY`）。

### 7.2 DFM 工艺体检评分（`dfm.py`，满分 `100` 分，纯规则 0 毫秒）
| 检查项 | 条件 | 扣分 | 级别 |
| :--- | :--- | :---: | :---: |
| B-Rep 拓扑有效性 | `is_valid == False` | `-35` | `fail` |
| 无封闭实体 | `solids == 0` | `-40` | `fail` |
| 分离悬空实体 | `solids > 1` 且非装配体意图 | `-25` | `warn` |
| 等效壁厚偏薄 | `2 × volume ÷ surface_area < 1.5 mm` | `-15` | `warn` |
| 细长比过高 | `max_dim ÷ min_dim > 25.0` | `-10` | `warn` |
| 深孔深径比 | 任意圆柱孔 `深度 ÷ 直径 > 5.0` | `-10` | `warn` |
| 被切残的非完整圆柱孔 | `partial_holes` 非空（已自动豁免标准腰形槽与水平轴轴承孔） | `-15` | `warn` |
| CNC 内直角棱边 | `sharp_internal_edges > 0` | `-5` | `warn` |

---

## 八、环节 7：网页 3D 展示与工程闭环（`CadStudioViewer.vue`）

* **归一化三角化**（`_runner.py`）：`scale = 1.6 / max_dim`（例：`180 mm` 支架缩放到 `-0.8 ~ +0.8`，共 `1,376` 个三角形），居中铺满视口。
* **Three.js 渲染要点**：
  * `BufferGeometry` 绘制实体面（`DoubleSide` 防剖切内壁透空，`polygonOffset` 防边线闪烁）；
  * `LineSegments` 叠加亮青蓝 CAD 特征棱边（`0xbceeff`）；
  * `clippingPlanes` 实现 **60fps 实时 GPU 剖切**；
  * 多实体按 `center_norm` 向量位移实现 **爆炸视图**；
  * `setCameraView` 故意偏置 `0.01` 防止 `OrbitControls` 万向节死锁。
* **持久化与闭环**：原子写 `session.json`（保留最多 **30 版**快照）+ 写 `text_to_cad_audit.jsonl` 审计日志 + 一键导出 `STEP`/`STL`/`DXF`/`SVG`/`.py` + 联动 **3,091 历史零件库** `search_by_step()` 查重。

---

## 九、关键认知速查表（今日高频 QA）

| 常见疑问 | 准确结论 |
| :--- | :--- |
| **`exec()` 是 Python 转 C++ 吗？** | **不是。** `exec()` 只是纯 Python，把字符串 `code` 变成内存里的 `PARAMS` 字典和 `build()` 函数；真正进入 C++ 是运行 `build()` 时通过 `build123d → OCP → OpenCASCADE`。 |
| **`request.json` 后面去哪了？** | 一次性临时派工单；读取后进入内存，结束时 `TemporaryDirectory` 自动销毁。 |
| **`resolved_params` 是图纸吗？** | **不是。** 它只是最终确定下来的基础尺寸数值字典（默认值 + 滑块新值）。 |
| **`PARAMS` 从哪来的？** | 自由生成时由 LLM 写在 `code` 顶部；用模板时写死在 `templates.py` 顶部。 |
| **`shape` 是最重要的结果吗？** | 对“这一次生成”是的（内存里的 3D 真身）；对“长期复用”最值钱的是 **`model.step` + `code` + `PARAMS` 三件套**。 |

---

## 十、附：万能 5 要素自然语言描述模板

```text
【零件类型】做什么零件（单件 / 多零件装配体）
【总体尺寸】长 × 宽 × 高（或外径 × 厚度），单位 mm，壁厚/板厚多少
【标准特征】用到哪些标准件（如：M6 沉头孔 / M8 攻丝底孔 / 6205 轴承 / 4040 铝型材 / NEMA 23 电机 / 键槽 / 定位销）
【结构与工艺】加强筋 / 腰型孔 / 倒圆角 / 倒角 / 钣金折弯 / O型圈密封槽 等
【用途备注】CNC 加工 / 3D 打印 / 钣金折弯（可指定滑块可调参数）
```
