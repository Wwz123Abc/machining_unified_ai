# 工艺智核（`machining_unified_ai`）全项目综合改进与优化方案

> **编制基线**：2026-12-28 | **线上地址**：`https://cad.wwz.hk.cn` | **数据基线**：`3,091 / 3,091 / 3,091`（catalog / cad_semantic / multimodal 全对齐）  
> **架构现状**：FastAPI（`0.141.1`）+ Vue 3（`3.5.13`）/ Element Plus / Three.js（`0.172.0`）单端口服务 + `build123d`（`0.15.0`）/ OpenCASCADE（`cadquery-ocp 7.9.3.1.1`）+ `ChromaDB`（`1.5.9`）/ `BGE` / `CLIP` / `BM25`

---

## 一、已完成基线（已验证生效）

| 领域 | 已落地改进 | 验证结果 |
| :--- | :--- | :--- |
| **本地启动与端口** | 新增双击启动器 `启动工艺智核.bat` + `start.ps1`；统一端口为 **`8010`**（修复 `vite.config.ts` 指向冲突端口 `8000` 的 bug）；自动检测本地 BGE 缓存并启用 `HF_HUB_OFFLINE=1` / `TRANSFORMERS_OFFLINE=1` | 避开端口冲突与冷启动卡死 |
| **启动性能** | `service.py` 迁移 `@app.on_event` → `lifespan`，将 BGE 预热改为后台 daemon 线程；`cad_rag.py` 显式传入 `local_files_only=True` | 冷启动从 **>3.5 分钟** 降至 **`3.70s`** |
| **后端加固** | 过期异步任务 TTL 自动清理（首次清掉 **28** 个旧文件）；全接口注入 `X-Request-ID`、`X-Process-Time-Ms` 与安全响应头；`top_k` 与文本长度边界校验 | `top_k=999` 正确拦截返回 **`422`** |
| **生产部署** | Ubuntu 24.04（`2 核 / 2 GB RAM + 1.9 GB Swap / 50 GB 磁盘`），`systemd` 单 worker（`127.0.0.1:8020`, `MemoryMax=1600M`）+ Nginx + Let's Encrypt HTTPS 自动续期 + 防扫描 `444` 规则 | 内存峰值 **`870.9 MB`（`0 B` Swap）** |
| **无头渲染修复** | 服务器安装 `libgl1`、`libosmesa6`、`libegl1`、`libgl1-mesa-dri`、`libxcursor1`，固定 `VTK_DEFAULT_OPENGL_WINDOW=vtkOSOpenGLRenderWindow` | 缩略图从段错误修复为 **`136.7 ms` `200 OK`** |
| **数据同步与治理** | 清理 `12.2 MB` 残留临时向量库 `cad_chroma_f27x8g3z`；分片上传 `2.3 GB` 原始 STEP 与 `3,110` 个预览缓存；新增 `incremental_import_steps.py` 增量入库工具 | 本地与线上均通过 `check_databases.py: OK` |
| **工程规范** | 新增 `pyproject.toml`（Python `3.12` / `pytest` markers / `ruff`）；同步 `README.md`；`standards_kb.py` 扩充至 **15 张卡片 + 中文混排 ASCII 负向环视正则 + 11 组口语同义词归一化 + 2200 字符预算**（已同步线上） | `pytest tests/test_text_to_cad.py` **9 passed**，`npm run build` 0 错误 |
| **Text-to-CAD P0/P1 优化** | `visual_critic.py` 注释与实现统一 `gemini-3.5-flash-lite` + SSE `vlm` 实时阶段 + DFM 审图卡片（本地实测 `100 分`）；`generator.py` 修正序号并新增 `DISABLE_GEMINI_ON_CN=1`；前端 `manualChunks` 分包（`index.js` `1,058 kB → 4.19 kB`）；Nginx 开启 `gzip` + `/assets/` 1 年不可变缓存 + `/api/text-to-cad/` `proxy_buffering off`；`systemd` `TimeoutStopSec=15`；`wwz` 沙箱限流 `T2C_MAX_QUEUE=4` + `T2C_WORKER_IDLE_TTL=180` + 每周日 `03:30` 自动 TTL 清理 cron | 线上 `https://cad.wwz.hk.cn` 实测 `200 OK` + `gzip` + `immutable` + 0 报错 |

