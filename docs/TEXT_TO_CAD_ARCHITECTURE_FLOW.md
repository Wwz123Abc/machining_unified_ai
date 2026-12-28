# 工艺智核 · Text-to-CAD 全链路架构与技术流程说明文档

> 版本：v2.2（2026-12-28 实测同步基线：DeepSeek 三档模型 + 15 卡国标 RAG + 0.25s 极速四视图着色审图 + GB/T A3 工程详图）  
> 适用范围：工艺智核（`machining_unified_ai`）文本生成 3D CAD 建模子系统（本地 `http://127.0.0.1:8010` & 线上 `https://cad.wwz.hk.cn`）

---

## 1. 系统总体架构与双引擎定位

工艺智核 Text-to-CAD 模块采用**双引擎协同架构**，分别覆盖“精密工程制造”与“工业外观概念设计”两类三维建模需求：

| 维度 | 精密参数化 CAD 引擎（主引擎） | 外观概念 3D 引擎（辅引擎） |
| --- | --- | --- |
| **适用场景** | 机械结构件、法兰、轴承座、齿轮、散热器、电机支架、机器人壳体、工装夹具 | 异形外观外壳、人体工学手柄、流线型防护罩、概念草模 |
| **核心技术栈** | LLM（DeepSeek 三档 / Gemini）+ 15 卡国标 RAG + `build123d 0.15` + **OpenCASCADE (OCCT) C++ 内核** | Tripo3D OpenAPI v3（`v3.5-20261108`）自由曲面生成引擎 |
| **底层几何表达** | **B-Rep 精确数学曲面与拓扑树**（`TopoDS_Shape`，64 位双精度无损） | **PBR 三角网格模型**（`.glb`，含纹理贴图与材质） |
| **核心优势** | 尺寸精确到微米、滑块 0.3s 实时调参、支持四视图 VLM 审图与 GB/T A3 工程详图 | 不受几何公式限制、擅长复杂自由曲面与工业外观评审 |
| **核心产出物** | STEP (AP214/AP242)、STL、DXF、GB/T A3 四视图 SVG 详图、`.py`、`build_manifest.json`、交付包 ZIP | 带 PBR 材质的 `.glb` 模型 |

### 1.1 精密 CAD 端到端总流程图

```mermaid
flowchart TD
    A["用户输入自然语言 / 点选表面 @cad 坐标 / 7 大内置模板"] --> B["15 卡国标 RAG 检索 (standards_kb.py)<br/>11 组口语同义词归一化 + 中文混排 ASCII 负向环视正则 + 2200 字符预算"]
    B --> C["LLM Plan→Code 流式生成 (generator.py)<br/>DeepSeek-Chat / Flash / V4-Pro / Gemini<br/>SSE 实时推送思考与编码进度 + 稳健代码提取与 Markdown 清洗"]
    C --> D["AST 静态安全门禁 (_runner.py)<br/>白名单仅放行 build123d / machining_cad / math"]
    D --> E["常驻热核沙箱执行 (sandbox.py)<br/>持久化子进程 JSON-RPC（60s 超时 / 可配队列与空闲回收）"]
    E --> F["调用 build(params) 驱动 OpenCASCADE C++ 内核<br/>生成精确 B-Rep 数学实体 (TopoDS_Shape)"]
    F --> G["工业级拓扑清洗与质量硬校验<br/>1. UnifySameDomain 碎面合并 (shape.clean)<br/>2. ShapeFix_Shape 微小缝隙修复<br/>3. BRepCheck is_valid / solids==1 / volume>0"]
    G --> H["0.25s 极速四视图着色 PNG + VLM 视觉审图 (visual_critic.py)<br/>本地 gemini-3.5-flash-lite / 国内线上 qwen-vl-max"]
    H --> I{"编译报错 / 隐性缺陷 /<br/>VLM 审图未通过？"}
    I -- "是（最多 2 轮自动纠错）" --> J["喂回 LLM 自动修复 (repair_cad_code)"]
    J --> D
    I -- "通过" --> K1["支线 A：浏览器 3D 视口预览 (Three.js)<br/>轻量化网格 + B-Rep 棱边 / 剖视 / 爆炸视图 / 点选表面<br/>滑块拖动 preview_only=True (~0.3s 刷新)"]
    I -- "通过" --> K2["支线 B：无损工业交付与查重<br/>DFM 体检 + XCAF STEP (Unit.MM) + GB/T A3 四视图 SVG<br/>SHA-256 .brep 缓存 + build_manifest.json + 3091 零件库找相似"]
```

