# 工艺智核 · Text-to-CAD 全链路架构与技术流程说明文档

> 版本：v2.5（2026-12-30 实测同步基线：多模态 2D 工程图/PDF 识图 + 24 卡国标/工艺 RAG + 22 项建模策略知识库 + OCCT 特征级硬核验 + 腰形槽豁免 + 36 项自动化回归）  
> 适用范围：工艺智核（`machining_unified_ai`）文本/图纸生成 3D CAD 建模子系统（本地 `http://127.0.0.1:8010/text-to-cad` & 线上 `https://cad.wwz.hk.cn/text-to-cad`）

---

## 1. 系统总体架构与双引擎定位

工艺智核 Text-to-CAD 模块采用**双引擎协同架构**，分别覆盖“精密工程制造”与“工业外观概念设计”两类三维建模需求：

| 维度 | 精密参数化 CAD 引擎（主引擎） | 外观概念 3D 引擎（辅引擎） |
| --- | --- | --- |
| **适用场景** | 机械结构件、法兰、轴承座、齿轮、散热器、电机支架、机器人壳体、工装夹具、2D 工程图翻模 | 异形外观外壳、人体工学手柄、流线型防护罩、概念草模 |
| **核心技术栈** | 多模态工程图识图（可选）+ LLM（DeepSeek 三档 / Gemini）+ 15 卡国标 RAG + 13 项建模策略库 + `build123d 0.15` + **OpenCASCADE (OCCT / nanocct) C++ 内核** | Tripo3D OpenAPI v3（`v3.5-20261108`）自由曲面生成引擎 |
| **底层几何表达** | **B-Rep 精确数学曲面与拓扑树**（`TopoDS_Shape`，64 位双精度无损） | **PBR 三角网格模型**（`.glb`，含纹理贴图与材质） |
| **核心优势** | 尺寸精确到微米、滑块 0.3s 实时调参、OCCT 特征级确定性验收、4 倍精度 3D 网格与 GB/T A3 工程详图 | 不受几何公式限制、擅长复杂自由曲面与工业外观评审 |
| **核心产出物** | STEP (AP214/AP242)、STL、DXF、GB/T A3 四视图 SVG 详图、`.py`、`build_manifest.json`、交付包 ZIP | 带 PBR 材质的 `.glb` 模型 |

### 1.1 精密 CAD 端到端总流程图

```mermaid
flowchart TD
    A["用户输入：自然语言 / 一键 AI 润色 / 可选 2D 工程图与 PDF (≤4张) / @cad 点选坐标 / 7 大模板"] --> A2{"是否附带工程图/PDF？"}
    A2 -- "是" --> DV["多模态工程图精读 (drawing_vision.py)<br/>矢量 PDF 原文提取 + 高清图解析 → 五段式规格 + 结构化 extracted_dims<br/>文字修改指令优先级调和 + ISO 深度符号 ⤓ 防误判"]
    A2 -- "否" --> B
    DV --> B["15 卡国标 RAG + 13 项建模策略库 (standards_kb.py)<br/>11 组口语同义词归一化 + 中文混排 ASCII 负向环视正则 + 2200 字符预算"]
    B --> C["LLM Plan→Code 流式生成 (generator.py)<br/>DeepSeek-Chat / Flash / V4-Pro / Gemini<br/>流式断流自动非流式重试 + 空响应 choices 守卫 + Markdown 清洗"]
    C --> D["AST 静态安全门禁 (_runner.py)<br/>白名单仅放行 build123d / machining_cad / math"]
    D --> E["常驻热核沙箱执行 (sandbox.py)<br/>持久化子进程 JSON-RPC（60s 超时 / 可配队列与空闲回收）"]
    E --> F["调用 build(params) 驱动 OpenCASCADE C++ 内核<br/>生成精确 B-Rep 数学实体 (TopoDS_Shape)"]
    F --> G["工业级拓扑清洗与 OCCT 特征级硬验收<br/>1. UnifySameDomain 碎面合并 + ShapeFix_Shape 修复<br/>2. is_valid / solids==1 / volume>0 / 装配干涉检查<br/>3. 孔表(竖直+水平) / 孔位 XY / 正反面沉孔方向 / Z 平台 / 弯杆圆环 / 腰形槽豁免<br/>4. 最终轮图纸规格硬门禁（不静默放行错模）"]
    G --> H{"编译报错 / 隐性缺陷 /<br/>图纸规格未通过？"}
    H -- "是（最多 2 轮两阶段自愈）" --> J["错误根因分类 (classify_cad_error)<br/>第 1 轮：局部精准修复 (local_fix)<br/>第 2 轮：切换备用建模策略 (switch_strategy)<br/>全程保留图纸融合规格 effective_prompt + extracted_dims"]
    J --> D
    H -- "通过" --> K1["支线 A：浏览器 3D 视口预览 (Three.js)<br/>4 倍高精度网格与 B-Rep 棱边 / 剖视 / 爆炸视图 / 点选表面<br/>滑块拖动 preview_only=True (~0.3s 刷新)"]
    H -- "通过" --> K2["支线 B：无损工业交付与查重<br/>DFM 体检 + XCAF STEP (Unit.MM) + GB/T A3 四视图 SVG<br/>SHA-256 .brep 缓存 + build_manifest.json + 3091 零件库找相似"]
```

