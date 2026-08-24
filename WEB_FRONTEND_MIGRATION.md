# 前端换栈实施方案（Streamlit → Vue3 + Element Plus）

> 状态：**待实施**（2026-08-19 由 QA 编制；用户拍板选型后，按"先出方案、不动代码"的约定，此文档作为实现方的实施指引。所有代码改动均待实现方执行。）
>
> 定位：内部试点工具 → 对外交付。Streamlit 的多用户隔离/权限缺失、UI 可控性差（透明顶栏遮挡、canvas 表格无法自动化等已实证缺陷）、观感与品牌不满足企业交付要求。
>
> 选型（用户拍板）：**Vue3 + Element Plus**（国内工业交付惯例）｜ **3D 查看器首期就上 Three.js**（交互体验与现有一致）｜ **替换式**（新前端完成后 Streamlit 停用，FastAPI 直接托管前端构建产物，单端口部署）。

---

## 0. 换栈边界（先读，防止越界）

- **只替换表现层**：`app.py`、`app_pages/`、`machining_unified/ui/`。
- **一律不动**：`services/`、`cad/`、`retrieval/`、`knowledge/`、`storage/`、`observability/`、`api/` 的既有逻辑（`api/service.py` 允许**追加**新端点/静态托管，不许改既有端点行为）。
- **检索行为必须 1:1 复刻**：图号置顶、断崖截断（cliff_ratio）、证据分层、identity/similarity 分区、N4 追问状态机——不因换栈改变口径。
- **安全体系（S 组）不在本次范围**，但部署形态必须为将来接反代/SSO 留标准入口（纯静态产物 + 无状态 API，不依赖 Streamlit 会话）。
- 回归底线：服务层测试（compileall / check_databases / test_retrieval_gates / test_api_service）全绿。

## 1. 前置盘点（QA 已确认，实现方直接采用）

