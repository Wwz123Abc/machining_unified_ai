# 工艺智核 · 机械智能制造统一工作台（`machining_unified_ai`）

本项目是集 **「3,091 历史 CAD 零件多模态智能检索」** 与 **「Text-to-CAD 参数化三维建模（文字 / 2D 工程图 / PDF → OpenCASCADE B-Rep 实体）」** 于一体的工业级 AI 辅助机械设计平台。

表现层采用 **Vue 3 + Element Plus + Three.js**（`web/`），由 **FastAPI**（`machining_unified/api/service.py`）单端口（本地 `8010` / 线上 `8020` + Nginx 反代）统一承载前端页面与 API。

## 快速启动（推荐）

双击根目录的 `启动工艺智核.bat`，或在 PowerShell 中运行一键启动脚本（自动避开端口冲突、检测本地 BGE 模型缓存启用离线秒启、等待 `/healthz` 就绪后打开浏览器）：

```powershell
cd C:\Users\w\Desktop\freecad\machining_unified_ai
.\start.ps1
```

访问：
- 零件多模态检索工作台：`http://127.0.0.1:8010`
- Text-to-CAD 参数化建模工作台：`http://127.0.0.1:8010/text-to-cad`

## 核心功能区

### 1. Text-to-CAD 参数化三维建模（`/text-to-cad`）

- **文字 + 多模态 2D 工程图/PDF 混合输入**：支持纯文字描述、一键「AI 润色提示词」，也支持拖拽/粘贴/上传最多 4 张工程图（PNG/JPG/WebP/矢量与扫描 PDF），自动识图融合生成结构化几何规格；
- **国标知识 + 建模策略双注入**：内置 24 张国标/工艺卡片（`GB/T 5277/196/1095/119/3452/70.3/9119`、直线导轨、气缸、滚珠丝杠、轴承、型材、电机法兰、CNC/3D打印工艺等）与 22 项几何建模策略知识库，搭配 `machining_cad` 10 大参数化机械原语；
- **常驻热核 OpenCASCADE 沙箱**：AST 白名单安检 + `build123d 0.15` / `nanocct` 双精度 B-Rep 内核 + SHA-256 `.brep` 指纹缓存，滑块调参 `~0.3s` 实时刷新；
- **OCCT 确定性几何验收 + 两阶段自愈**：自动核验单实体/水密性、外包尺寸、竖直/水平轴孔数、盲孔深、显式孔位 XY 坐标、正反面沉孔方向、Z 平台分层、L 弯杆圆环关系、装配体实体干涉与腰形槽配对豁免；失败时自动分类并执行 `局部修复 → 切换备用建模策略`；
- **DFM 体检与全格式工业交付**：实时 DFM 工艺评分、Three.js 高精度 3D 视口（剖切 / 爆炸视图 / 点选表面坐标回填）、一键导出 `STEP (Unit.MM)` / `STL` / `DXF` / `GB/T A3 四视图 SVG` / `.py` / 完整交付包 ZIP，并支持一键在 3,091 零件库中查重与归档入库；
- **外观概念 3D 辅引擎**：内置 Tripo3D 自由曲面生成，支持 PBR `.glb` 预览。
- 详细架构与技术流程见 [docs/TEXT_TO_CAD_ARCHITECTURE_FLOW.md](docs/TEXT_TO_CAD_ARCHITECTURE_FLOW.md) 与 [docs/PROJECT_FLOW_AND_INTERNALS.md](docs/PROJECT_FLOW_AND_INTERNALS.md)。

### 2. 历史 CAD 零件多模态检索（`/`）

- STEP → OCP/XCAF 几何事实 → 身份精确命中 + 可解释加权相似检索；
- STEP 或中文描述 → BGE + Chroma 语义召回；
- 中文描述 → BGE、BM25 与工程类别知识融合排序；
- 图片 → CLIP 或离线轮廓指纹检索；
- 可选 CLIP 统一文字/图片/STEP 多模态补充召回；
- 几何结果附带知识图谱邻域，导入事实与几何候选分开展示；
- 查询模型与候选模型均可进行三维预览。

## 检索数据边界

两套活跃向量空间保持独立，避免不同含义的分数相互污染：

- `data/vector_stores/cad_semantic`：CAD 中文工程语义；
- `data/vector_stores/multimodal`：CLIP 统一多模态原型。

它们通过 `part_id`、`model_group_id`、`source_file` 和来源类型关联，而不是直接合并集合。

## 代码与数据结构

业务代码集中在 `machining_unified/` 包中：`api/` 提供 FastAPI 服务壳，`text_to_cad/` 负责参数化建模、工程图识图、沙箱编译、OCCT 验收与 DFM，`cad/` 处理 STEP 几何，`retrieval/` 处理 RAG 与多模态召回，`knowledge/` 处理知识和证据，`services/` 负责页面用例，`storage/` 管理本地状态，`observability/` 负责健康检查/指标/告警。旧 Streamlit 入口（`app.py` / `app_pages/` / `machining_unified/ui/`）保留作历史参考。