---

## 2. 阶段一：多模态工程图识图、国标 RAG、建模策略库与模型编排

### 2.1 多模态 2D 工程图 / PDF 识图融合（`drawing_vision.py`）
系统保留原有纯文字建模零开销路径（未上传图纸时不调用任何视觉模型），同时支持上传 PNG/JPG/WebP/PDF（最多 4 张，流式分块上传单文件 ≤15MB / 总计 ≤32MB）：
- **矢量 PDF 优先提字 + 安全边界渲染**：使用 `PyMuPDF` 提取原生矢量标注文本，同时限制渲染缩放与像素上限防止扫描 PDF OOM；超页时明确返回 `skipped_pages`。
- **结构化几何规格（`extracted_dims`）**：除生成五段式中文工程规格外，后台同步保留结构化 JSON（外包尺寸、竖直/水平孔表、盲孔深、显式 `positions` XY 坐标、正反面 `side`、Z 平台分层、弯头圆环参数、装配零件清单），并记录每项尺寸来源置信度（`user_override` / `drawing_annotation` / `visual_estimation`）。
- **文字与图纸冲突调和**：`reconcile_extracted_dims_with_text()` 确保用户明确修改指令（如「总高改为 20mm」）优先覆盖图纸原值，而模糊描述不破坏精确标注。
- **工程图纸防呆规则**：显式区分 ISO 孔深符号 `⤓` 与沉孔符号 `⌴`，对物理上不可能的沉孔直径比例（`cb_dia > 2.6 × t_dia`）自动降级为待确认而非死循环拦截；针对底面 `Z=0` 反面沉孔，强制指导改用 `Cylinder(align=MIN, mode=SUBTRACT)` 避免 `CounterBoreHole` 朝 `-Z` 钻空。