---

## 2. 阶段一：需求理解、15 卡国标 RAG 与三档模型流式编排

### 2.1 15 卡国标工程知识库（`standards_kb.py`）
为避免大模型凭记忆编造标准尺寸，系统在请求 LLM 前执行**同义词归一化 + 关键词 + ASCII 负向环视正则**混合检索，并受 `max_snippets=4` 与 `max_chars=2200` 双重预算控制：
- **15 张覆盖全场景的工程卡片**：涵盖 GB/T 5277 螺栓过孔/沉头孔、GB/T 196 螺纹攻丝底孔、GB/T 1095 平键槽、深沟球轴承（6004~6305）、常用欧标铝型材（2020~4080）、钣金折弯规范、步进/伺服电机安装法兰（NEMA17/23/34、60伺服）、GB/T 119 定位销与腰型孔、GB/T 3452 O型圈沟槽与卡簧槽，以及加强筋/散热片/壳体/齿轮/T型槽/装配体已验证代码模板。
- **中文混排正则修复**：全部英数型号正则采用 ASCII 负向环视（如 `(?<![A-Za-z0-9])M6(?![A-Za-z0-9])`），彻底解决 Python `\b` 在中文混排（如 `"4040铝型材带2个M6沉头孔"`）中失效的问题。
- **11 组口语同义词归一化**：自动将车间口语（`打牙/攻牙→攻丝`、`42电机→NEMA17`、`跑道孔→腰型孔`、`卡环→卡簧` 等）映射为标准术语。

### 2.2 DeepSeek 三档模型与稳健代码提取（`generator.py`）
- **三档 DeepSeek 官方模型阵容**（均直连 `https://api.deepseek.com`，兼容旧 ID `deepseek-reasoner` 别名）：
  - **`deepseek-chat`（极速直接编码 · 默认）**：非推理模式直接写代码，15~25 秒出图、花费最低，适合日常零件与改参；
  - **`deepseek-flash`（轻量推理 · 均衡）**：自带轻量空间思维链，兼顾复杂几何一次通过率与速度（~1~1.5 分钟）；
  - **`deepseek-v4-pro`（旗舰深度推理 · 复杂件）**：最新旗舰深度推理模型，适合极复杂壳体与多特征组合（官方思维链较长）。
- **地域保护与多模型支持**：同时兼容 `gemini-4-hydrogen` / `gemini-3.5-flash-lite` / `gemini-4-carbon`（本地可用）；国内线上服务器通过 `DISABLE_GEMINI_ON_CN=1` 自动将无法直连的 Google 模型标为不可选并给出提示，避免用户误点超时。
- **Plan→Code 提示词与稳健提取**：强制先规划基准面、主体顺序、布尔切除与最后倒角，再输出 `PARAMS` + `def build(params)`；`extract_python_code()` 自动兼容未闭合代码块与无围栏混排输出，并通过 `_clean_summary_text()` 清理 `##`/`**`/反引号等 Markdown 符号。

### 2.3 SSE 5 阶段实时流式推送（`router.py` → `textToCad.ts`）
`POST /api/text-to-cad/generate-stream`（`text/event-stream`，Nginx 已对 `/api/text-to-cad/` 配置 `proxy_buffering off;` 与 `180s` 超时）实时推送完整 5 阶段：`kb`（国标检索）→ `llm`（实时思考/代码字符数）→ `compile`（热核编译与清洗）→ `vlm`（四视图视觉审图）→ `repair`（若触发自动纠错）→ `done`（完整会话与网格 JSON）。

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
        O1["精确几何方程 (float64)<br/>Plane / Cylinder / Torus / NURBS"]
        O2["6 层水密拓扑树 (TopoDS_Shape)<br/>Solid → Shell → Face → Wire → Edge → Vertex"]
        O1 <--> O2
        O2 --> O3["UnifySameDomain 合并碎面<br/>ShapeFix_Shape 缝合修复"]
    end

    subgraph OutLayer["双支线工程输出"]
        U1["支线 A：WebGL 视口 & 0.25s 审图<br/>tessellate 轻量化三角网格 + 棱边<br/>NumPy+PIL 着色四视图 PNG (VLM)"]
        U2["支线 B：无损工业文件交付<br/>XCAF 写入零件名/颜色/Unit.MM<br/>STEP / STL / .brep / DXF / GB/T A3 SVG"]
    end

    P4 --> O2
    O3 --> U1
    O3 --> U2