| 项 | 结论 |
|---|---|
| Node 工具链 | Node v24.18.0 + npm 11.16.0 已装（`C:\Users\w\AppData\Local\Programs\nodejs\`），无需另装 |
| API 壳端点 | O5 已暴露：`/search/text`、`/search/step`（multipart 上传）、`/search/image`（202 + `/jobs/{id}` 轮询）、`/parts/{id}`、`/bom/validate`、`/healthz`、`/metrics` |
| UI 面清单 | 2 页面（模型检索 `app_pages/model_search.py`、零件库 `app_pages/catalog_browser.py`）+ 6 结果渲染组件（`ui/retrieval_components.py`：`render_graph_relations`/`render_geometry_results`/`render_step_results`/`render_image_results`/`render_reranked_results`/`render_hybrid_results`）+ 数据状态面板（`ui/status_components.py`）+ 3D 查看器（`cad/viewer.py`，420 行 Streamlit custom component，最大移植块） |
| 数据基线 | 508 模型、27 组指纹冲突（26 true_twin + 1 false_positive）、材料标注仅 3/508（D5 缺口，与前端无关） |

## 2. 工作项分解与实施顺序

| # | 工作项 | 顺序 |
|---|---|---|
| W1 | 前端工程与构建链（所有后续项的地基） | 1 |
| W4 | Three.js 3D 查看器（最大风险项，尽早验证） | 2 |
| W2 | 模型检索工作区（三检索分支 + 证据分层结果区） | 3 |
| W3 | 零件库页（数据状态 + 目录浏览 + 筛选 + 分类回写） | 4 |
| W5 | 知识图谱关系图 + N4 追问闭环（趋势看板已按用户裁决排除） | 5 |
| W6 | 替换与交付验收（三浏览器冒烟） | 6 |

---

## W1 前端工程与构建链

### 目标
`web/` 工程可 `npm run dev` 本地开发（代理命中 O5 API）、`npm run build` 产物被 FastAPI 托管、单端口访问。

### 怎么做

**第 1 步：创建 `web/` 工程骨架**（手写，不跑交互式 `npm create vite`；文件清单如下，代码见附录 A）：

```
web/
├─ package.json          # 依赖见附录 A.1
├─ vite.config.ts        # 代理配置见附录 A.2
├─ tsconfig.json         # types: ["vite/client", "node"]（必须含 node，否则 vue-tsc 报 node:url 找不到）
├─ index.html
├─ src/
│  ├─ main.ts            # createApp + Pinia + Router + ElementPlus(zh-cn)
│  ├─ App.vue            # 侧栏两路由壳（模型检索 / 零件库）
│  ├─ router/index.ts    # createWebHistory；"/" → "/model-search"
│  ├─ env.d.ts           # vite/client 引用 + .vue 模块声明
│  └─ pages/
│     ├─ ModelSearch.vue     # W2 占位
│     └─ CatalogBrowser.vue  # W3 占位
└─ .gitignore            # node_modules/ dist/
```

**第 2 步：安装依赖**（网络抖动时加大超时重试）：
```powershell
cd web
npm install --no-audit --no-fund --fetch-timeout=120000 --fetch-retries=5
```
- npm 11 会提示 `allow-scripts`（esbuild / vue-demi 的 postinstall 未跑）——**无害**，构建已验证可用，无需批准。
- 安装后 `package-lock.json` 必须提交（依赖锁定）。

**第 3 步：构建**：
```powershell
npm run build
```
预期：`dist/index.html` + `dist/assets/*`（css ~361KB / js ~1MB；chunk>500KB 警告为优化项，非阻塞）。

**第 4 步：FastAPI 静态托管**（追加到 `machining_unified/api/service.py` 末尾，代码见附录 A.3）：
- `config/paths.py` 新增 `WEB_DIST_DIR = PROJECT_ROOT / "web" / "dist"`。
- `app.mount("/assets", StaticFiles(directory=WEB_DIST_DIR / "assets"))`。
- 兜底路由 `/{full_path:path}`：API 前缀（`/search`、`/parts`、`/jobs`、`/healthz`、`/metrics`、`/bom`、`/catalog`、`/kg`、`/trend`、`/mesh`）的未知路径返回 **JSON 404**（绝不能把 index.html 塞给 API 客户端）；其余路径回退 index.html（SPA history）。
- `web/dist` 不存在时**安静跳过**（API 仍可纯接口模式启动），用 `logger.info` 提示。
- **已踩过的坑（必须写进代码）**：兜底路由的返回注解不要写 `-> FileResponse | HTMLResponse`，FastAPI 会把它当 response model 解析而抛 `FastAPIError: Invalid args for response field`——装饰器必须加 `response_model=None`。

**第 5 步：验证与回归**：
1. `python -m uvicorn machining_unified.api.service:app --port 8124` 启动，浏览器访问：
   - `/` → 侧栏壳页面
   - `/model-search`、`/catalog` → SPA 回退到 index.html
   - `/healthz` → JSON；`/search/不存在` → JSON 404
2. `python tests\test_api_service.py`（21 项，含 4 worker 并发）
3. `compileall` + `scripts/check_databases.py`（508/508/508）

### 验收
① `npm run dev` 本地开发、代理真实命中 O5 API；② `npm run build` 产物被 FastAPI 托管、首页与 API 同源；③ `package-lock.json` 提交、README 补构建说明。

---

## W4 Three.js 3D 查看器（第二大风险，尽早验证）

### 目标
浏览器内可旋转/缩放真实 STEP 网格，多结果卡片同屏多画布不卡顿。

### 怎么做
1. **服务端网格导出端点**（`api/service.py` 追加）：
   - 复用 `cad/visual._mesh_triangles`（磁盘缓存已就绪，不重新网格化）。
   - 输出格式建议：轻量 JSON `{vertices: Float32Array, indices: Uint32Array}`（base64 或直接数组），比 glTF/STL 更省事；若选 glTF 需引入转换层，工作量更大。
   - 端点如 `GET /mesh/{part_id}` 返回网格数据 + `Cache-Control` 头。
2. **前端组件** `web/src/components/viewer3d/`：Three.js 场景（BufferGeometry + MeshPhongMaterial + OrbitControls + 自动旋转开关），与 `cad/viewer.py` 的 260px 预览高度、自动旋转行为对齐。
3. 多画布性能：单结果页多卡片各自一个 canvas，用 `IntersectionObserver` 只渲染可视卡片（或限制并发画布数）。

### 验收
① 真实 STEP 文件浏览器内可旋转/缩放；② 多卡片同屏不卡顿（同 260px 规格）；③ 网格走磁盘缓存、不重复网格化。

---

## W2 模型检索工作区（核心业务）

### 目标
三检索分支 + 证据分层结果区，行为与 Streamlit 版 1:1 一致。

### 怎么做
1. **API 客户端** `web/src/api/client.ts`：封装 `fetch`——`POST /search/text`（JSON body `{query, top_k}`）、`POST /search/step`（FormData `file` + `top_k`）、`POST /search/image`（FormData `file` + `top_k`，202 返回 `job_id`，轮询 `GET /jobs/{job_id}` 到 `done`/`error`）。错误处理：400 显示用户可读错误（如"请先上传查询文件"），5xx 显示服务错误 + 日志。
2. **结果分区渲染**（不合并排序，分数语义与现 UI 一致）：
   - `identity`：分数恒 1.0，指纹全等候选（标题"几何一致结果"）
   - `geometry`：加权相似分（含 volume/updated_at）
   - `hybrid`：混合排序
   - `rerank`：N4 LLM 重排结果
   - `visual`：图片检索结果
3. **行为复刻**：
   - 图号置顶（`hierarchical_retrieve` 的确定性命中无条件排最前）
   - 断崖截断（`cliff_ratio=0.7`，低于榜首 70% 的截断；前端按返回分数实现，或后端已在 `_cliff_truncate` 处理——**先确认返回结果是否已截断**，若已截断前端不再重复截）
   - 上传防御（空提交提示）、降级提示（warning：语义库不可用时的 BM25 降级等）
4. **会话语义**：Streamlit 用 `st.session_state` 避免非提交重跑清空结果——Web 端用 Pinia store 保存最近一次结果，切查询方式时按需保留/清空（对照 `app.py` 现有逻辑逐条翻译）。

### 验收
① 三入口真实调用 O5 返回与 Streamlit 版一致的结果结构；② 结果按证据分层展示不混排；③ 断崖截断/图号置顶行为与现有实现一致（同一批真实查询对比）；④ 图片检索异步轮询到 done。

---

## W3 零件库页

### 目标
数据状态面板 + 目录浏览（508 条分页）+ 组合筛选 + 缩略图 + 分类回写。

### 怎么做
1. **O5 追加只读接口**：包装 `storage/data_status.py` 的 `catalog_rows()`（含 bbox/来源装配/外购件字段）为 `GET /catalog/rows`（支持分页/筛选参数）；`GET /catalog/overview` 返回两库数量/健康。
2. **分类回写（L2）**：O5 追加 `POST /catalog/classifications`，复用 `knowledge/manifests.py` 的 `set_part_family_override`（原子写、族白名单校验）——这是 O5 第一个**写**接口，需带基本校验与日志。
3. **前端**：el-table 分页 + 列筛选；尺寸范围滑块/来源装配多选/仅看外购件开关（与 L1 叠加语义一致）；`ImageColumn` 缩略图（复用服务端缩略图缓存 `cached_thumbnail` 的输出，需 O5 暴露缩略图端点或走 `GET /mesh/...` 同源方案）；选中行"以此零件发起检索"（跳转 `/model-search?part_id=...`）。

### 验收
① 目录表格真实渲染 508 条（分页）；② 组合筛选与 L1 行为一致；③ 分类回写保存-落盘闭环（真实调用写接口后覆盖记录落盘）。

---

## W5 知识图谱关系图 + N4 追问闭环

> **范围裁决（2026-08-23，用户确认）**：W5 **只做 KG + N4，不做质量趋势看板**——Q3（nightly 全量档+趋势看板）已于 2026-08-19 按用户要求整体移除（`scripts/nightly_gates.py`、`data/runtime/quality_trend.json`、`render_quality_trend()` 均已删），趋势看板是随它一起删掉的功能，不做等于捡回。知识图谱本身（`knowledge/engineering.py` 的 `build_knowledge_graph`/`expand_part_relations`、`data/runtime/knowledge_graph.json` 缓存、`ui/retrieval_components.py` 的 `render_graph_relations`）**仍然存在且是模型检索的既有功能**，需要复刻到 Web 端。

### 目标
KG facts/candidates 分层展示、N4 追问状态机在 Web 端走通。

### 怎么做
1. **O5 暴露只读接口**：`GET /kg/{part_id}` 包装 `knowledge/engineering.expand_part_relations`（facts/candidates 两键，注意磁盘缓存命中时毫秒级）。**不做 `GET /trend`**（Q3 已移除，无 `quality_trend.json` 可读）。
2. **前端 KG 图**：facts（已确认事实边）与 candidates（图谱候选，标注"未确认"）**分开展示、不混排**——证据分层原则。
3. **N4 追问状态机**：提交 → 后端返回 `needs_clarification=true` → 前端展示补充输入框 → 补充后重检索 → 渲染重排结果；LLM 不可用时优雅降级（无追问、直接排序）。

### 验收
① KG 关系图真实数据渲染、facts/candidates 分层；② N4 追问闭环走通；③ 无质量趋势相关实现（不做已删功能的残留/幽灵 UI）。

---

## W6 替换与交付验收

### 怎么做
1. Streamlit 8503 停用；8000 单端口承载 Web + API。
2. `app.py`/`app_pages/`/`machining_unified/ui/` 停用（**保留为历史不删除**，与"企业问答移除"同模式；或按用户指示清理）。
3. 交付文档：README 补构建/部署/环境变量（`DEEPSEEK_API_KEY`、`ALERT_WEBHOOK_URL` 等沿用）。
4. 浏览器人工冒烟清单（同步闭环 Q4）：Chrome/Edge/Firefox 各走一遍——首页、三检索分支、零件库、3D 旋转缩放、KG、追问；1280×720 视口下顶栏不挡点击、长页可滚动（复刻 Streamlit 时代那两条 CSS 回归项）。

### 验收
① 部署后浏览器走通全功能；② 服务层回归全绿；③ 三浏览器人工冒烟通过。

---

## 附录 A：已验证的参考代码（W1 骨架，QA 曾构建通过后按用户要求回滚，供实现方采用）

### A.1 `web/package.json`
```json
{
  "name": "machining-web",
  "version": "0.1.0",
  "private": true,
  "type": "module",
  "scripts": {
    "dev": "vite",
    "build": "vue-tsc -b && vite build",
    "preview": "vite preview",
    "typecheck": "vue-tsc --noEmit"
  },
  "dependencies": {
    "element-plus": "^2.9.3",
    "pinia": "^2.3.0",
    "three": "^0.172.0",
    "vue": "^3.5.13",
    "vue-router": "^4.5.0"
  },
  "devDependencies": {
    "@types/node": "^22.10.5",
    "@types/three": "^0.172.0",
    "@vitejs/plugin-vue": "^5.2.1",
    "typescript": "~5.7.3",
    "vite": "^6.0.11",
    "vue-tsc": "^2.2.0"
  }
}
```

### A.2 `web/vite.config.ts`
```ts
import { fileURLToPath, URL } from "node:url";
import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [vue()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: {
    port: 5173,
    proxy: {
      "/search": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/parts": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/jobs": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/healthz": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/metrics": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/bom": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/catalog": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/kg": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/trend": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/mesh": { target: "http://127.0.0.1:8000", changeOrigin: true },
    },
  },
  build: { outDir: "dist", sourcemap: false },
});
```

### A.3 `api/service.py` 静态托管追加段（含已踩坑的修复）
```python
# ---- 前端静态托管（W1）----
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from machining_unified.config.paths import WEB_DIST_DIR

_API_PREFIXES = ("/search", "/parts", "/jobs", "/healthz", "/metrics", "/bom", "/catalog", "/kg", "/trend", "/mesh")

def _mount_frontend() -> None:
    assets_dir = WEB_DIST_DIR / "assets"
    index_file = WEB_DIST_DIR / "index.html"
    if not assets_dir.is_dir() or not index_file.is_file():
        logger.info("前端产物未找到（%s），API 以纯接口模式启动", WEB_DIST_DIR)
        return
    app.mount("/assets", StaticFiles(directory=assets_dir), name="web-assets")

    # 关键：response_model=None 必须写，否则 FastAPI 把返回注解当 response model
    # 解析，抛 FastAPIError: Invalid args for response field
    @app.get("/{full_path:path}", include_in_schema=False, response_model=None)
    def spa_fallback(full_path: str):
        if full_path.startswith(_API_PREFIXES):
            raise HTTPException(status_code=404, detail="接口不存在")
        candidate = (WEB_DIST_DIR / full_path).resolve()
        if WEB_DIST_DIR.resolve() in candidate.parents and candidate.is_file():
            return FileResponse(candidate)
        return HTMLResponse(index_file.read_bytes(), media_type="text/html")

_mount_frontend()
```

### A.4 `config/paths.py` 追加
```python
# 前端换栈（W1）的 Vue 构建产物目录：npm run build 输出到 web/dist，
# O5 服务壳静态托管它（见 api/service.py）。未构建时目录不存在，
# 服务壳安静跳过挂载，API 仍可独立启动。
WEB_DIST_DIR = PROJECT_ROOT / "web" / "dist"
```

### A.5 已踩坑清单（实现时对照）
1. **FastAPI 兜底路由**：返回注解会触发 response model 解析错误 → `response_model=None`（见 A.3）。
2. **vue-tsc 报 `Cannot find module 'node:url'`**：tsconfig 的 `types` 必须含 `"node"`，并安装 `@types/node`。
3. **npm 11 allow-scripts 警告**：esbuild/vue-demi postinstall 未批准，但 vite 构建正常，无需处理。
4. **图片检索异步**：`POST /search/image` 返回 `{job_id, status}`，必须轮询 `GET /jobs/{job_id}` 到 `done`，前端要处理 `error` 状态展示。
5. **Q3 已移除**：`quality_trend.json` 与 `scripts/nightly_gates.py` 已删（用户要求），W5 若涉及趋势图需先确认是否恢复该功能。