### 2.2 24 卡国标/工艺 RAG + 22 项建模策略知识库（`standards_kb.py`）
为避免大模型凭记忆编造标准尺寸或选用易失败的建模手法，系统在请求 LLM 前并行注入两类知识（均受预算裁剪，未命中时不额外占用 Token）：
- **24 张国标/工业工艺卡片**：覆盖 GB/T 5277 螺栓过孔/沉头孔、GB/T 70.3 90° 平头锥形沉孔、GB/T 196 攻丝底孔、GB/T 1095 平键槽、深沟球轴承、轴承轴肩与退刀槽、HIWIN 直线导轨（MGN/HGR）、SMC/亚德客气缸与气口、滚珠丝杠（SFU/BK/BF）、GB/T 9119 管法兰、欧标铝型材、钣金折弯、步进/伺服电机法兰、定位销与腰型孔、O型圈与卡簧槽、同步带轮与联轴器、CNC 机加工 DFM 与 3D 打印间隙规范，以及加强筋/散热片/壳体/齿轮/T型槽/装配体模板。全部英数正则采用 ASCII 负向环视，支持 19 组车间口语同义词归一化。
- **22 项建模策略知识库（`MODELING_STRATEGY_KB`）**：覆盖矩形板、圆柱销、阶梯轴、锥形轴端、圆环槽、开口卷筒、L 形弯杆、螺旋弹簧、圆柱沉头孔、90° 锥形沉孔、阵列孔、加强筋、钣金折弯、U 型主体凹腔、立式轴承座（强制立墙宽 ≥ D+2×wall）、腰形槽、带止口圆盘法兰、多腔体减重盒、T型/燕尾槽、D 型扁轴与径向顶丝孔、倒角圆角防爆顺序、多台阶绝对 Z 基准板，均提供经过实测验证的**优先策略**与**备用策略**。

### 2.3 DeepSeek 三档模型、一键 AI 润色与稳健提取（`generator.py`）
- **三档 DeepSeek 官方模型阵容**（均直连 `https://api.deepseek.com`，兼容旧 ID `deepseek-reasoner` 别名）：
  - **`deepseek-chat`（极速直接编码 · 默认）**：非推理模式直接写代码，15~25 秒出图、花费最低，适合日常零件与改参；
  - **`deepseek-flash`（轻量推理 · 均衡）**：自带轻量空间思维链，兼顾复杂几何一次通过率与速度；
  - **`deepseek-v4-pro`（旗舰深度推理 · 复杂件）**：最新旗舰深度推理模型，适合极复杂壳体与多特征组合。
- **连接与响应加固**：流式断流（`incomplete chunked read`）时若已收到完整 `build()` 代码直接复用，否则自动降级非流式重试一次；所有 OpenAI 兼容调用统一校验 `response.choices` 非空，杜绝网关空响应引发 HTTP 500。
- **一键「AI 润色提示词」**：支持将口语化短句一键扩写为结构化五段式工程需求（带「还原原文」撤销能力）；当附带工程图时自动切换为「✨ 识图融合」。

### 2.4 SSE 6 阶段实时流式推送（`router.py` → `textToCad.ts`）
`POST /api/text-to-cad/generate-stream`（`text/event-stream`，Nginx 已对 `/api/text-to-cad/` 配置 `proxy_buffering off;` 与 `180s` 超时）实时推送：`drawing`（如有图纸）→ `kb`（国标与策略检索）→ `llm`（实时思考/代码字符数）→ `compile`（热核编译与 OCCT 特征核验）→ `repair`（若触发两阶段自动纠错）→ `done`（完整会话与网格 JSON）。

---

## 3. 阶段二：`build(params)` 与 OpenCASCADE 几何内核执行机制

### 3.1 AST 静态安全沙箱与常驻热核进程池（`_runner.py` / `sandbox.py`）
- **AST 白名单门禁**：执行前扫描语法树，严格拦截 `os`、`subprocess`、`open`、反射逃逸等危险操作，仅开放 `build123d`、`machining_cad`、`math`。
- **常驻热核子进程池**：独立持久化子进程提前完成 `build123d` / `nanocct` 初始化，通过行级 JSON-RPC 通信（避免 OCCT C++ 全局状态在多线程中污染崩溃）。单次编译超时 `60s`，支持通过 `T2C_MAX_QUEUE`（线上 2GB 内存设为 `4`）与 `T2C_WORKER_IDLE_TTL`（线上设为 `180s`）精细控制内存峰值；结合 SHA-256 `.brep` 指纹缓存，二次编译低至 `~8 ms`，滑块重算 `~0.3 s`。

### 3.2 `build(params)` 与 OpenCASCADE B-Rep 内部构造流程图