---

## 二、总体改进优先级矩阵

```mermaid
flowchart LR
    P0["P0 立即修复<br/>(已证实的缺陷/失效)"] --> P1["P1 性能与体验<br/>(4Mbps带宽/2GB内存)"]
    P1 --> P2["P2 质量与运维<br/>(测试/安全/监控)"]
    P2 --> P3["P3 能力演进<br/>(真·企业级智能制造闭环)"]
```

---

## 三、P0：立即修复（已实测证实的问题，建议当天完成）

### 3.1 `visual_critic.py` 文档注释过期 + 国内线上直连提示
* **审查更正**：经核查当前源码，`machining_unified/text_to_cad/visual_critic.py` **第 63 行代码实际上已改为** `os.getenv("VLM_MODEL") or "gemini-3.5-flash-lite"`，**不会再因默认模型触发 `404`**；仅 **第 5 行 docstring 注释** 仍残留旧值 `默认模型 gemini-2.5-flash`。
* **优化方案**：
  1. 将第 5 行注释同步更新为 `gemini-3.5-flash-lite`（消除误导）；
  2. 线上环境位于国内腾讯云，`generativelanguage.googleapis.com` 实测 `HTTP 000` 超时阻断。建议在文档与状态接口中明确标注：**国内生产环境优先使用 `DASHSCOPE_API_KEY`（`qwen-vl-max`）**。
* **验收标准**：注释与实现完全一致；本地用 `GEMINI_API_KEY` 或线上用 `DASHSCOPE_API_KEY` 调用 `critique_four_view_png` 均返回合法 JSON 评分。

### 3.2 `standards_kb.py` 中文混排正则 `\b` 失效 + 待同步线上
* **现状问题**：
  1. 实测输入 `"4040铝型材支架，带2个M6沉头孔"` 时，`4040` 与 `M6` 的正则命中均为 **`False`**。根因是 Python 正则将中文字符视为 `\w`，`\b` 在 `个M6沉` 与 `4040铝` 之间不触发词边界；
  2. 新增的 **6 张高频标准卡片**（螺纹攻丝底孔、铝型材、钣金折弯、电机法兰、定位销/腰型孔、O型圈/卡簧槽）及打分排序逻辑目前仅在本地，线上仍为旧版 9 张卡片。
* **优化方案**：
  1. 将所有英数型号正则的 `\b...\b` 替换为 **ASCII 负向环视**：
     * 螺栓：`(?<![A-Za-z0-9])M(3|4|5|6|8|10|12|14|16|20)(?![A-Za-z0-9])`
     * 轴承：`(?<![0-9])6[023]\d{2}(?![0-9])`
     * 型材：`(?<![0-9])(2020|2040|3030|3060|4040|4080)(?![0-9])`
  2. 将更新后的 `standards_kb.py` 同步到 `/opt/machining-unified-ai/` 并重启服务。
* **验收标准**：上述测试句中 `4040`、`M6` 均精准触发正则 `+3` 分。

### 3.3 `generator.py` `_SYSTEM_PROMPT` 序号重复与模型地域提示
* **现状问题**：
  1. `machining_unified/text_to_cad/generator.py` 第 45 行和第 54 行出现两个重复的 **`3.`** 序号；
  2. 线上 `https://cad.wwz.hk.cn/text-to-cad` 下拉框直接展示 Gemini 系列，但国内服务器无法直连 Google API，用户误选会直接请求失败超时。
* **优化方案**：
  1. 修正 `_SYSTEM_PROMPT` 序号为 `1..6`；
  2. 在 `generator.py` 的 `ModelConfig` 中增加可选的 `region_hint` / `reachable` 提示字段（或由 `.env` 配置 `DISABLE_GEMINI_ON_CN=1` 标记提示），让线上用户一眼知道哪些模型直连可用、哪些需付费配额或海外中转。

### 3.4 密钥轮换（安全卫生）
* **现状问题**：配置过程中，Gemini API Key 曾在截图与对话中出现过。
* **优化方案**：所有测试收尾后，在 Google AI Studio 创建新 Key 替换本地与服务器 `.env` 中的旧值，并删除旧 Key。