数据按职责放在 `data/catalogs`、`data/knowledge`、`data/enterprise`、`data/vector_stores` 和 `data/runtime`。完整说明见 `data/README.md`。

克隆本仓库后不会附带企业资料和向量库（均已 gitignore）。需要自行准备 `data/enterprise/cad_samples/` 下的 STEP 模型，再按下节顺序重建索引，否则检索页会提示向量库不存在。

## 运行环境与配置

建议使用 Python 3.12：

```powershell
cd C:\Users\w\Desktop\freecad\machining_unified_ai
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:HF_HUB_OFFLINE="1"; $env:TRANSFORMERS_OFFLINE="1"
.\.venv\Scripts\python.exe -m uvicorn machining_unified.api.service:app --host 127.0.0.1 --port 8010
```

本地 `.env` 支持以下配置：

```text
# 代码生成大模型（DeepSeek 官方，支持 deepseek-chat / deepseek-flash / deepseek-v4-pro）
DEEPSEEK_API_KEY=...
DEEPSEEK_MODEL=deepseek-chat
DEEPSEEK_BASE_URL=https://api.deepseek.com

# 可选：多模态 2D 工程图 / PDF 识图模型（任选其一，国内推荐 DashScope qwen-vl-max）
VLM_API_KEY=...
VLM_BASE_URL=...
VLM_MODEL=qwen-vl-max
# 或 GEMINI_API_KEY=... / DASHSCOPE_API_KEY=...

# 可选：四视图 VLM 视觉审图开关（默认 0 关闭，避免额外耗时与误判；需开启请设 1）
T2C_VISUAL_CRITIC=0
```

日志相关环境变量（均为可选，有默认值）：

| 变量 | 默认 | 说明 |
|---|---|---|
| `LOG_LEVEL` | `INFO` | 取值非法时自动回退到 `INFO` |
| `LOG_FORMAT` | `json` | `json` 为单行结构化日志；`text` 便于本地直读 |
| `LOG_FILE` | 空 | 留空输出到 stderr；指定路径则写文件并自动创建父目录，不可写时回退 stderr 且不阻断启动 |

JSON 日志刻意使用 ASCII 转义（中文形如 `文字`）。日志要经过 stderr、容器运行时和采集器多段管道，任一段用非 UTF-8 解码都会产生乱码；转义后任何 JSON 解析器都能还原原文。

`.env`、企业资料、STEP 文件、聊天历史和向量库均已加入 `.gitignore`。

## 自动化测试与完整性检查

```powershell
# Text-to-CAD 全链路回归测试（36 项用例：沙箱、双知识库、多模态图纸、OCCT 特征/孔位/腰形槽核验、DFM、API 生命周期）
.\.venv\Scripts\python.exe -m pytest tests/test_text_to_cad.py -v

# 数据库只读完整性检查（正常应为 catalog / cad_semantic / multimodal 三库条数一致）
.\.venv\Scripts\python.exe scripts/check_databases.py
```

## 重建检索索引

停止服务后依次执行：

```powershell
.\.venv\Scripts\python.exe scripts\build_cad_catalog.py
.\.venv\Scripts\python.exe scripts\build_vector_index.py
.\.venv\Scripts\python.exe scripts\build_enterprise_kb.py
.\.venv\Scripts\python.exe scripts\build_unified_index.py
```

第一步会顺带从 BOM 与人工标注清单回填设计属性并重算检索文本，因此后面三个索引必须一起重建。统一多模态索引需要本机已有 CLIP 模型，或设置 `ALLOW_CLIP_DOWNLOAD=1` 允许首次下载。

## Web 前端开发与生产构建

表现层为 Vue 3 + Element Plus + Three.js（`web/`），由 FastAPI 服务壳（`machining_unified/api/service.py`）单端口统一承载 Web 页面与 API。

本地开发（前端热更新，代理到本机 8010 API）：

```powershell
.\.venv\Scripts\python.exe -m uvicorn machining_unified.api.service:app --host 127.0.0.1 --port 8010
cd web
npm install
npm run dev
```

浏览器访问 `http://localhost:5173`，`vite.config.ts` 已将 `/api`、`/search`、`/parts`、`/jobs`、`/healthz`、`/metrics`、`/bom`、`/catalog`、`/kg`、`/trend`、`/mesh` 代理到 `127.0.0.1:8010`。

生产构建（单端口，FastAPI 直接托管构建产物）：

```powershell
cd web
npm run build
cd ..
.\.venv\Scripts\python.exe -m uvicorn machining_unified.api.service:app --host 127.0.0.1 --port 8010
```

浏览器访问 `http://127.0.0.1:8010` 即可；`web/dist` 不存在时服务壳会安静跳过前端挂载，仍以纯 API 模式启动。`web/node_modules`、`web/dist` 已加入 `.gitignore`，`web/package-lock.json` 需要提交以锁定依赖版本。
