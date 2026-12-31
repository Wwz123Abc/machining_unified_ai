"""工程语义、知识图谱与层级混合检索。"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections import defaultdict
from functools import lru_cache
from typing import Any

from chromadb.errors import ChromaError

from machining_unified.cad.extraction import classify_part_family, geometry_semantics
from machining_unified.cad.retrieval import load_cad_catalog
from machining_unified.config.paths import CAD_CATALOG_PATH, KNOWLEDGE_GRAPH_CACHE_PATH
from machining_unified.config.retrieval_params import get_retrieval_params
from machining_unified.knowledge.manifests import (
    assemblies_using_part,
    assembly_manifest_for,
    load_assembly_manifests,
)
from machining_unified.knowledge.part_ids import extract_part_ids

logger = logging.getLogger(__name__)


# 每条检索结果保留独立的向量、BM25、Ensemble 与图谱贡献，
# 让工程师能够了解模型为何被选中。
FAMILY_LABELS = {
    "shaft": "轴类零件",
    "sleeve": "套筒/衬套类零件",
    "plate": "板件/法兰类零件",
    "housing": "箱体/支架类零件",
    "complex": "复杂机械零件",
    "general": "通用机械零件",
}
DOMAIN_TERMS = (
    "传递转矩", "旋转支撑", "装配定位", "轴承配合", "联轴器", "导向", "间隙控制",
    "支撑", "衬套", "承载", "安装定位", "孔位磨损", "壁厚", "裂纹", "轴类", "套筒",
    "法兰", "板件", "箱体", "支架", "维护", "装配", "轴承", "薄壁", "圆柱", "孔",
)


def tokenize(text: str) -> list[str]:
    # 中文没有空格分词。领域词表与重叠二元词为 BM25 提供轻量、无额外依赖的分词，
    # 可兼顾工程提问和零件编号。
    """Chinese-aware tokens for BM25 and evidence matching."""
    normalized = text.lower()
    tokens = re.findall(r"[a-z0-9_]+", normalized)
    for term in DOMAIN_TERMS:
        if term in normalized:
            tokens.append(term)
    chinese = "".join(re.findall(r"[\u4e00-\u9fff]", normalized))
    tokens.extend(chinese[index : index + 2] for index in range(max(0, len(chinese) - 1)))
    return tokens or ["empty"]


def part_family(record: dict[str, Any]) -> str:
    return record.get("part_family") or classify_part_family(record.get("features", {}), record.get("file_name", ""))


def engineering_profile(record: dict[str, Any]) -> dict[str, Any]:
    family = part_family(record)
    profiles = {
        "shaft": (["传递转矩", "旋转支撑", "装配定位"], ["与轴承配合", "可与键或联轴器连接"], ["检查磨损", "检查同轴度和配合表面"]),
        "sleeve": (["导向", "间隙控制", "支撑或衬套"], ["可与轴或壳体形成配合", "用于定位或隔离"], ["检查内外圆磨损", "检查壁厚和变形"]),
        "plate": (["安装连接", "定位支撑", "载荷传递"], ["可作为法兰或安装基面", "可连接紧固件或壳体"], ["检查平面度", "检查孔位磨损"]),
        "housing": (["承载", "安装定位", "容纳旋转组件"], ["可容纳轴承", "可与轴类部件形成装配关系"], ["检查孔位磨损", "检查安装面和裂纹"]),
        "complex": (["多特征机械连接", "安装定位"], ["需结合 BOM 与装配约束确认关系"], ["检查关键孔位", "检查多特征配合面"]),
        "general": (["待人工标注功能"], ["待人工确认装配关系"], ["待人工建立维护规则"]),
    }
    functions, assembly, maintenance = profiles[family]
    semantic = record.get("features", {}).get("geometry_semantics") or geometry_semantics(record.get("features", {}))
    return {
        "family": family,
        "name": FAMILY_LABELS[family],
        "functions": functions,
        "assembly": assembly,
        "maintenance": maintenance,
        "geometry": semantic,
        "inference_note": "功能与装配关系为几何规则候选；必须由图纸、BOM 与工程师确认。",
    }


def enriched_text(record: dict[str, Any], *, include_identity: bool = True) -> str:
    # 统一检索文本区分几何事实、推断候选和导入的 BOM 事实，
    # 避免把一种来源误认为另一种来源。
    profile = engineering_profile(record)
    features = record.get("features", {})
    bbox = features.get("bounding_box") or {}
    dimensions = " × ".join(str(bbox.get(key)) for key in ("length_x_mm", "length_y_mm", "length_z_mm") if bbox.get(key) is not None)
    geometry = profile["geometry"]
    machining = "、".join(features.get("machining_feature_candidates", [])) or "未确认"
    assembly_structure = features.get("assembly_structure", {})
    assembly_text = (
        f"STEP 装配结构：自由根 {assembly_structure.get('free_shape_count')}，装配根 {assembly_structure.get('assembly_root_count')}。"
        if assembly_structure.get("available")
        else "STEP 装配结构：未读取到可用产品树。"
    )
    # 图号与 BOM 都属于来源信息：上传的查询模型没有图号、也查不到装配清单。
    # 把它们写进语义文本会让查询与文档产生固定偏移，实测足以让装配体
    # 被挤出自身查询的候选集（余弦 0.9080，对齐图号后为 1.0000）。
    manifest = assembly_manifest_for(str(record.get("part_id", ""))) if include_identity else None
    bom_text = ""
    if manifest:
        component_preview = "、".join(item["name"] for item in manifest["bom_items"][:8] if item["name"])
        bom_text = f"真实 BOM：装配 {manifest['assembly_id']} 含 {manifest['component_count']} 个物料条目；典型部件：{component_preview}。"
    heading = f"模型 {record.get('part_id')}：" if include_identity else "零件："
    return "\n".join(
        [
            f"{heading}{profile['name']}；尺寸 {dimensions or '未提取'} mm。",
            f"形态：{geometry['shape']}；复杂度：{geometry['complexity']}；{geometry['radius_profile']}。",
            f"几何事实：实体 {features.get('solid_count')}，面 {features.get('face_count')}，圆柱面 {features.get('surface_types', {}).get('cylinder')}，平面 {features.get('surface_types', {}).get('plane')}。",
            assembly_text,
            bom_text,
            f"加工候选：{machining}。",
            f"功能候选：{'、'.join(profile['functions'])}。装配候选：{'、'.join(profile['assembly'])}。",
            f"维护关注：{'、'.join(profile['maintenance'])}。{profile['inference_note']}",
        ]
    )


def build_knowledge_graph(records: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    # 导入的 BOM/工程图边是事实；类别/接口边仍明确标为候选，
    # 因为仅凭几何无法证明真实的装配关系。
    records = records or load_cad_catalog()
    nodes: list[dict[str, str]] = []
    edges: list[dict[str, str]] = []
    node_ids: set[str] = set()

    def add_node(node_id: str, label: str, kind: str) -> None:
        if node_id not in node_ids:
            nodes.append({"id": node_id, "label": label, "kind": kind})
            node_ids.add(node_id)

    for record in records:
        part_id = str(record["part_id"])
        profile = engineering_profile(record)
        family_id = f"family:{profile['family']}"
        add_node(part_id, part_id, "model")
        add_node(family_id, profile["name"], "family")
        edges.append({"source": part_id, "target": family_id, "label": "属于"})
        for function in profile["functions"]:
            function_id = f"function:{function}"
            add_node(function_id, function, "function")
            edges.append({"source": part_id, "target": function_id, "label": "支持候选"})
    # 装配拆解台账里的归属来自 XCAF 产品树遍历，与 BOM 同为事实，不是几何推断。
    # 没有它，484 个拆解件在图谱里只有候选边、没有任何事实边，
    # "这个零件还被哪些装配用到"也无从回答。
    for record in records:
        part_id = str(record["part_id"])
        for index, assembly_id in enumerate(assemblies_using_part(part_id)):
            assembly_node = f"assembly:{assembly_id}"
            add_node(assembly_node, f"{assembly_id} 装配", "assembly")
            edges.append(
                {
                    "source": part_id,
                    "target": assembly_node,
                    # 首个是拆出它的装配，其余是共用它的装配；两者都是事实，但含义不同。
                    "label": "拆自装配" if index == 0 else "该装配也使用",
                }
            )

    catalog_ids = {str(record["part_id"]) for record in records}
    for manifest in load_assembly_manifests():
        assembly_id = manifest["assembly_id"]
        assembly_node = f"assembly:{assembly_id}"
        add_node(assembly_node, f"{assembly_id} 装配", "assembly")
        for item in manifest["bom_items"]:
            bom_node = f"bom:{assembly_id}:{item['part_id']}"
            label = item["name"] or item["part_id"]
            add_node(bom_node, label, "bom_part")
            quantity = item.get("quantity") or "?"
            edges.append({"source": assembly_node, "target": bom_node, "label": f"BOM ×{quantity}"})
            if item.get("drawing_file"):
                edges.append({"source": bom_node, "target": f"drawing:{item['normalized_part_id']}", "label": "工程图"})
                add_node(f"drawing:{item['normalized_part_id']}", item["drawing_no"] or item["normalized_part_id"], "bom_part")
            if item["normalized_part_id"] in catalog_ids:
                edges.append({"source": bom_node, "target": item["normalized_part_id"], "label": "关联 STEP"})
    families = {part_family(record) for record in records}
    for left, right, relation in (("shaft", "sleeve", "可能配合"), ("shaft", "housing", "可能装配"), ("plate", "housing", "可能安装")):
        if left in families and right in families:
            edges.append({"source": f"family:{left}", "target": f"family:{right}", "label": relation})
    interface_edges: set[tuple[str, str]] = set()
    interface_degree: defaultdict[str, int] = defaultdict(int)
    for index, left in enumerate(records):
        left_interfaces = left.get("features", {}).get("cylindrical_interfaces", [])
        for right in records[index + 1 :]:
            if part_family(left) == part_family(right):
                continue
            right_interfaces = right.get("features", {}).get("cylindrical_interfaces", [])
            matches = [max(float(left_face["radius_mm"]), float(right_face["radius_mm"])) for left_face in left_interfaces for right_face in right_interfaces if {left_face.get("role"), right_face.get("role")} == {"inner", "outer"} and float(left_face["radius_mm"]) >= 5.0 and abs(float(left_face["radius_mm"]) - float(right_face["radius_mm"])) <= 0.03]
            matches.sort(reverse=True)
            if matches:
                key = tuple(sorted((str(left["part_id"]), str(right["part_id"]))))
                if key not in interface_edges and interface_degree[key[0]] < 2 and interface_degree[key[1]] < 2:
                    interface_edges.add(key)
                    interface_degree[key[0]] += 1
                    interface_degree[key[1]] += 1
                    edges.append({"source": key[0], "target": key[1], "label": f"圆柱接口候选 R≈{matches[0]:.2f} mm"})
    return {"nodes": nodes, "edges": edges}


def _read_knowledge_graph_cache(catalog_mtime_ns: int) -> dict[str, Any] | None:
    """尝试从磁盘缓存读取知识图谱；缓存不存在、损坏或已过期时返回 None。

    过期判据是 CAD 目录文件的 mtime——目录一变，缓存必须重新构建，
    不需要人工清缓存或重启进程。
    """
    if not KNOWLEDGE_GRAPH_CACHE_PATH.is_file():
        return None
    try:
        payload = json.loads(KNOWLEDGE_GRAPH_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("知识图谱磁盘缓存不可读，将重新构建", exc_info=True)
        return None
    if not isinstance(payload, dict) or payload.get("catalog_mtime_ns") != catalog_mtime_ns:
        return None
    graph = payload.get("graph")
    return graph if isinstance(graph, dict) else None


def _write_knowledge_graph_cache(graph: dict[str, Any], catalog_mtime_ns: int) -> None:
    """原子落盘：使用唯一临时文件 + replace，防止多进程冷启动写冲突及异常残留。"""
    import os
    import tempfile

    temporary: Path | None = None
    try:
        KNOWLEDGE_GRAPH_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temp_name = tempfile.mkstemp(suffix=".tmp", dir=KNOWLEDGE_GRAPH_CACHE_PATH.parent)
        os.close(descriptor)
        temporary = Path(temp_name)
        temporary.write_text(
            json.dumps({"catalog_mtime_ns": catalog_mtime_ns, "graph": graph}, ensure_ascii=False),
            encoding="utf-8",
        )
        temporary.replace(KNOWLEDGE_GRAPH_CACHE_PATH)
    except Exception:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        # 缓存写不进去不影响功能，只是这次进程内命中之后、下次冷启动还要重新付出构图代价。
        logger.warning("知识图谱磁盘缓存写入失败，本次不缓存", exc_info=True)


@lru_cache(maxsize=1)
def _cached_knowledge_graph(catalog_mtime_ns: int) -> tuple[str, ...]:
    """把图谱序列化后缓存，避免每条检索结果都重新遍历目录构图。

    两级缓存：进程内 ``lru_cache`` 最快；跨进程/重启退化到磁盘缓存
    （508 条目录的 O(n^2) 圆柱接口两两比较实测 55~90 秒，值得跨进程复用）；
    两级都未命中才真正重新构图。``catalog_mtime_ns`` 是两级缓存共同的失效判据，
    调用方必须每次都传入当前 mtime，不能省略——省略就退回"重启才刷新"的旧行为。
    """
    graph = _read_knowledge_graph_cache(catalog_mtime_ns)
    if graph is None:
        graph = build_knowledge_graph()
        _write_knowledge_graph_cache(graph, catalog_mtime_ns)
    return (json.dumps(graph, ensure_ascii=False),)


# 后台预热：冷缓存的构图代价（508 条目录实测 55~90 秒）不该由"第一个点开
# 结果卡片的用户"独自承担。预热只解决"谁来付出这份代价"，不改变
# expand_part_relations 本身的同步语义——测试（尤其 R2 门禁）和其它服务端
# 调用方依赖它总是返回完整正确的结果，绝不能被悄悄换成"还没准备好"的占位值。
# 因此这里新增的都是独立的探测/预热函数，只有 UI 渲染路径会用到"未就绪就跳过"
# 这条分支，具体在 ui/retrieval_components.render_graph_relations。
_kg_warm_lock = threading.Lock()
_kg_warm_started_for_mtime: int | None = None


def knowledge_graph_cache_is_warm(catalog_mtime_ns: int) -> bool:
    """只读探测磁盘缓存是否已对当前目录 mtime 就绪，不触发任何构建。"""
    return _read_knowledge_graph_cache(catalog_mtime_ns) is not None


def warm_knowledge_graph_cache_async(catalog_mtime_ns: int) -> None:
    """后台线程预热磁盘缓存，立即返回，不等待构建完成。

    用锁 + "已为这个 mtime 启动过"的记录防止重复构建：Streamlit 每次用户
    交互都会重跑 app.py，没有这层保护，每次重跑都会尝试再起一个后台线程。
    """
    global _kg_warm_started_for_mtime
    with _kg_warm_lock:
        if _kg_warm_started_for_mtime == catalog_mtime_ns:
            return
        _kg_warm_started_for_mtime = catalog_mtime_ns
        if knowledge_graph_cache_is_warm(catalog_mtime_ns):
            return

        def _build() -> None:
            try:
                _cached_knowledge_graph(catalog_mtime_ns)
            except Exception:
                logger.exception("知识图谱后台预热构建失败")

        threading.Thread(target=_build, name="kg-cache-warm", daemon=True).start()


def ensure_knowledge_graph_ready() -> bool:
    """磁盘缓存就绪返回 True；未就绪时顺带触发后台预热并返回 False。

    调用方在 False 时不应该再调用 expand_part_relations——那会退回同步
    构建，等于没做这个优化。应该展示一个"构建中，稍后刷新"的提示。
    """
    from machining_unified.observability.metrics import record_cache_event

    catalog_mtime_ns = CAD_CATALOG_PATH.stat().st_mtime_ns if CAD_CATALOG_PATH.is_file() else 0
    warm = knowledge_graph_cache_is_warm(catalog_mtime_ns)
    record_cache_event("knowledge_graph", hit=warm)
    if warm:
        return True
    warm_knowledge_graph_cache_async(catalog_mtime_ns)
    return False


def expand_part_relations(part_id: str) -> dict[str, list[dict[str, str]]]:
    """取出某个零件在知识图谱中的直接邻域，对应实现方案 L2 的图谱扩展检索。

    导入的 BOM 与工程图边是事实；类别、功能和圆柱接口边只是几何规则推断出的候选。
    两者分开返回，界面不得把它们混为同一种证据。
    """
    catalog_mtime_ns = CAD_CATALOG_PATH.stat().st_mtime_ns if CAD_CATALOG_PATH.is_file() else 0
    graph = json.loads(_cached_knowledge_graph(catalog_mtime_ns)[0])
    labels = {node["id"]: node["label"] for node in graph["nodes"]}
    kinds = {node["id"]: node["kind"] for node in graph["nodes"]}
    # BOM 与装配节点来自真实导入资料；类别/功能/接口节点来自几何规则。
    factual_kinds = {"assembly", "bom_part"}
    facts: list[dict[str, str]] = []
    candidates: list[dict[str, str]] = []
    for edge in graph["edges"]:
        if part_id not in (edge["source"], edge["target"]):
            continue
        other = edge["target"] if edge["source"] == part_id else edge["source"]
        item = {
            "relation": edge["label"],
            "node": labels.get(other, other),
            "kind": kinds.get(other, "unknown"),
        }
        (facts if item["kind"] in factual_kinds else candidates).append(item)
    return {"facts": facts, "candidates": candidates}


def _family_score(query_tokens: frozenset[str], profile: dict[str, Any]) -> float:
    """族先验（family prior）：查询词与族画像词的重合度。

    2026-08-24 P2-a 曾尝试把归一化从"只除以查询词数"改成 Dice 系数（除以两侧
    词数均值），假设是长查询里的虚词会稀释命中占比（问题四）。**独立黄金集复测
    证伪了这个假设**：Dice 版本没有修复问题四本要解决的负例命中率回归
    （`'XC3-KJ-555'`/`'装配体'` 两个失败案例根因是 BM25 词法层面的同批次相邻件
    近似打平、以及短查询下的强词法+族重合，都与查询长度稀释无关），反而让
    hybrid Recall@10 从 31.0% 掉到 27.6%、category 从 25% 掉到 12.5%——已改回
    原公式。改名为 family_prior（诚实反映它是词袋重合而非知识图谱）予以保留，
    长度归一化本身不予采纳；负例命中率回归仍待后续单独排查，不能靠这个公式解决。

    2026-08-25 参数从原始 ``query`` 字符串改成调用方预先算好的 ``query_tokens``：
    这个函数在同一次检索里会对全库每条记录各调用一次，query 本身不变，之前
    每次调用都重新 tokenize(query) 是纯浪费——3091 条目录下实测 cProfile 显示
    这一处贡献了检索总耗时的可观比例。tokenize(profile) 无法类似地提到循环外
    （每条记录的族画像文本不同），只优化确定重复的这一半。
    """
    profile_tokens = set(tokenize(" ".join([profile["name"], *profile["functions"], *profile["assembly"], *profile["maintenance"]])))
    return len(query_tokens & profile_tokens) / max(1, len(query_tokens))


def route_engineering_intent(query: str, records: list[dict[str, Any]] | None = None, top_families: int = 2) -> list[str]:
    # 无关文本不返回类别；层级检索随后搜索全库，避免硬过滤误丢有效证据。
    records = records or load_cad_catalog()
    query_tokens = frozenset(tokenize(query))
    representative = {part_family(record): engineering_profile(record) for record in records}
    scored = sorted(((family, _family_score(query_tokens, profile)) for family, profile in representative.items()), key=lambda item: item[1], reverse=True)
    if not scored or scored[0][1] <= 0:
        return []
    threshold = max(0.08, scored[0][1] * 0.35)
    return [family for family, score in scored if score >= threshold][:top_families]


# RRF（Reciprocal Rank Fusion）标准常数，控制融合对名次差异的敏感度——
# 值越小，头部名次差异对融合分影响越大；60 是信息检索文献里的常见默认值，
# 本库候选规模（几百条）没有理由偏离这个惯例值，不引入一个新的魔法数字。
_RRF_K = 60
# RRF 融合分本身很小（约 1/60 量级）。三路权重和为 1 时，某条记录若在
# 三路都排名第一，理论满分恰为 1/(K+1)——乘回这个常数把最终分数重新
# 映射到 0~1，不是为了好看，是 UI 从一开始就假设"混合相关度"落在 0~1
# 区间展示，这层既有约定不该被这次重构顺带破坏。
_RRF_SCORE_NORMALIZER = _RRF_K + 1


def _rank_positive_scores(scores: dict[str, float]) -> dict[str, int]:
    """把 part_id → 分数 转成 part_id → 名次（从 1 开始），只对分数为正的
    记录赋名次。

    分数 <=0 表示这一路信号对这条记录没有任何真实依据（比如 BM25 原始分数
    为 0，意味着一个查询词都不重合）——不参与该路的名次排列，不能靠
    "矬子里拔将军"式的相对排序被拉到高位冒充真实匹配。这是
    RETRIEVAL_QUALITY_OPTIMIZATION.md 问题三的核心修复：min-max 归一化
    只用于展示（見 `_minmax_normalize`），不用于判断"这一路到底有没有信号"。
    """
    ranked = sorted((part_id for part_id, score in scores.items() if score > 0), key=lambda part_id: -scores[part_id])
    return {part_id: rank for rank, part_id in enumerate(ranked, start=1)}


def _rrf_contribution(rank: int | None) -> float:
    return 1.0 / (_RRF_K + rank) if rank is not None else 0.0


def _minmax_normalize(scores: dict[str, float]) -> dict[str, float]:
    """仅用于展示层的相对强弱归一化，不用于判断有无信号（见上）。"""
    values = list(scores.values())
    minimum, maximum = min(values, default=0.0), max(values, default=0.0)
    span = maximum - minimum
    return {key: ((value - minimum) / span if span else 0.0) for key, value in scores.items()}


# BM25 索引缓存：键 = (目录 mtime, 候选集 part_id 元组)。2026-08-25 之前每次查询
# 都用 BM25Plus(corpus) 现建索引——508~915 条时建索引成本淹没在其它耗时里
# 不明显，导入到 3091 条后单次查询实测 12~16 秒，绝大部分时间花在重复对
# 全量候选分词、重算 IDF 上，而不是真正的排名计算。同一个候选集合（最常见
# 的是全量目录）在同一个目录版本下，索引内容与查询无关，值得跨查询复用；
# 目录一旦重建（mtime 变化）旧索引自动失效，不会读到过期语料。
import threading as _threading

_BM25_INDEX_CACHE_MAXSIZE = 8
_BM25_INDEX_LOCK = _threading.Lock()
_bm25_index_cache: dict[tuple[int, tuple[str, ...]], Any] = {}


def _bm25_index_for(records: list[dict[str, Any]]) -> Any:
    from rank_bm25 import BM25Plus

    catalog_mtime_ns = CAD_CATALOG_PATH.stat().st_mtime_ns if CAD_CATALOG_PATH.is_file() else 0
    key = (catalog_mtime_ns, tuple(str(record["part_id"]) for record in records))
    with _BM25_INDEX_LOCK:
        cached = _bm25_index_cache.get(key)
        if cached is not None:
            return cached
    corpus = [tokenize(enriched_text(record)) for record in records]
    index = BM25Plus(corpus)
    with _BM25_INDEX_LOCK:
        if len(_bm25_index_cache) >= _BM25_INDEX_CACHE_MAXSIZE:
            _bm25_index_cache.pop(next(iter(_bm25_index_cache)))
        _bm25_index_cache[key] = index
    return index


def _bm25_raw_scores(query: str, records: list[dict[str, Any]]) -> dict[str, float]:
    """真实 BM25Plus 原始分数（未归一化）。

    当工程师使用精确术语时，词法 BM25 为语义向量提供补充。原始分数就是 0
    时代表这条记录与查询没有任何词面重合——这是"库里没有"该被诚实表达的
    信号；min-max 归一化会把哪怕最不相关的候选也拉到 0~1 区间，因此只能
    拿归一化结果做展示用的相对强弱（`_minmax_normalize`），不能拿它判断
    有没有信号。
    """
    try:
        index = _bm25_index_for(records)
        values = [float(value) for value in index.get_scores(tokenize(query))]
        return {record["part_id"]: value for record, value in zip(records, values)}
    except (ImportError, ValueError, ZeroDivisionError, TypeError):
        # 已枚举：rank_bm25 未安装、语料为空或分词结果非法。
        # 此前是完全静默的降级：BM25 失效后改用类别相似度顶替词法分，
        # 排序质量明显下降却不留任何痕迹。必须记录。
        logger.exception("BM25 词法排序不可用，已降级为类别相似度", extra={"record_count": len(records)})
        query_tokens = frozenset(tokenize(query))
        return {record["part_id"]: _family_score(query_tokens, engineering_profile(record)) for record in records}


def hybrid_retrieve(query: str, top_k: int = 5, candidates: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """字面（BM25）+ 意思（向量语义）+ 常识（族先验）三路证据，一次 RRF 融合出最终排序。

    **2026-08-24 重构**，替代此前"LangChain EnsembleRetriever 内部先融合
    BM25+语义，外层又对 BM25 单独重复加权一次"的嵌套实现（诊断与证据见
    ``RETRIEVAL_QUALITY_OPTIMIZATION.md`` 问题一/二/三，独立黄金集复测
    数字见该文档第 3 节）：

    - 三路各自基于**全语料**分数算名次，不再有"BM25Retriever 默认只取
      前 4 名、第 5 名之后融合分直接归零"的隐藏截断；
    - lexical 只在这一次 RRF 里出现一次，不再被外层重复加权；
    - 分数 <=0 的记录不参与该路名次排列（`_rank_positive_scores`），
      "库里确实没有能匹配的"不会被 min-max 拉到高位冒充真实命中。

    **降级路径的变化，必须在这里说明，不是静默改变**：此前"LangChain
    EnsembleRetriever 不可用 → 独立加权混排"这条独立降级分支随本次重构
    一并取消——不是少做了一层保护，是它要应对的那个中间组件（嵌套的
    EnsembleRetriever）已经不存在了。真正的两条降级路径原样保留：
    向量检索失败仍走下面这段既有的 try/except（退化为 BM25+图谱）；
    BM25 失败仍走 `_bm25_raw_scores` 内部既有的 try/except（退化为
    族相似度）。
    """
    records = candidates or load_cad_catalog()
    weights = get_retrieval_params().hybrid
    ensemble_weights = get_retrieval_params().ensemble
    vector_scores: dict[str, float] = {}
    retrieval_warnings: list[str] = []
    try:
        from machining_unified.retrieval.cad_rag import get_vector_store

        for document, distance in get_vector_store().similarity_search_with_score(query, k=max(top_k * 5, len(records))):
            vector_scores[document.metadata.get("part_id", "")] = max(0.0, min(1.0, 1.0 - float(distance)))
    except (ChromaError, OSError, ValueError, RuntimeError) as error:
        # 与企业证据库同一组失败模式：库缺失、文件损坏或被占用、Chroma 内部错误。
        logger.exception("CAD 向量检索不可用，已降级为 BM25 与知识规则", extra={"record_count": len(records)})
        retrieval_warnings.append(f"向量检索不可用，已降级为 BM25 与知识规则：{error}")

    bm25_raw = _bm25_raw_scores(query, records)
    bm25_display = _minmax_normalize(bm25_raw)
    # "graph" 是历史误称：knowledge/engineering.build_knowledge_graph 的图谱边
    # 从未参与这里的打分，真正算出这个分数的是 _family_score 的词袋重合——
    # 2026-08-24 P2-a 改名为 family_prior 以诚实反映它的真实来源
    # （RETRIEVAL_QUALITY_OPTIMIZATION.md 问题四）。
    query_tokens = frozenset(tokenize(query))
    family_prior_raw = {str(record["part_id"]): _family_score(query_tokens, engineering_profile(record)) for record in records}

    lexical_ranks = _rank_positive_scores(bm25_raw)
    semantic_ranks = _rank_positive_scores(vector_scores)
    family_prior_ranks = _rank_positive_scores(family_prior_raw)

    results = []
    for record in records:
        part_id = str(record["part_id"])
        profile = engineering_profile(record)
        vector = vector_scores.get(part_id, 0.0)
        lexical = bm25_display.get(part_id, 0.0)
        family_prior = family_prior_raw.get(part_id, 0.0)

        lexical_rrf = _rrf_contribution(lexical_ranks.get(part_id))
        semantic_rrf = _rrf_contribution(semantic_ranks.get(part_id))
        family_prior_rrf = _rrf_contribution(family_prior_ranks.get(part_id))
        # ensemble_score 现在是"词法+语义"两路单独融合出的分数（沿用
        # ensemble 配置节的 lexical/semantic 权重），只作展示/诊断用途，
        # 不再反向参与外层 score 计算——避免重演问题一那种"内层已经融合
        # 过、外层又拿它加一次"的重复计入。
        ensemble = (ensemble_weights.lexical * lexical_rrf + ensemble_weights.semantic * semantic_rrf) * _RRF_SCORE_NORMALIZER
        score = (
            weights.lexical * lexical_rrf + weights.semantic * semantic_rrf + weights.family_prior * family_prior_rrf
        ) * _RRF_SCORE_NORMALIZER

        evidence = []
        if vector:
            evidence.append("Chroma 向量")
        if lexical_ranks.get(part_id) is not None:
            evidence.append("BM25 工程文本")
        if ensemble:
            evidence.append("词法+语义融合（RRF）")
        if family_prior:
            evidence.append("族先验（类别/功能词重合）")
        results.append({"record": record, "profile": profile, "score": round(score, 4), "vector_score": round(vector, 4), "lexical_score": round(lexical, 4), "ensemble_score": round(ensemble, 4), "family_prior": round(family_prior, 4), "evidence": evidence or ["无有效证据"], "retrieval_warning": "\n".join(retrieval_warnings) or None})
    return sorted(results, key=lambda item: item["score"], reverse=True)[:top_k]


# 目录里的图号有两种形态：符合企业规范"字母数字-三段数字"（DTXT806-300-012
# 风格，PART_ID_PATTERN 能解析、还能处理 BOM 三位前缀/版本字母后缀的归一化），
# 以及供应商/外购件常见的自由格式（XC3-KJ-555、110021025401-J-CRB06-D65-NM 之类）。
# 实测全库 508 条里有 147 条（29%）是后者——PART_ID_PATTERN 硬性要求第二段
# 恰好三个字符，"KJ"只有两个字符就会被拒绝。纯用正则会让近三成零件永远进不了
# 置顶通道，且这些恰恰是本次新导入拆解件里最需要精确定位的外购标准件。
#
# 因此改成"以目录为权威词典"：正则解析得出图号的记录走归一化匹配（第一分支）；
# 正则解析不出图号的记录，退化为对零件自身名的大小写不敏感、词边界安全的
# 精确子串匹配（第二分支）。子串匹配设最短长度门槛，排除 "A"/"B"/"C"/"D"/
# "零件1"/"零件2"这类没有真实图号、只是占位标签的记录——它们是通用短词，
# 无边界约束地做子串匹配几乎必然误命中任意包含同一字母/词组的查询，
# 而且这些记录本来就该交给语义/BM25 去找，不属于"精确图号"这条通道要解决的问题。
_MIN_FALLBACK_NAME_LENGTH = 6


@lru_cache(maxsize=4096)
def _token_boundary_pattern(token: str) -> re.Pattern[str]:
    """按 token 缓存编译好的正则。token 只取决于目录里零件的自身名，跟查询
    文本无关，也跟目录版本无关（同一个字符串永远编译出同一个模式）——
    2026-08-25 从 `_contains_as_token` 里拆出来直接缓存，因为 `_identifier_matches`
    对全库每条记录都可能调用一次这个匹配，之前每次查询都重新编译全部
    "自身名不是标准图号格式"的记录（3091 条目录下实测约 1334 条），
    cProfile 显示单次查询里这一处编译开销就有 1.7 秒，且这部分工作在
    不同查询之间是完全重复的。
    """
    pattern = re.escape(token)
    return re.compile(rf"(?<![0-9A-Za-z]){pattern}(?![0-9A-Za-z])", re.IGNORECASE)


def _contains_as_token(text: str, token: str) -> bool:
    """大小写不敏感的精确子串匹配，且不允许 token 是更长字母数字串的一部分。

    用于图号快速通道里"自身名不符合标准图号格式"的兜底匹配——避免
    "XC1-KJ" 之类短名字被 "XC1-KJXYZ" 这种更长的无关串误命中。
    连字符不在 ``[0-9A-Za-z]`` 内，天然构成边界，不需要特殊处理。
    """
    return _token_boundary_pattern(token).search(text) is not None


def _identifier_matches(query: str, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """在目录里查找与查询文本中图号精确/归一化匹配，或自由格式名称精确匹配的记录。

    与 ``knowledge/part_ids.py`` 的写入期规则共用同一套解析；查询侧的这个用法
    参照的是已移除的企业问答 ``identifier_match``（见 CLAUDE.md 第 11 节）——
    图号是确定性身份标识，精确命中理应优先于任何语义/统计分数，
    这条保证之前只在企业问答那一侧存在，模型检索侧从未有过。
    """
    requested = extract_part_ids(query)
    matches: list[dict[str, Any]] = []
    for record in records:
        # part_id 里的 "@装配号" 后缀只是同名不同几何时用于去重的消歧后缀
        # （scripts/decompose_assembly_step.py 的 unique_part_id），不是零件
        # 身份的一部分。整串喂给 extract_part_ids 会把装配号一起当成这个
        # 零件的"另一个图号"，导致同一批消歧记录互相串号命中——
        # 实测 IMU180-222-019@IMU180-22B-000 会因此被 IMU180-22B-000
        # 这个纯装配号查询错误命中，还会连带命中同批次的
        # IMU180-222-021@IMU180-22B-000。
        own_name = str(record.get("part_id", "")).split("@", 1)[0]
        if not own_name:
            continue
        own_identifiers = extract_part_ids(own_name)
        if own_identifiers:
            if requested and own_identifiers & requested:
                matches.append(record)
            continue
        # own_name 不符合标准图号格式：查询侧也不可能靠 extract_part_ids
        # 抽出同一个 token 来比较（同一套正则，同样解析不出来），
        # 只能直接拿自身名去查询文本里做子串匹配。
        if len(own_name) >= _MIN_FALLBACK_NAME_LENGTH and _contains_as_token(query, own_name):
            matches.append(record)
    return matches


def _pin_identifier_hits(
    ranked: list[dict[str, Any]], identifier_ids: set[str], top_k: int
) -> list[dict[str, Any]]:
    """把精确图号命中的条目移到最前，真实分数不变，只调整排序位置。

    多个图号命中互相排序时，不能沿用 ``hybrid_retrieve`` 的混合分——那个分数
    里含语义（BGE）分量，而 BGE 在本库上已实测没有排序能力（见 CLAUDE.md 第 11 节
    "裸 BGE 分数在本库上没有排序能力"）。2026-08-24 RRF 重构后语义分量偶然命中
    某个候选（其余候选因不在向量检索 top-k 内而语义分为 0）会让它在混合分上
    压过真正的精确/更完整匹配——实测查询 "XC11-KJ-N-585" 时，恰好带有语义分的
    "XC11-KJ@IMUC60-110-000"（其自身图号只是 "XC11-KJ"）排到了完整匹配
    "XC11-KJ-N-585" 前面。图号命中之间比的是"谁匹配得更完整/更具体"，
    与语义相关度无关，因此按自身图号长度降序排序——更长的图号是更精确的匹配
    （"XC11-KJ-N-585" 天然包含 "XC11-KJ" 作为子串，但不代表二者同样精确）。
    长度相同时保留 hybrid_retrieve 的原始分数顺序作为次级排序。
    """

    if not identifier_ids:
        return ranked[:top_k]
    pinned = [item for item in ranked if str(item["record"]["part_id"]) in identifier_ids]
    remaining = [item for item in ranked if str(item["record"]["part_id"]) not in identifier_ids]
    pinned.sort(key=lambda item: len(str(item["record"]["part_id"]).split("@", 1)[0]), reverse=True)
    return (pinned + remaining)[:top_k]


def hierarchical_retrieve(query: str, top_k: int = 3) -> tuple[list[dict[str, Any]], list[str]]:
    # 仅在有证据时先路由到可能类别，再排序具体零件；随后加入全库回填，
    # 以降低路由不准确时的召回损失。
    """Two-stage RAG: route engineering intent to families, then retrieve individual parts."""
    records = load_cad_catalog()

    # 图号快速通道：查询里含可识别图号时，目录里精确/归一化匹配的记录
    # 必须无条件排在最前。它们仍然进入 hybrid_retrieve 参与真实打分——
    # 置顶只调整排序位置，不编造一个虚假的满分去冒充计算出的分数
    # （那正是"不用一种证据的数值冒充另一种证据的排序"这条项目原则要禁止的）。
    identifier_records = _identifier_matches(query, records)
    identifier_ids = {str(record["part_id"]) for record in identifier_records}

    families = route_engineering_intent(query, records)
    query_tokens = frozenset(tokenize(query))
    scores = [_family_score(query_tokens, engineering_profile(record)) for record in records]
    if not scores or max(scores) <= 0:
        scoped = records
        reported_families: list[str] = []
    else:
        scoped = [record for record in records if part_family(record) in families]
        backfill = hybrid_retrieve(query, top_k=max(2, top_k // 2), candidates=records)
        existing = {record["part_id"] for record in scoped}
        for item in backfill:
            if item["record"]["part_id"] not in existing:
                scoped.append(item["record"])
                existing.add(item["record"]["part_id"])
        reported_families = families

    if not identifier_ids:
        return hybrid_retrieve(query, top_k=top_k, candidates=scoped), reported_families

    # 精确命中的记录必须进入候选集参与真实打分，即使路由或回填都没选中它们；
    # top_k 取候选总数以确保它们不会先被 hybrid_retrieve 自己的截断挡在结果外。
    existing = {str(record["part_id"]) for record in scoped}
    for record in identifier_records:
        if str(record["part_id"]) not in existing:
            scoped.append(record)
            existing.add(str(record["part_id"]))
    ranked = hybrid_retrieve(query, top_k=len(scoped), candidates=scoped)
    return _pin_identifier_hits(ranked, identifier_ids, top_k), reported_families