---

## 四、P1：性能、带宽与体验优化（针对 `4 Mbps` 带宽 & `2 GB` 内存）

### 4.1 前端包体拆分（解决 `index.js` `1,058 kB` 告警）
* **现状问题**：`vite build` 输出 `dist/assets/index-1tvQFY28.js` 为 **`1,058.12 kB`**（gzip `348 kB`），在 **`4 Mbps`** 出口带宽下首屏加载偏慢。
* **优化方案**：
  1. 在 `web/vite.config.ts` 中配置 `build.rollupOptions.output.manualChunks`，将 `vue`/`vue-router`/`pinia`、`element-plus`、`three` 拆分为独立 vendor chunk；
  2. 在 Nginx 开启 `gzip on;` 与 `gzip_types application/javascript text/css application/json image/svg+xml;`，并对 `/assets/` 设置 `Cache-Control: public, max-age=31536000, immutable`。
* **预期收益**：首屏 JS 体积与后续热更新下载量降低 **50%~70%**。

### 4.2 `standards_kb.py` 进阶：同义词 + `BM25` + 精准行裁剪
* **现状问题**：
  1. 口语化表达（如“打牙/攻牙”“42电机”“跑道孔”）可能漏命中；
  2. 命中 `M6` 时会把 `M3~M16` 整张表塞进 `system`，略微浪费 Token。
* **优化方案**：
  1. 复用已安装的 `rank-bm25==0.2.2`（零新增依赖），建立 **同义词归一化表 + `BM25` + ASCII 正则** 混合打分；
  2. 引入字符预算（如 `max_chars=2200`）替代固定 `max_snippets=4`；
  3. 在 `retrieve_engineering_context()` 中返回命中原因（便于前端透明展示与调试）。

### 4.3 常驻热核沙箱内存与冷启动优化
* **现状问题**：服务器仅 `2 GB RAM`，当前 `machining-unified-ai` 主进程约 `870 MB`，加上 `build123d` 常驻子进程并发时逼近 `1.2~1.6 GB`。
* **优化方案**：
  1. 将服务器端 `_WARM_WORKER` 的 `_MAX_CONCURRENT_QUEUE` 从 `8` 适度下调或按环境变量配置（`T2C_MAX_QUEUE=4`、`T2C_WORKER_IDLE_TTL=180`）；
  2. 对 `systemd` 的 `TimeoutStopSec` 设短（如 `15s`），避免重启时卡在后台线程等待 `90s`（此前已真实触发过一次 90 秒 `502 Bad Gateway`！）。

### 4.4 `systemd` / Nginx 体验细节
* 在 `Nginx` 中为 `/api/text-to-cad/` 的流式进度或长请求显式关闭缓冲（`proxy_buffering off;`），确保推理模型生成时的实时进度能即时到达浏览器。

---

## 五、P2：工程质量、测试与运维加固

### 5.1 `tests/` 测试分层与 CI 自动化
* **现状问题**：目前 `tests/` 目录下共有 **28 个**测试文件。直接跑 `pytest` 时，`tests/test_api_service.py` 因依赖在线 `8010` 服务报 5 个 `ConnectError`，重型模型/图谱测试拖慢日常回归。
* **优化方案**：
  1. 在 `pyproject.toml` 中注册 `markers = ["unit", "integration", "slow"]`；
  2. 给 `test_api_service.py` 标记 `@pytest.mark.integration`，让日常 `pytest -m "not integration and not slow"` **10 秒内完成回归**；
  3. 增加针对 **新增 6 张国标卡片与 `\b` 替代正则** 的专项单元测试。

### 5.2 `standards_kb.py` 外置化与权威核对
* **现状问题**：所有标准卡片硬编码在 Python 源码中，修改标准必须改代码并重新发版。
* **优化方案**：
  1. 将 `_SNIPPETS` 迁出到 `data/knowledge/standards/*.json`（保留版本号与来源字段 `source: "GB/T 5277-2017"`、`verified: true/false`）；
  2. 在投产前用权威标准 PDF 或供应商目录（如米思米/怡合达）复核精度敏感项（O 型圈槽深、挡圈槽径、铝型材槽口公差）；
  3. 从本地 `AI机械文件资料` 中提取真正有价值的 **2 个 BOM Excel + 18 张 PDF 工程图** 摘要，沉淀为企业自有标准卡片。