```mermaid
flowchart LR
    subgraph PyLayer["Python 沙箱层 (_runner.py)"]
        P1["PARAMS 默认值 + 滑块覆盖"] --> P2["类型规整 resolved_params<br/>(int / float / bool)"]
        P2 --> P3["执行 build(resolved_params)"]
        P3 --> P4["_unwrap_shape 统一解包<br/>Part / Solid / Compound"]
    end

    subgraph OCCTLayer["OpenCASCADE C++ 内核 (nanocct)"]
        O1["精确几何方程 (float64)<br/>Plane / Cylinder / Torus / Cone / NURBS"]
        O2["6 层水密拓扑树 (TopoDS_Shape)<br/>Solid → Shell → Face → Wire → Edge → Vertex"]
        O1 <--> O2
        O2 --> O3["UnifySameDomain 合并碎面<br/>ShapeFix_Shape 缝合修复"]
    end

    subgraph OutLayer["双支线工程输出"]
        U1["支线 A：WebGL 视口 & 几何审计<br/>4 倍精度 tessellate 三角网格 + 棱边<br/>OCCT 孔/槽/圆柱/圆环/圆锥/Z 分层实测"]
        U2["支线 B：无损工业文件交付<br/>XCAF 写入零件名/颜色/Unit.MM<br/>STEP / STL / .brep / DXF / GB/T A3 SVG"]
    end

    P4 --> O2
    O3 --> U1
    O3 --> U2
```

### 3.3 OpenCASCADE 内存产物本质
`build(params)` 返回的 `Part`/`Solid` 持有指向 C++ `TopoDS_Shape` 的句柄，由 **64 位双精度解析数学曲面（Geometry）** 与 **6 层水密拓扑树 `Solid→Shell→Face→Wire→Edge→Vertex`（Topology）** 组成，无任何多边形近似误差，导进 SolidWorks/Mastercam 即可直接识别精确圆孔与曲面特征。

---

## 4. 阶段三：工业级 6 层质量门禁、OCCT 特征级验收与 GB/T A3 工程详图

### 4.1 6 层工业级质量门禁
1. **拓扑硬门禁**：`shape.clean()`（`UnifySameDomain` 合并共面碎面）+ `nanocct.ShapeFix.ShapeFix_Shape` 异常自修复 + `is_valid` / `solids == 1`（或明确装配体意图）/ `volume > 0` / 装配体实体穿模干涉硬断言。
2. **10 大高阶机械特征库**：`machining_cad.py` 提供齿轮、法兰、散热器、T型槽、加强筋、国标螺栓底板、轴承座、阶梯轴、**开口卷筒（`split_sleeve`）**与**解析式 L 形弯杆（`l_bent_rod`，保留真 `TORUS` 圆环面）**。
3. **OCCT 确定性特征级验收（`_runner.py` + `drawing_vision.py`）**：
   - 从最终 B-Rep 实体直接提取 `hole_summary`（按 `axis_of_rotation.direction.Z` 精准筛选竖直孔并记录 `centers_xy`）、`cylinders_summary`（含水平轴轴承孔/通孔）、`slot_summary`（**自动配对 180° 成对半圆柱 + 平行相切直壁识别标准腰形槽并豁免 `partial_holes` 误报**）、`torus_summary`、`cones_summary`、`z_face_layers`；
   - 对上传工程图生成的模型执行确定性硬核验：外包尺寸、不可重复消费的孔池计数、盲孔深度、显式 `positions` XY 坐标（自动兼容中心/左下角原点）、正反面沉孔方向（`side="bottom"/"top"`）、Z 平台高度、L 弯杆圆环半径与中心高度、装配体零件数；**最后一轮仍未通过硬门禁则阻断交付、保留草稿与上一成功版本**。
4. **两阶段错误分类自愈（`service.py` + `generator.py`）**：
   - `classify_cad_error()` 将失败归类为语法/API、布尔运算、扫掠、圆角、尺寸坐标、缺件/悬空、干涉等类别；
   - 第 1 轮采用 `local_fix`（保留已正确零件局部修补），若同类错误延续则第 2 轮自动升级 `switch_strategy`（切换备用建模策略），且全程注入同一份融合规格与结构化尺寸，防止修复跑偏。
