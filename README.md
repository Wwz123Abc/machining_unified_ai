# 机械智能制造统一工作台

这是从 `machining_process_rag1` 和 `step_model_retrieval` 派生出的独立融合项目。两个源项目保持原状；本项目采用 `step_model_retrieval` 中更完善的 CAD、混合检索与多模态实现。

当前定位是**纯 CAD 模型检索系统**（企业资料问答工作区已于 2026-08-17 移除，不生成加工工艺方案）。表现层已于 2026-08-23 切换为 **Vue 3 + Element Plus**（`web/`），由 **FastAPI**（`machining_unified/api/service.py`）单端口（`8010`）统一承载前端页面与 API。

## 快速启动（推荐）

双击根目录的 `启动工艺智核.bat`，或在 PowerShell 中运行一键启动脚本（自动避开端口冲突、检测本地 BGE 模型缓存启用离线秒启、等待 `/healthz` 就绪后打开浏览器）：

```powershell
cd C:\Users\w\Desktop\freecad\machining_unified_ai
.\start.ps1
```

访问 `http://127.0.0.1:8010`。

## 功能区

### 模型检索

- STEP → OCP/XCAF 几何事实 → 可解释加权相似检索；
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

业务代码集中在 `machining_unified/` 包中：`api/` 提供 FastAPI 服务壳，`cad/` 处理 STEP 几何，`retrieval/` 处理 RAG 与多模态召回，`knowledge/` 处理知识和证据，`services/` 负责页面用例，`storage/` 管理本地状态，`observability/` 负责健康检查/指标/告警。旧 Streamlit 入口（`app.py` / `app_pages/` / `machining_unified/ui/`）保留作历史参考。

数据按职责放在 `data/catalogs`、`data/knowledge`、`data/enterprise`、`data/vector_stores` 和 `data/runtime`。完整说明见 `data/README.md`。

克隆本仓库后不会附带企业资料和向量库（均已 gitignore）。需要自行准备 `data/enterprise/cad_samples/` 下的 STEP 模型，再按下节顺序重建索引，否则页面会提示向量库不存在。

## 运行环境

建议使用 Python 3.12：

```powershell
cd C:\Users\w\Desktop\machining_unified_ai
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py --server.port 8503
```

浏览器访问 `http://localhost:8503`。

本地 `.env` 支持以下配置：

```text
DEEPSEEK_API_KEY=...
DEEPSEEK_MODEL=deepseek-chat
DEEPSEEK_BASE_URL=https://api.deepseek.com
```

日志相关环境变量（均为可选，有默认值）：

| 变量 | 默认 | 说明 |
|---|---|---|
| `LOG_LEVEL` | `INFO` | 取值非法时自动回退到 `INFO` |
| `LOG_FORMAT` | `json` | `json` 为单行结构化日志；`text` 便于本地直读 |
| `LOG_FILE` | 空 | 留空输出到 stderr；指定路径则写文件并自动创建父目录，不可写时回退 stderr 且不阻断启动 |

JSON 日志刻意使用 ASCII 转义（中文形如 `文字`）。日志要经过 stderr、容器运行时和采集器多段管道，任一段用非 UTF-8 解码都会产生乱码；转义后任何 JSON 解析器都能还原原文。

`.env`、企业资料、STEP 文件、聊天历史和向量库均已加入 `.gitignore`。

## 重建索引

停止 Streamlit 后依次执行：

```powershell
.\.venv\Scripts\python.exe scripts\build_cad_catalog.py
.\.venv\Scripts\python.exe scripts\build_vector_index.py
.\.venv\Scripts\python.exe scripts\build_enterprise_kb.py
.\.venv\Scripts\python.exe scripts\build_unified_index.py
```

第一步会顺带从 BOM 与人工标注清单回填设计属性并重算检索文本，因此后面三个索引必须一起重建。统一多模态索引需要本机已有 CLIP 模型，或设置 `ALLOW_CLIP_DOWNLOAD=1` 允许首次下载。

重建后可执行只读完整性检查：

```powershell
.\.venv\Scripts\python.exe scripts\check_databases.py
```

## Web 前端（已切换完成，2026-08-23）

表现层已从 Streamlit 换成 Vue3 + Element Plus（`web/`），检索/知识/存储等底层逻辑不变，由 FastAPI 服务壳（`machining_unified/api/service.py`）单端口（8010）统一承载 Web 页面与 API。Streamlit（8503）已停用，旧 UI 代码（`app.py`/`app_pages/`/`machining_unified/ui/`）保留为历史、可随时切回。前端换栈方案与验收记录见计划文档（`docs/INDUSTRIALIZATION_PLAN.md`）§8 第十三~十七轮；检索质量优化与代码审查发现见 `docs/RETRIEVAL_QUALITY_OPTIMIZATION.md`。

本地开发（前端热更新，代理到本机 API）：

```powershell
.\.venv\Scripts\python.exe -m uvicorn machining_unified.api.service:app --port 8010
cd web
npm install
npm run dev
```

浏览器访问 `http://localhost:5173`，`vite.config.ts` 已把 `/search`、`/parts`、`/jobs`、`/healthz`、`/metrics`、`/bom`、`/catalog`、`/kg`、`/trend`、`/mesh` 代理到 `127.0.0.1:8010`。

生产构建（单端口，FastAPI 直接托管构建产物）：

```powershell
cd web
npm run build
cd ..
.\.venv\Scripts\python.exe -m uvicorn machining_unified.api.service:app --port 8010
```

浏览器访问 `http://127.0.0.1:8010` 即可；`web/dist` 不存在时服务壳会安静跳过前端挂载，仍以纯 API 模式启动。`web/node_modules`、`web/dist` 已加入 `.gitignore`，`web/package-lock.json` 需要提交以锁定依赖版本。
