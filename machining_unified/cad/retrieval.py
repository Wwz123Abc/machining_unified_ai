"""CAD 特征相似检索、解释和跨模态冲突检测。"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from machining_unified.config.paths import CAD_CATALOG_PATH
from machining_unified.config.retrieval_params import get_retrieval_params

logger = logging.getLogger(__name__)

# 本模块是可解释、以几何为先的“以模型搜模型”分支。
# 它不依赖 Chroma，因此向量索引故障不会影响结构相似检索。


@lru_cache(maxsize=4)
def _load_cad_catalog(path_text: str, modified_ns: int) -> list[dict[str, Any]]:
    # modified_ns 是缓存键的一部分：JSON 目录重建后，运行中的 Streamlit
    # 无需手动重启即可读取新数据。
    path = Path(path_text)
    del modified_ns
    return json.loads(path.read_text(encoding="utf-8"))


def load_cad_catalog() -> list[dict[str, Any]]:
    path = CAD_CATALOG_PATH
    if not path.exists():
        return []
    return _load_cad_catalog(str(path), path.stat().st_mtime_ns)


def _dimension_vector(record: dict[str, Any]) -> list[float]:
    bbox = record.get("features", {}).get("bounding_box") or {}
    return [float(bbox.get(key) or 0) for key in ("length_x_mm", "length_y_mm", "length_z_mm")]


def _dimension_similarity(left: list[float], right: list[float]) -> float:
    # 先排序三个外包尺寸，使模型朝向不影响形状比例；本项刻意忽略绝对尺度。
    if not left or not right or not all(left) or not all(right):
        return 0.0
    left = sorted(left)
    right = sorted(right)
    ratios = [min(a, b) / max(a, b) for a, b in zip(left, right)]
    return sum(ratios) / len(ratios)


def _size_proximity(left: list[float], right: list[float], mode: str) -> float | None:
    """绝对尺寸邻近度，与 ``_dimension_similarity`` 互补。

    前者只看三边排序后的**比例**（刻意忽略尺度），本函数看**实际大小**。
    两个几何相似但一个 20 mm 一个 2000 mm 的零件，在前者眼里完全一样，
    在这里则相差两个数量级——"找同尺寸替换件"要的正是后一种判据。
    """

    if not left or not right or not all(left) or not all(right):
        return None
    if mode == "volume_ratio":
        first = left[0] * left[1] * left[2]
        second = right[0] * right[1] * right[2]
    else:  # max_edge_ratio，配置加载期已校验取值合法
        first, second = max(left), max(right)
    if first <= 0 or second <= 0:
        return None
    return min(first, second) / max(first, second)


def _candidate_similarity(left: list[str], right: list[str]) -> float:
    common = set(left) & set(right)
    return min(1.0, len(common) / max(1, min(len(left), len(right))))


def score_cad_similarity(query: dict[str, Any], candidate: dict[str, Any]) -> tuple[float, list[str]]:
    """返回 0～1 的可解释相似度；缺失属性不猜测，只参与已知字段的动态归一化。"""

    q_features = query.get("features", {})
    c_features = candidate.get("features", {})
    reasons: list[str] = []
    score = 0.0
    weight_total = 0.0

    def add_match(label: str, weight: float, matched: bool, comparable: bool = True) -> None:
        nonlocal score, weight_total
        # 未知字段不计入分母，不视为不匹配；后续导入工程图后可增加信号，
        # 又不会因当前数据缺失而错误降低分数。
        if not comparable:
            return
        weight_total += weight
        if matched:
            score += weight
            reasons.append(label)

    weights = get_retrieval_params().geometry_similarity

    q_type = query.get("part_family") or query.get("features", {}).get("geometry_semantics", {}).get("family")
    c_type = candidate.get("part_family") or candidate.get("features", {}).get("geometry_semantics", {}).get("family")
    add_match("零件类型候选一致", weights.part_family, bool(q_type and c_type and q_type == c_type), bool(q_type and c_type))

    query_dimensions = _dimension_vector(query)
    candidate_dimensions = _dimension_vector(candidate)
    dimensions = _dimension_similarity(query_dimensions, candidate_dimensions)
    weight_total += weights.dimensions
    score += weights.dimensions * dimensions
    if dimensions >= 0.7:
        reasons.append(f"外包络尺寸比例相近（{dimensions:.2f}）")

    # 绝对尺寸是**追加项**，默认关闭。上面的 dimensions 项本就是尺度无关的，
    # 因此关闭时打分与历史完全一致；开启后才引入"多大"这个维度。
    size_proximity = get_retrieval_params().size_proximity
    if size_proximity.enabled:
        proximity = _size_proximity(query_dimensions, candidate_dimensions, size_proximity.mode)
        if proximity is not None:
            weight_total += size_proximity.weight
            score += size_proximity.weight * proximity
            if proximity >= 0.7:
                reasons.append(f"绝对尺寸接近（{proximity:.2f}，{size_proximity.mode}）")

    q_surfaces = q_features.get("surface_types", {})
    c_surfaces = c_features.get("surface_types", {})
    if q_surfaces.get("cylinder", 0) and c_surfaces.get("cylinder", 0):
        add_match("均包含圆柱面", weights.cylinder_present, True)
    if q_surfaces.get("plane", 0) and c_surfaces.get("plane", 0):
        add_match("均包含平面/端面", weights.plane_present, True)

    candidate_similarity = _candidate_similarity(
        q_features.get("machining_feature_candidates", []),
        c_features.get("machining_feature_candidates", []),
    )
    weight_total += weights.machining_candidates
    score += weights.machining_candidates * candidate_similarity
    if candidate_similarity:
        reasons.append("加工特征候选有交集")

    q_design = query.get("design_metadata", {})
    c_design = candidate.get("design_metadata", {})
    # 这些权重仅在企业工程图或 BOM 提供元数据后才会生效；显式保留它们，
    # 可防止系统虚构不存在的设计事实。权重值来自外置配置，字段名与配置项同名。
    comparable_fields = {
        "material": ("材料一致", weights.material),
        "surface_treatment": ("表面处理一致", weights.surface_treatment),
        "roughness_ra": ("粗糙度要求一致", weights.roughness_ra),
        "precision_requirement": ("尺寸公差/精度一致", weights.precision_requirement),
        "heat_treatment": ("热处理要求一致", weights.heat_treatment),
        "hole_types": ("孔类型一致", weights.hole_types),
        "keyways": ("键槽特征一致", weights.keyways),
        "threads": ("螺纹特征一致", weights.threads),
        "chamfers": ("倒角特征一致", weights.chamfers),
        "fillets": ("圆角特征一致", weights.fillets),
        "assembly_relations": ("装配关系一致", weights.assembly_relations),
    }
    for field, (label, weight) in comparable_fields.items():
        left, right = q_design.get(field), c_design.get(field)
        if left in (None, [], "") or right in (None, [], ""):
            continue
        matched = set(left) == set(right) if isinstance(left, list) else left == right
        add_match(label, weight, matched)

    if weight_total == 0:
        return 0.0, ["没有可比较的已确认字段"]
    return round(min(1.0, score / weight_total), 4), reasons


# 强指纹身份过滤（工业化计划 I1）：候选须同时满足这些字段"全等"才算
# "几何一致（identity）"，而不是"加权相似（similarity）"——两者语义不同，
# 不能用同一套打分混排（"证据分层"是本项目的既有原则）。容差用取整实现
# （而不是独立定义 epsilon 常量），是因为这套取整口径就是 2026-08-19
# 实测出"全库指纹冲突 27 组 / 62 件"这个基线的口径本身——用不同的容差
# 会算出不同的组数，指纹定义和验收基线必须是同一套数字，不能各用各的。
_RADIUS_ROUND_DECIMALS = 2
_VOLUME_ROUND_DECIMALS = 1
_BBOX_ROUND_DECIMALS = 2


def compute_fingerprint(record: dict[str, Any]) -> tuple[Any, ...] | None:
    """计算强指纹身份键：族 + 实体/面/边/顶点数 + 圆柱半径集合 + 体积 + 包围盒比例。

    任一关键字段缺失（常见于低置信度的文本降级解析记录）时返回 ``None``，
    调用方必须把 ``None`` 当作"无法参与身份比较"处理，绝不能让缺失字段
    互相当成"都是 None 所以相等"而误判成同一个零件。
    """

    features = record.get("features", {})
    bbox = features.get("bounding_box") or {}
    dims = [bbox.get("length_x_mm"), bbox.get("length_y_mm"), bbox.get("length_z_mm")]
    if any(value is None for value in dims):
        return None
    solid_count = features.get("solid_count")
    face_count = features.get("face_count")
    edge_count = features.get("edge_count")
    vertex_count = features.get("vertex_count")
    volume = features.get("volume_mm3")
    part_family = record.get("part_family")
    if None in (solid_count, face_count, edge_count, vertex_count, volume, part_family):
        return None
    radii = tuple(sorted(round(float(r), _RADIUS_ROUND_DECIMALS) for r in features.get("cylindrical_radii_mm") or []))
    sorted_dims = tuple(round(float(d), _BBOX_ROUND_DECIMALS) for d in sorted(dims))
    return (
        part_family,
        int(solid_count),
        int(face_count),
        int(edge_count),
        int(vertex_count),
        radii,
        round(float(volume), _VOLUME_ROUND_DECIMALS),
        sorted_dims,
    )


def retrieve_identical_cad(query: dict[str, Any], top_k: int = 20) -> list[dict[str, Any]]:
    """强指纹身份检索（工业化计划 I1 的 L0 层）：找"指纹全等"的候选。

    只是候选身份，不是身份证明——指纹全等的候选里既有真孪生（同一物理
    零件在不同资料里以不同图号出现），也有真不同的零件恰好撞上同一组
    可测量维度（已实测 27 组冲突里就混着这两种）。L1 归一化几何验证
    （I2）负责在这份候选之上做进一步击杀假阳性；本函数只负责"L0 候选"
    这一层，不代替 L1 做判断。

    与 ``retrieve_similar_cad`` 是两套独立的分区（"几何一致 identity" vs
    "加权相似 similarity"），不合并排序、不共用分数语义——一致要么是
    1.0（指纹全等），要么不在这个列表里，没有中间态。
    """

    query_fingerprint = compute_fingerprint(query)
    if query_fingerprint is None:
        return []
    query_part_id = query.get("part_id")
    results: list[dict[str, Any]] = []
    for candidate in load_cad_catalog():
        if candidate.get("part_id") == query_part_id:
            continue
        if compute_fingerprint(candidate) != query_fingerprint:
            continue
        results.append(
            {
                "part_id": candidate.get("part_id"),
                "model_group_id": candidate.get("model_group_id", candidate.get("part_id")),
                "model_group_type": candidate.get("model_group_type", "单模型"),
                "component_count": candidate.get("group_component_count", 1),
                "file_name": candidate.get("file_name"),
                "source_file": candidate.get("source_file"),
                "score": 1.0,
                "reasons": ["指纹全等：族 / 实体数 / 面数 / 边数 / 顶点数 / 圆柱半径集合 / 体积 / 包围盒比例"],
                "search_text": candidate.get("search_text", ""),
                "volume_mm3": candidate.get("features", {}).get("volume_mm3"),
                "updated_at": candidate.get("updated_at"),
            }
        )
    return results[:top_k]


def retrieve_verified_identical_cad(query: dict[str, Any], top_k: int = 20) -> list[dict[str, Any]]:
    """L0 + L1 合并入口（工业化计划 I2）：指纹全等的候选里，只保留通过
    归一化几何验证的那些。

    单独成一个函数，而不是让每个调用方各自拼一遍"先 L0 再挨个 L1 过滤"，
    是因为这个组合逻辑现在有两处真实调用方（``services/model_search.py``
    的 ``search_by_step``、``services/identity_eval.py`` 的黄金集回放）——
    两处必须用同一套"L0 之后再验证"的定义，不能各写一遍、以后改阈值时
    漏改一处。
    """

    from machining_unified.cad.verify_identity import verify_identity

    return [item for item in retrieve_identical_cad(query, top_k=top_k) if verify_identity(query, item).verified]


def retrieve_similar_cad(query: dict[str, Any], top_k: int = 5) -> list[dict[str, Any]]:
    """Return independent part-level results; group metadata is display context only."""

    results: list[dict[str, Any]] = []
    # 不按资料组去重：一个文件夹可能包含多个独立零件。
    # 资料组仅用于展示，不是检索结果的身份键。
    for candidate in load_cad_catalog():
        if candidate.get("part_id") == query.get("part_id"):
            continue
        score, reasons = score_cad_similarity(query, candidate)
        group_id = candidate.get("model_group_id", candidate.get("part_id"))
        result = {
                "part_id": candidate.get("part_id"),
                "model_group_id": group_id,
                "model_group_type": candidate.get("model_group_type", "单模型"),
                "component_count": candidate.get("group_component_count", 1),
                "file_name": candidate.get("file_name"),
                "source_file": candidate.get("source_file"),
                "score": score,
                "reasons": reasons,
                "search_text": candidate.get("search_text", ""),
                "volume_mm3": candidate.get("features", {}).get("volume_mm3"),
                "updated_at": candidate.get("updated_at"),
            }
        results.append(result)
    return sorted(results, key=lambda item: item["score"], reverse=True)[:top_k]


# 相似度分支的真实几何精排（用户反馈：0.96 分的"相似"结果与查询模型拓扑
# 完全不同——箱体壳体 vs 弯折钩状支架）。根因：本库 99.4% 零件没有材料/
# 工艺等设计属性，``score_cad_similarity`` 实际只剩 5 个信号在起作用
# （族标签、包络比例、有无圆柱面/平面、加工特征候选交集），全是粗糙的
# 存在性/比例判断，不比较真实拓扑，两个形状完全不同的零件只要凑巧共享
# 这几项就能打到 0.96。用 I2 已验证的归一化 Chamfer 距离重排，"相似"
# 才是真的比较形状，不是比较几个弱特征是否都命中。
#
# 全库直接算 Chamfer 太贵（每对约 0.3~0.4s，508 条要几分钟），因此两阶段：
# 先用 ``score_cad_similarity`` 粗召回一个足够宽的候选池，再只对池内候选
# 算真实几何距离重排——粗特征负责"捞得到"，真实距离负责"排得准"，与
# ``_rerank_semantic_by_geometry``（语义捞候选、几何分排序）同一个分工。
# 候选池大小设上限（不随 top_k 无限增长），避免用户把返回数量上限调到 8
# 时单次查询要算 60+ 对 Chamfer 距离。
SHAPE_RERANK_CANDIDATE_FACTOR = 8
SHAPE_RERANK_CANDIDATE_MIN = 20
SHAPE_RERANK_CANDIDATE_MAX = 40


def retrieve_similar_cad_by_shape(
    query: dict[str, Any],
    top_k: int = 5,
    exclude_part_ids: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """相似度分支：粗特征召回候选池 + 真实归一化几何距离精排。

    返回的每条候选 ``score`` 不再是 ``score_cad_similarity`` 的粗特征分，
    而是 ``max(0, 1 - 归一化 Chamfer 距离)``——真实形状越接近，分数越高，
    与既有 ``score`` 字段"越高越像"的含义保持一致，断崖截断等下游逻辑
    不需要改动。原始 Chamfer 距离本身写进 ``reasons`` 首项，供人工核实
    真实数值，不是只给一个转换后的分数让人猜含义。

    查询模型无法网格化（罕见但会发生，例如极端退化几何）或候选池为空时，
    退化为粗特征排序（不中断查询、不返回空结果），并记录日志说明原因。
    """

    from machining_unified.cad.verify_identity import _best_aligned_chamfer_distance
    from machining_unified.cad.visual import _mesh_triangles
    from machining_unified.config.paths import PROJECT_ROOT

    excluded = {str(pid) for pid in (exclude_part_ids or ())}
    pool_size = min(max(top_k * SHAPE_RERANK_CANDIDATE_FACTOR, SHAPE_RERANK_CANDIDATE_MIN), SHAPE_RERANK_CANDIDATE_MAX)
    coarse_candidates = [
        item
        for item in retrieve_similar_cad(query, top_k=pool_size + len(excluded))
        if str(item["part_id"]) not in excluded
    ][:pool_size]
    if not coarse_candidates:
        return []

    query_source = str(query.get("source_file") or "")
    query_triangles = None
    if query_source:
        try:
            query_triangles = _mesh_triangles(str((PROJECT_ROOT / query_source).resolve()))
        except Exception:
            logger.exception("查询模型网格化失败，相似度分支退回粗特征排序", extra={"source_file": query_source})
    if query_triangles is None:
        return coarse_candidates[:top_k]

    scored: list[tuple[float, dict[str, Any]]] = []
    for candidate in coarse_candidates:
        source = candidate.get("source_file")
        distance = float("inf")
        if source:
            try:
                candidate_triangles = _mesh_triangles(str((PROJECT_ROOT / str(source)).resolve()))
                distance = _best_aligned_chamfer_distance(query_triangles, candidate_triangles)
            except Exception:
                logger.exception("候选网格化/几何距离计算失败，按最远距离排到末位", extra={"part_id": candidate.get("part_id")})
        scored.append((distance, candidate))

    scored.sort(key=lambda pair: pair[0])
    ranked: list[dict[str, Any]] = []
    for distance, candidate in scored[:top_k]:
        candidate = dict(candidate)
        if distance == float("inf"):
            candidate["reasons"] = ["几何轮廓距离计算失败，本条按粗特征排序保留"] + list(candidate.get("reasons", []))
        else:
            candidate["score"] = round(max(0.0, 1.0 - distance), 4)
            candidate["reasons"] = [
                f"归一化几何轮廓距离 {distance:.4f}（真实网格 Chamfer 距离，越小越接近；"
                "库内已确认真孪生约 0.02~0.04，明显不同形状约 0.12 以上）"
            ] + list(candidate.get("reasons", []))
        ranked.append(candidate)
    return ranked


def detect_modality_conflicts(features: dict[str, Any], cad_record: dict[str, Any] | None) -> list[str]:
    """检测文字特征与 CAD 候选之间的明显冲突并交给人工确认。"""

    if not cad_record:
        return []
    conflicts: list[str] = []
    text_type = features.get("part_type")
    cad_type = cad_record.get("part_type_candidate") or ""
    if text_type and text_type not in cad_type:
        conflicts.append(f"文字识别为{text_type}，CAD 候选为{cad_type}。请确认零件类型。")
    if "薄壁" in features.get("special_features", []) and "薄壁" not in "、".join(
        cad_record.get("features", {}).get("machining_feature_candidates", [])
    ):
        conflicts.append("文字描述包含薄壁，但 CAD 特征未明确识别薄壁；请人工确认壁厚。")
    return conflicts