### 5.3 运维备份与监控闭环
* **现状问题**：`data/runtime/text_to_cad/` 与 `text_to_cad_audit.jsonl` 会随线上使用持续增长，目前缺少定期清理与异地备份策略。
* **优化方案**：
  1. 配置每周 `cron` 跑 `scripts/backup_data.py`（仅备份 `catalogs`、`config`、`knowledge`、`text_to_cad_audit.jsonl`，不包含 `2.3 GB` 静态 STEP）；
  2. 增加对 `data/runtime/text_to_cad/` 过期临时会话（如 `>30 天` 未修改）的 TTL 清理脚本；
  3. 定期检查 `text_to_cad_audit.jsonl` 的 **一次成功率、平均自愈次数、平均耗时与 Token 成本**，驱动提示词持续迭代。

### 5.4 安全加固建议
* 当前线上 **https://cad.wwz.hk.cn** 无用户登录鉴权（公网任何人均可访问并消耗 DeepSeek/Gemini Token）。
* **建议**：在 Nginx 层先加一层极轻量的 **HTTP Basic Auth（或 API Token / 简单登录页）**，至少保护 `POST /api/text-to-cad/` 与写接口 `POST /catalog/classifications`，防止公网爬虫误刷额度！

---

## 六、P3：长期能力演进（差异化杀手锏）

### 6.1 Text-to-CAD × 3,091 历史模型库「真·企业级 RAG 联动」
* **核心思路**：用户在 Text-to-CAD 输入自然语言需求后，在调用 LLM 之前**先调用项目现有的 `cad_rag`（`BGE + ChromaDB + BM25`）** 检索库里最相似的 **1~2 个历史真实零件**。
* **注入内容**：把历史件的真实外包尺寸、常用壁厚、常用孔径摘要作为参考一起注入 `system`，让 AI 生成的新零件**天然符合公司自己的历史设计习惯与工艺规范**。

### 6.2 真正增补高价值单件模型（可选）
* 此前对 `AI机械文件资料` 的 277 个异名 STEP 做了严格审计，剔除了 17 个整机装配体、6 个大型曲面/装配体、244 个同 `part_id` 变体后，剩下 **6 个真正的新单件**（如 `OMRON_G9SE_201.step`、`KR45H10A_...`）。
* 需要时直接用已写好的 [incremental_import_steps.py](file:///c:/Users/w/Desktop/freecad/machining_unified_ai/scripts/incremental_import_steps.py) 秒级增量入库即可。

### 6.3 FreeCAD 1.1.3 插件化联动
* 开发一个极简 FreeCAD 宏按钮（`search_in_library.py`）：设计师在 FreeCAD 里画完零件点一下，自动导出临时 STEP 并调用 `https://cad.wwz.hk.cn/search/step`，在公司 3,091 零件库里瞬间查重！

---

## 七、建议执行节奏

| 阶段 | 包含条目 | 当前状态 |
| :--- | :--- | :---: |
| **第 1 批（立刻能做）** | P0（3.1 注释同步 + 3.2 正则修复并同步线上 + 3.3 序号修正与国内地域保护）+ `TimeoutStopSec=15` | **已完成并上线**（3.4 Key 轮换待手动操作） |
| **第 2 批（体验飞跃）** | P1（前端 `manualChunks` 分包 + Nginx `gzip` + 1 年缓存 + SSE 关缓冲 + 沙箱限流参数） | **已完成并上线**（P2.4 基础鉴权待确认账密） |
| **第 3 批（工程化）** | P1.2（同义词归一化 + 字符预算）+ P2.1（`pytest` 分层 marker 与专项单测）+ P2.3（每周定时 TTL 清理 cron） | **已完成并上线** |
| **第 4 批（差异化）** | P2.2（标准库 JSON 外置化）+ P3.1（联动 3,091 历史模型库的真·企业级 RAG） | 待按需推进 |

---

> **文档说明**：如确认执行，可直接回复 **「执行第 1 批」** 或指定具体编号（如 `3.1, 3.2, 4.1`），我将逐项修改、实测验证并同步至线上。
