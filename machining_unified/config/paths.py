"""项目内所有数据路径的唯一注册表。"""

from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ASSETS_DIR = PROJECT_ROOT / "assets"
DATA_ROOT = PROJECT_ROOT / "data"

CATALOG_DIR = DATA_ROOT / "catalogs"
CAD_CATALOG_PATH = CATALOG_DIR / "cad_models.json"
CAD_DUPLICATES_PATH = CATALOG_DIR / "cad_duplicates.json"
PART_MANIFEST_PATH = CATALOG_DIR / "part_manifest.json"
# 人工复核覆盖的零件族标签（L2）：自动几何分类（classify_part_family）出错时
# 工程师手动修正，覆盖优先级高于几何分类，只改分类标签、不改任何几何特征。
PART_CLASSIFICATION_OVERRIDES_PATH = CATALOG_DIR / "part_classification_overrides.json"
# 身份检索（I 组）的指纹冲突组人工判定 ground truth：I3 建骨架时先写入
# true_twin/false_positive/unlabeled 三态，I2 做归一化几何验证时把 unlabeled
# 逐组改判为前两者之一——同一份文件贯穿两个工作项，不是各自另建一份。
IDENTITY_GROUND_TRUTH_PATH = CATALOG_DIR / "identity_ground_truth.json"
MULTIMODAL_MANIFEST_PATH = CATALOG_DIR / "unified_multimodal_manifest.json"
# 装配拆解的来源台账：记录每个零件出自哪个装配、被哪些装配共用。
DECOMPOSED_PARTS_PATH = CATALOG_DIR / "decomposed_parts.json"

# 检索打分权重的外置配置；文件不存在时使用代码内的默认值。
CONFIG_DIR = DATA_ROOT / "config"
RETRIEVAL_PARAMS_PATH = CONFIG_DIR / "retrieval_params.json"
# 自然语言检索的分类树/同义词表（N2）；文件不存在时 knowledge/terms.py 用内置兜底数据。
CLASSIFICATION_TREE_PATH = CONFIG_DIR / "classification_tree.json"
# 外购件二级类别识别规则（L4）：与上面的 N2 分类树是两码事——N2 是"6 个几何族
# 的中文同义词"，这份是"外购标准件按品牌/型号特征分到紧固件/轴承/导轨…这类
# 商用类别"，不共用文件，避免两套用途混进一份配置里改错。
VENDOR_CATEGORY_RULES_PATH = CONFIG_DIR / "vendor_category_rules.json"
# 企业编码前缀 → 系列分类骨架（身份为主分类第①步）；由 scripts/build_part_prefix_classes.py
# 生成统计骨架，企业填 label（系列含义）；文件缺失时 part_classification.py 用"<前缀> 系列"占位。
PART_PREFIX_CLASSES_PATH = CONFIG_DIR / "part_prefix_classes.json"

# GNN 零件分类模型（外部训练产物，"3D_STEP_Classification" 项目导出，2026-08-26
# 引入）：只作为"分类"列四层合并解析（knowledge/part_classification.py）第④层
# 几何兜底的替代实现，导入期（scripts/build_cad_catalog.py）离线跑一次、结果
# 写进目录，不在检索/展示时现算——不替换 `classify_part_family` 本身，检索
# 链路（族路由/几何相似度打分）继续用几何规则，零改动。
GNN_CLASSIFIER_MODEL_DIR = DATA_ROOT / "models" / "gnn_part_classifier"

ENTERPRISE_DIR = DATA_ROOT / "enterprise"
CAD_SAMPLES_DIR = ENTERPRISE_DIR / "cad_samples"
ASSEMBLY_PACKAGES_DIR = ENTERPRISE_DIR / "assembly_packages"

RUNTIME_DIR = DATA_ROOT / "runtime"
# 三维预览的三角网格落盘缓存。网格化（BRepMesh）发生在三角面截断之前，
# 是预览耗时的真正来源，且进程内 lru_cache 重启即失效。
MESH_CACHE_DIR = RUNTIME_DIR / "meshes"
# 图片检索用的三角网格落盘缓存，与 MESH_CACHE_DIR 是两套独立缓存：
# 两者都缓存三角网格而非渲染图（一旦网格在缓存里，旋转到任意角度只是内存里的
# 投影计算，不必再缓存每个角度的图片），但坐标口径不同——MESH_CACHE_DIR 里的
# 网格经过了 TopLoc 变换与居中缩放归一化（服务于 3D 查看器画布），这里的网格是
# cad/visual.py 用于渲染预览图和 CLIP 编码的原始坐标，两者不能混用同一份缓存。
VISUAL_CACHE_DIR = RUNTIME_DIR / "visual_previews"
# 知识图谱构图结果的磁盘缓存。508 条目录构图是 O(n^2) 的圆柱接口两两比较，
# 实测 55~90 秒；跨进程/重启复用，避免每次冷启动都重新付出这个代价。
KNOWLEDGE_GRAPH_CACHE_PATH = RUNTIME_DIR / "knowledge_graph.json"
# 查询指标快照。指标本身只存在于运行中的 Streamlit 进程内存里（见
# observability/metrics.py），外部脚本（scripts/metrics_snapshot.py）是另一个
# 进程，看不到那份内存状态；每次查询后把快照原子写到这里，供进程外读取。
METRICS_SNAPSHOT_PATH = RUNTIME_DIR / "metrics_snapshot.json"
# O5 服务壳的图片检索异步任务状态。多 worker 部署下 uvicorn 的负载均衡不保证
# 同一个 job_id 的提交与后续轮询落在同一个 worker 进程，进程内内存字典
# （dict）看不见别的进程写入的任务，会把"处理中"误判成"job_id 不存在"。
# 每个任务一个文件、原子写：提交它的 worker 建文件写 pending，处理完的
# worker（可能是同一个）覆盖写 done/error，任意 worker 的 GET 都读同一份。
API_JOB_STORE_DIR = RUNTIME_DIR / "search_jobs"
# 检索结果反馈闭环（工业化计划 D5）。JSON Lines 格式、只追加：见
# observability/feedback.py 顶部注释，为什么不用"整份数组读-改-写"。
FEEDBACK_PATH = RUNTIME_DIR / "feedback.json"
# Text-to-CAD 参数化建模会话产物（生成的 .py / .step / .stl / .dxf / 网格缓存与对话历史）。
TEXT_TO_CAD_DIR = RUNTIME_DIR / "text_to_cad"

VECTOR_STORES_DIR = DATA_ROOT / "vector_stores"
CAD_VECTOR_DIR = VECTOR_STORES_DIR / "cad_semantic"
MULTIMODAL_VECTOR_DIR = VECTOR_STORES_DIR / "multimodal"

# 前端换栈（W1，见 WEB_FRONTEND_MIGRATION.md）的 Vue 构建产物目录：
# npm run build 输出到 web/dist，O5 服务壳静态托管它（见 api/service.py）。
# 未构建时目录不存在，服务壳安静跳过挂载，API 仍可独立启动。
WEB_DIST_DIR = PROJECT_ROOT / "web" / "dist"