5. **DFM 体检与可选 VLM 审图**：
   - `dfm.py` 本地毫秒级检测水密性、单实体连通性、等效壁厚、圆柱孔深径比、真实残缺圆柱孔（已豁免标准腰形槽与水平轴承孔）与 CNC 内直角；
   - `visual_critic.py`（四视图 VLM 审图）**默认关闭（`T2C_VISUAL_CRITIC=0`）**以避免额外延迟与误判打回，如需启用可在 `.env` 显式配置 `T2C_VISUAL_CRITIC=1`（同时保留手动一键四视图审图与原图查看能力）。
6. **GB/T A3 工程详图与可追溯交付包**：
   - `_export_four_view_svg()` 生成 1480×1020 标准 A3 图幅详图：含 `1~6`/`A~D` 分区、蓝色外包尺寸标注、红色中心点划线、右侧 6 大工程明细栏；
   - 预览/导出分离（滑块拖动 `preview_only=True`，下载/归档/查重/交付包 ZIP 时由 `_ensure_materialized_exports()` 透明按需补算无损文件），并写入 `build_manifest.json` 关联统一构建版本号。

### 4.2 SSE 流式生成、两阶段自愈与预览/导出分离时序图

```mermaid
sequenceDiagram
    participant U as 工程师 (Vue + Three.js)
    participant API as FastAPI 编排层 (service.py)
    participant VLM as 识图模型 (仅传工程图时)
    participant LLM as 代码大模型 (DeepSeek / Gemini)
    participant SB as 常驻热核沙箱 (OCCT)

    U->>API: 提交文字 / 可选工程图 (POST /generate-stream)
    opt 上传了 2D 工程图或 PDF
        API->>VLM: extract_spec_from_drawings() → 五段式规格 + extracted_dims
        API->>API: reconcile_extracted_dims_with_text() 文字优先调和
    end
    API->>LLM: 注入 15 卡国标 RAG + 13 项建模策略 + Plan→Code (stream=True)
    LLM-->>U: SSE 实时推送：国标检索 / 思考与代码字符数
    API->>SB: 执行 build(params) + 拓扑清洗 + OCCT 特征审计
    alt 编译报错 / solids>1 / 干涉 / 图纸规格硬核验未通过
        API-->>U: SSE repair 阶段：错误分类 → 第1轮 local_fix / 第2轮 switch_strategy
        API->>LLM: repair_cad_code(完整融合规格 + 失败代码 + 错误分类与根因)
        API->>SB: 重新编译与硬核验（最多 2 轮，最终轮不通过则阻断提交）
    end
    API-->>U: SSE done：渲染 4 倍精度 3D 模型、参数滑块与 DFM 体检卡片

    Note over U,SB: 交互调参与按需导出分离
    U->>API: 拖动参数滑块 (preview_only=true)
    API->>SB: 仅重算 B-Rep 与 Three.js 网格（~0.3s 极速刷新）
    U->>API: 点击导出 STEP / GB/T A3 四视图 / ZIP / 零件库找相似
    API->>SB: _ensure_materialized_exports() 透明补算无损文件
```

---

## 5. 阶段四：前端工业暗色工作台、性能分包与线上运维

- **Industrial Dark UI 工作台（`TextToCad.vue` / `CadStudioViewer.vue`）**：
  - 中性深石板灰毛玻璃面板、科技蓝交互强调、语义色状态提示；
  - 支持 `documentElement.requestFullscreen` 全屏沉浸模式、左/右/底/视口工具栏全区域独立收缩及一键「纯净视口」；
  - 左侧支持**工程图附件条（拖拽/粘贴/缩略图预览）**、**持久报错横幅（一键复制不消失）**、**会话级草稿与附件隔离**、**流式实时进度卡（`flex-shrink: 0` 防多轮滚动裁切）**；
  - 3D 视口支持 4 倍网格/棱边精度、XYZ 剖切、多件爆炸视图、点选表面坐标回填、版本回退及 3,091 历史零件库几何找相似。
