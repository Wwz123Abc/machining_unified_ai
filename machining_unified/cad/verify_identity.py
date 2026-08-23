"""L1 归一化几何验证（工业化计划 I2）：击杀 L0 指纹碰撞里的假阳性。

L0（``cad/retrieval.retrieve_identical_cad``）只用离散标量指纹（实体/面/边/
顶点数、体积、圆柱半径集合、包围盒比例）判定"候选身份"——这些是摘要统计
量，维度少，理论上两个不同形状可以恰好在这几个维度上都相等。L1 换一种
更贴近形状本身的比较：把两个零件的三角网格分别归一化（去掉平移、缩放、
主轴方向/镜像这几个自由度），再算对齐后的双向最近邻距离（Chamfer 距离）。
距离足够小才判定"验证通过（identity 高置信）"，否则降级为 similarity，
交还给现有的加权相似度分支去打真实分数（不是被丢弃，只是不再冒充"身份"）。

复用 ``cad/visual.py`` 已有的三角网格三级缓存（``_mesh_triangles``），
不重新实现一遍网格读取/缓存逻辑。

**诚实边界（2026-08-19 用真实数据验证到，必须写清楚）**：归一化网格比较
是纯几何方法，只能回答"这两个形状像不像"，回答不了"这是不是同一个物理
零件"。曾被视为已知假阳性案例的 `自制4-0-66m-...` / `拖链模拟2` 实测：
两个 STEP 文件在局部坐标系下的包围盒/面数/体积/半径完全相同、归一化
Chamfer 距离**比两组已确认真孪生更小**（约 0.0058，对照真孪生的
0.023~0.037，以及随机抽样"确定不相关"零件对的 0.12~0.44——三档数字
有清晰分离，不是测量噪声）。这说明这个案例不是"指纹恰好碰撞的两个不同
形状"，而是**同一个占位/模拟几何体被复制到两个不同装配位置，代表两个
不同的概念角色**（"自制"/"模拟"这类命名本身就在暗示这是非关键的占位
替代几何，不是要求精确复现的真实采购/加工件）。任何纯几何比较（无论
L0 还是 L1）都无法把它和真孪生区分开，因为它们在几何上确实（近乎）相同；
要区分需要图号/文件名语义这类命名线索，那已经超出"几何验证"的定义，
本模块不做——把命名启发式掺进几何验证的结论里会破坏"证据分层"原则，
两种证据的可信度和失效模式完全不同，混在一份"验证通过/未通过"里，
用户就分不清这个结论到底基于什么。**该案例已于 2026-08-19 由用户裁决
改标为 true_twin**（按"找一样的"需求，几何一致即视为同一；语义角色
区分交给图号/命名线索，不进几何身份判定）——本模块的职责边界不变，
仍只做纯几何验证。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from machining_unified.cad.visual import _mesh_triangles

# 阈值来自真实数据标定（2026-08-19）：已确认真孪生对的归一化 Chamfer 距离
# 落在 0.023~0.037；随机抽样、几何明显不相关的零件对落在 0.12~0.44；
# 两档之间有约 3~5 倍的清晰间隔。取两档中点附近、偏向宽松（防止真孪生因
# 网格采样噪声被误判未通过）的 0.05，不是拍脑袋数字。改这个值必须重新
# 用真实数据标定，不能凭直觉调。
VERIFICATION_THRESHOLD = 0.05

# 归一化后的点云采样上限：网格三角面数量到几千的量级，全量两两计算最近邻
# 是 O(n*m)，采样能把单次验证控制在 <1s（验收要求），同时保留形状统计特征。
_SAMPLE_SIZE = 800
_RNG_SEED = 20260819


@dataclass(frozen=True)
class IdentityVerification:
    verified: bool
    chamfer_distance: float
    threshold: float


def _normalize_point_cloud(triangles: np.ndarray) -> np.ndarray:
    """去掉平移、缩放、主轴朝向这三个自由度，只留下形状本身可比较的部分。

    质心归零 + RMS 半径归一（比"除以最大尺寸"更抗离群点）+ PCA 主轴对齐
    （特征值降序排列，让两个形状的对应主轴排在同一列）。PCA 本身解不出
    符号（每根轴正负方向不确定），符号消歧交给调用方枚举 8 种组合取最优，
    这里只做归一化本身。
    """

    points = triangles.reshape(-1, 3)
    centroid = points.mean(axis=0)
    centered = points - centroid
    rms = float(np.sqrt((centered**2).sum(axis=1).mean()))
    if rms <= 0:
        return centered
    scaled = centered / rms
    covariance = np.cov(scaled.T)
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    order = np.argsort(eigenvalues)[::-1]
    return scaled @ eigenvectors[:, order]


def _nearest_neighbor_distances(source: np.ndarray, target: np.ndarray) -> np.ndarray:
    """对 source 里每个点，返回它到 target 最近点的欧氏距离（纯 numpy 实现）。

    这台环境的目录规模下点云采样后不超过几百到一千个点，O(n*m) 的暴力
    广播距离矩阵足够快（实测 <0.4s/对，含 8 次符号枚举），不必为此引入
    scipy 作为新的显式依赖。
    """

    diff = source[:, None, :] - target[None, :, :]
    return np.sqrt((diff**2).sum(axis=2)).min(axis=1)


def _chamfer_distance(a: np.ndarray, b: np.ndarray, rng: np.random.Generator) -> float:
    if len(a) > _SAMPLE_SIZE:
        a = a[rng.choice(len(a), _SAMPLE_SIZE, replace=False)]
    if len(b) > _SAMPLE_SIZE:
        b = b[rng.choice(len(b), _SAMPLE_SIZE, replace=False)]
    forward = _nearest_neighbor_distances(a, b)
    backward = _nearest_neighbor_distances(b, a)
    return float((forward.mean() + backward.mean()) / 2)


def _best_aligned_chamfer_distance(triangles_a: np.ndarray, triangles_b: np.ndarray) -> float:
    """PCA 对齐后仍有 8 种符号组合（每根主轴独立正负），取距离最小的一种。

    对同一个形状的两份网格，正确的符号组合应该让距离显著小于其它 7 种
    错误组合；枚举全部 8 种取最优，等价于"允许各主轴独立镜像"，比只允许
    整体旋转更宽松，但对识别"是不是同一个形状"这个目的已经足够，且实现
    简单、可预测，不需要引入完整的 ICP 迭代配准。
    """

    normalized_a = _normalize_point_cloud(triangles_a)
    normalized_b = _normalize_point_cloud(triangles_b)
    rng = np.random.default_rng(_RNG_SEED)
    best_distance: float | None = None
    for sign_x in (1, -1):
        for sign_y in (1, -1):
            for sign_z in (1, -1):
                flipped = normalized_a * np.array([sign_x, sign_y, sign_z])
                distance = _chamfer_distance(flipped, normalized_b, rng)
                if best_distance is None or distance < best_distance:
                    best_distance = distance
    assert best_distance is not None  # 循环至少跑一次，不会是 None
    return best_distance


def verify_identity(
    record_a: dict, record_b: dict, threshold: float = VERIFICATION_THRESHOLD
) -> IdentityVerification:
    """对一对已经通过 L0 指纹过滤的候选做归一化几何验证。

    ``record_a``/``record_b`` 是目录记录（或查询记录），只需要 ``source_file``
    字段——三角网格通过 ``cad/visual._mesh_triangles`` 读取，命中磁盘缓存时
    很快，未命中时会触发一次真实 OCCT 网格化（与图片检索同一套缓存，
    不是本模块新增的开销）。
    """

    from machining_unified.config.paths import PROJECT_ROOT

    source_a = PROJECT_ROOT / str(record_a.get("source_file", ""))
    source_b = PROJECT_ROOT / str(record_b.get("source_file", ""))
    triangles_a = _mesh_triangles(str(source_a.resolve()))
    triangles_b = _mesh_triangles(str(source_b.resolve()))
    distance = _best_aligned_chamfer_distance(triangles_a, triangles_b)
    return IdentityVerification(verified=distance <= threshold, chamfer_distance=round(distance, 6), threshold=threshold)


__all__ = ["IdentityVerification", "VERIFICATION_THRESHOLD", "verify_identity"]