```

### 3.3 OpenCASCADE 内存产物本质
`build(params)` 返回的 `Part`/`Solid` 持有指向 C++ `TopoDS_Shape` 的句柄，由 **64 位双精度解析数学曲面（Geometry）** 与 **6 层水密拓扑树 `Solid→Shell→Face→Wire→Edge→Vertex`（Topology）** 组成，无任何多边形近似误差，导进 SolidWorks/Mastercam 即可直接识别精确圆孔与曲面特征。

---

## 4. 阶段三：工业级 6 层质量门禁、0.25s 视觉审图与 GB/T A3 工程详图

### 4.1 6 层工业级质量门禁
1. **拓扑硬门禁**：`shape.clean()`（`UnifySameDomain` 合并共面碎面）+ `nanocct.ShapeFix.ShapeFix_Shape` 异常自修复 + `is_valid` / `solids == 1` / `volume > 0` 硬断言。
2. **8 大高阶机械特征库**：`machining_cad.py` 经过 10 组边界尺寸压测（齿轮、法兰、散热器、T型槽、加强筋、国标螺栓底板、轴承座、阶梯轴）。
3. **XCAF 工业工程属性**：导出 STEP 前锁定 `Unit.MM`，写入 `.label` 零件名与 `.color` 色标。
4. **预览/导出分离 + `.brep` 指纹缓存**：拖动滑块时传 `preview_only=True` 跳过磁盘 STEP/STL 写出；点击下载/归档/零件库找相似/交付包 ZIP 时，`_ensure_materialized_exports()` 透明按需补算无损文件。
5. **DFM 体检 + 0.25s 极速四视图 VLM 审图闭环**：
   - `dfm.py` 本地毫秒级检测水密性、单实体连通性、等效壁厚、圆柱孔深径比与 CNC 内直角；
   - `_render_inspection_png()` 采用 **NumPy 向量投影 + PIL 画家算法漫反射着色 + 清晰 B-Rep 棱边**（108 面 SCARA 壳体从旧版 HLR >35s 超时提速至 **~0.25s**），交由本地 `gemini-3.5-flash-lite`（实测 95~100 分）或国内 `qwen-vl-max` 进行视觉验收；同时提供 `POST /sessions/{id}/visual-audit` 与 `GET /sessions/{id}/inspection.png` 支持随时手动一键审图与原图放大查看。
6. **GB/T A3 工程详图与可追溯交付包**：
   - `_export_four_view_svg()` 生成 1480×1020 标准 A3 图幅详图：含 `1~6`/`A~D` 分区、蓝色外包尺寸标注、红色中心点划线、`>60` 面自动切极速棱边投影防超时，以及右侧 6 大工程明细栏（几何与质心、4 材质理论净重、自动识别圆柱孔明细表、关键参数表、GB/T 技术要求、第一角投影标准标题栏）；
   - 自动写入 `build_manifest.json`（含参数 JSON、脚本 SHA-256、实测几何与校验状态），支持一键导出完整交付包 ZIP。

### 4.2 SSE 流式生成、三层自愈闭环与预览/导出分离时序图

```mermaid
sequenceDiagram
    participant U as 工程师 (Vue + Three.js)
    participant API as FastAPI 编排层 (service.py)
    participant LLM as 大模型 (DeepSeek / Gemini / Qwen-VL)
    participant SB as 常驻热核沙箱 (OCCT)

    U->>API: 提交自然语言需求 (POST /generate-stream)
    API->>LLM: 注入 15 卡国标 RAG + Plan→Code (stream=True)
    LLM-->>U: SSE 实时推送：国标检索 / 思考与代码字符数
    API->>SB: 执行 build(params) + 拓扑清洗 + 0.25s 着色四视图 PNG
    API-->>U: SSE vlm 阶段：调用视觉大模型看图验收
    API->>LLM: critique_four_view_png(四视图着色 PNG + 需求 + 指标)
    alt 编译报错 / solids>1 悬空碎块 / is_valid=False / VLM 审图未通过
        API-->>U: SSE repair 阶段：触发自动几何纠错
        API->>LLM: repair_cad_code(原需求 + 失败代码 + 缺陷原因)
        API->>SB: 重新编译与硬校验（最多 2 轮）
    end
    API-->>U: SSE done：渲染 3D 模型、参数滑块、DFM 与 VLM 审图卡片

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
  - 支持 `documentElement.requestFullscreen` 全屏沉浸模式（下拉框/弹窗/抽屉全部正常浮于顶层）、左/右/底/视口工具栏全区域独立收缩及一键「纯净视口」；
  - 内置 4 阶段流光实时进度卡片、右侧 DFM + VLM 审图卡片（支持点击放大四视图原图与一键重审）、3D 剖视/多件爆炸视图/点选表面坐标回填、版本回退及 3,091 历史零件库几何找相似。