- **前端分包与线上运维加固**：
  - `vite.config.ts` 配置 `manualChunks` 将 `vue` / `element-plus` / `three` 独立拆包，入口 `index.js` 仅 **`4.19 kB`**；
  - 线上 `wwz` Nginx 开启 `gzip`、`/assets/` 1 年不可变缓存与 `/api/text-to-cad/` 流式去缓冲；`systemd` 配置 `TimeoutStopSec=15`；每周日 `03:30` `crontab` 自动执行 30 天过期会话 TTL 清理。

---

## 6. 核心代码模块索引

| 文件路径 | 所属层级 | 核心职责 |
| --- | --- | --- |
| `machining_unified/text_to_cad/router.py` | API 路由层 | REST 接口、SSE 流式生成、`/upload-drawings`、`/refine-prompt`、`/visual-audit`、限流与 ZIP 交付包 |
| `machining_unified/text_to_cad/drawing_vision.py` | 多模态识图与硬核验层 | 图片/PDF 工程图精读、结构化 `extracted_dims`、文字冲突调和、OCCT 特征/孔位/沉孔方向/弯杆硬核验 |
| `machining_unified/text_to_cad/service.py` | 业务编排层 | 会话生命周期、错误分类与两阶段自愈、版本/草稿隔离、按需补算物化、manifest 归档、3091 零件库联动 |
| `machining_unified/text_to_cad/generator.py` | AI 生成层 | DeepSeek 三档 + Gemini 路由、Plan→Code、AI 润色、流式断流降级、空响应守卫、策略切换修复 |
| `machining_unified/text_to_cad/standards_kb.py` | 工程知识层 | 15 张国标卡片 + 13 项建模策略知识库、11 组同义词归一化、ASCII 负向环视正则与 2200 字符预算 |
| `machining_unified/text_to_cad/machining_cad.py` | 机械特征库 | 10 个工业级参数化机械原语（含 `split_sleeve`、`l_bent_rod`） |
| `machining_unified/text_to_cad/sandbox.py` | 沙箱调度层 | 常驻热核子进程池（60s 超时 / 可配队列与空闲回收）、SHA-256 `.brep` 指纹缓存 |
| `machining_unified/text_to_cad/_runner.py` | 几何内核层 | AST 安全校验、`build(params)`、OCCT 清洗/修复、腰形槽配对豁免、孔/圆柱/圆环/圆锥审计、4 倍精度网格、GB/T A3 SVG、XCAF STEP |
| `machining_unified/text_to_cad/dfm.py` | 工艺体检层 | B-Rep 水密性、单实体连通性、等效壁厚、圆柱孔深径比、真实残缺孔与 CNC 内直角评分 |
| `machining_unified/text_to_cad/visual_critic.py` | 视觉验收层 | 可选 VLM 四视图看图验收（默认关闭，`T2C_VISUAL_CRITIC=1` 按需开启；支持双图对照与水平轴承孔汇报） |
| `machining_unified/text_to_cad/concept_3d.py` | 概念 3D 层 | Tripo3D OpenAPI v3 异步任务调度与 PBR GLB 模型拉取 |
| `web/src/pages/TextToCad.vue` | 前端工作台 | Industrial Dark UI、工程图上传/粘贴、AI 润色、持久报错栏、流光进度卡、DFM/版本/查重面板 |
| `web/src/components/text2cad/CadStudioViewer.vue` | 前端 3D 视口 | Three.js 高精度渲染、B-Rep 棱边、XYZ 剖切、多件爆炸视图、Raycaster 点选表面、GLB 加载 |
| `tests/test_text_to_cad.py` | 自动化回归层 | 35 项全链路回归测试（沙箱、多模态图纸、OCCT 特征/孔位/沉孔/腰形槽核验、DFM、空响应守卫、API 生命周期） |