- **前端分包与线上运维加固**：
  - `vite.config.ts` 配置 `manualChunks` 将 `vue` / `element-plus` / `three` 独立拆包，入口 `index.js` 从 `1,058 kB` 降至 **`4.19 kB`**；
  - 线上 `wwz` Nginx 开启 `gzip`、`/assets/` 1 年不可变缓存与 `/api/text-to-cad/` 流式去缓冲；`systemd` 配置 `TimeoutStopSec=15`；每周日 `03:30` `crontab` 自动执行 30 天过期会话 TTL 清理。

---

## 6. 核心代码模块索引

| 文件路径 | 所属层级 | 核心职责 |
| --- | --- | --- |
| `machining_unified/text_to_cad/router.py` | API 路由层 | REST 接口、SSE 5 阶段流式生成、`/visual-audit`、`/inspection.png`、限流与 ZIP 交付包 |
| `machining_unified/text_to_cad/service.py` | 业务编排层 | 会话生命周期、三层自愈闭环、按需补算物化、版本快照、manifest 归档、3091 零件库联动 |
| `machining_unified/text_to_cad/generator.py` | AI 生成层 | DeepSeek 三档 + Gemini 路由、Plan→Code、稳健代码提取与 Markdown 清洗、自动修复 |
| `machining_unified/text_to_cad/standards_kb.py` | 工程知识层 | 15 张国标卡片、11 组口语同义词归一化、中文混排 ASCII 正则与 2200 字符预算 |
| `machining_unified/text_to_cad/machining_cad.py` | 机械特征库 | 8 个工业级参数化机械原语（经 10 组边界压测） |
| `machining_unified/text_to_cad/sandbox.py` | 沙箱调度层 | 常驻热核子进程池（60s 超时 / 可配队列与空闲回收）、SHA-256 `.brep` 指纹缓存 |
| `machining_unified/text_to_cad/_runner.py` | 几何内核层 | AST 安全校验、`build(params)`、OCCT 清洗/修复、0.25s 着色四视图 PNG、GB/T A3 四视图 SVG、XCAF STEP |
| `machining_unified/text_to_cad/dfm.py` | 工艺体检层 | B-Rep 水密性、单实体连通性、等效壁厚、圆柱孔深径比与 CNC 内直角评分 |
| `machining_unified/text_to_cad/visual_critic.py` | 视觉验收层 | VLM 四视图看图验收（本地 `gemini-3.5-flash-lite` / 国内 `qwen-vl-max` / `T2C_VISUAL_CRITIC` 开关） |
| `machining_unified/text_to_cad/concept_3d.py` | 概念 3D 层 | Tripo3D OpenAPI v3 异步任务调度与 PBR GLB 模型拉取 |
| `web/src/pages/TextToCad.vue` | 前端工作台 | Industrial Dark UI、全屏/可收缩布局、流光进度卡、模板下拉、DFM + VLM 审图卡与大图弹窗 |
| `web/src/components/text2cad/CadStudioViewer.vue` | 前端 3D 视口 | Three.js 渲染、B-Rep 棱边、XYZ 剖切、多件爆炸视图、Raycaster 点选表面、GLB 加载 |
