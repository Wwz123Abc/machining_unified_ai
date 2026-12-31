"""Geometry-derived CAD previews and visual retrieval."""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from chromadb.errors import ChromaError
from PIL import Image, ImageDraw

from machining_unified.cad._native_lock import NATIVE_GEOMETRY_LOCK
from machining_unified.config.paths import PROJECT_ROOT, VISUAL_CACHE_DIR

logger = logging.getLogger(__name__)

# 全库渲染+CLIP编码在 508 条目录上是 30 秒级；先用统一库的粗召回把候选圈定
# 到这个规模，再只对候选做渲染与精排。目录规模不超过该值时跳过粗召回，
# 直接精排全量——一次 Chroma 往返换不来收益。
_COARSE_RECALL_THRESHOLD = 60

# cadquery-ocp（requirements.txt 中的项目依赖）提供 OCP 命名空间。
# cadquery-ocp 的 OCP 模块由二进制绑定动态导出，缺少 PyCharm 可读取的存根。
# noinspection PyUnresolvedReferences,PyPackageRequirements
from OCP.BRep import BRep_Tool
# noinspection PyUnresolvedReferences,PyPackageRequirements
from OCP.BRepMesh import BRepMesh_IncrementalMesh
# noinspection PyUnresolvedReferences,PyPackageRequirements
from OCP.IFSelect import IFSelect_RetDone
# noinspection PyUnresolvedReferences,PyPackageRequirements
from OCP.STEPControl import STEPControl_Reader
# noinspection PyUnresolvedReferences,PyPackageRequirements
from OCP.Standard import Standard_Failure
# noinspection PyUnresolvedReferences,PyPackageRequirements
from OCP.TopAbs import TopAbs_FACE
# noinspection PyUnresolvedReferences,PyPackageRequirements
from OCP.TopExp import TopExp_Explorer
# noinspection PyUnresolvedReferences,PyPackageRequirements
from OCP.TopLoc import TopLoc_Location
# noinspection PyUnresolvedReferences,PyPackageRequirements
from OCP.TopoDS import TopoDS


# 视觉检索比较渲染后的 STEP 几何，不比较类别图标或零件编号文字。
# 仅当网格渲染确实失败时，才使用紧凑的特征预览图降级。


def _fallback_preview(record: dict[str, Any], size: int) -> Image.Image:
    # 这是透明的降级路径：它展示已存尺寸和半径，但不能视作忠实的 3D 模型渲染。
    """Feature-derived fallback when a STEP mesh cannot be triangulated."""
    features = record.get("features", {})
    bbox = features.get("bounding_box") or {}
    dims = [float(bbox.get(key) or 1) for key in ("length_x_mm", "length_y_mm", "length_z_mm")]
    image = Image.new("RGB", (size, size), "#f8fafc")
    draw = ImageDraw.Draw(image)
    scale = (size * 0.65) / max(dims)
    width, height = max(20, dims[0] * scale), max(20, dims[2] * scale)
    left, top = (size - width) / 2, (size - height) / 2
    draw.rectangle((left, top, left + width, top + height), outline="#0f4c81", width=3, fill="#cde9fb")
    radii = features.get("cylindrical_radii_mm", [])
    for index, radius in enumerate(sorted(radii)[-4:]):
        diameter = max(6, min(size * 0.55, radius * 2 * scale))
        offset = (index - 1.5) * min(16, size / 14)
        center_x, center_y = size / 2 + offset, size / 2
        draw.ellipse((center_x - diameter / 2, center_y - diameter / 2, center_x + diameter / 2, center_y + diameter / 2), outline="#0f4c81", width=2)
    return image


# 改变网格化参数（线性偏差、是否应用 TopLoc 变换）时必须递增，
# 否则会读到旧口径的网格。v2 起强制应用 TopLoc_Location 变换。
_VISUAL_MESH_CACHE_VERSION = 2


def _visual_mesh_cache_key(source: Path) -> str:
    """按文件内容而非路径做键：同一零件被移动或重命名后仍应命中。"""
    digest = hashlib.md5(usedforsecurity=False)
    with source.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return f"{digest.hexdigest()}-v{_VISUAL_MESH_CACHE_VERSION}"


def _read_visual_mesh_cache(key: str) -> np.ndarray | None:
    path = VISUAL_CACHE_DIR / f"{key}.npz"
    if not path.is_file():
        return None
    try:
        with np.load(path) as archive:
            return archive["triangles"]
    except (OSError, ValueError, KeyError, EOFError):
        logger.warning("图片检索网格缓存不可读，将重新计算", extra={"cache_key": key}, exc_info=True)
        return None


def _write_visual_mesh_cache(key: str, triangles: np.ndarray) -> None:
    """临时文件 + replace 原子落盘，避免并发写出半个文件后被读到。"""
    try:
        VISUAL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(suffix=".npz", dir=VISUAL_CACHE_DIR)
        os.close(descriptor)
        temporary_path = Path(temporary)
        try:
            np.savez_compressed(temporary_path, triangles=triangles)
            temporary_path.replace(VISUAL_CACHE_DIR / f"{key}.npz")
        except OSError:
            temporary_path.unlink(missing_ok=True)
            raise
    except OSError:
        logger.warning("图片检索网格缓存写入失败，本次不缓存", extra={"cache_key": key}, exc_info=True)


def extract_step_triangles_uncached(source_file: str) -> np.ndarray:
    """不写入进程 LRU 与磁盘 npz 缓存，直接提取带 TopLoc_Location 变换的 STEP 三角网格（供一次性上传查询复用）。"""
    # 2026-09-14 实测：OCP 不是线程安全的，同一 worker 进程内并发调用会原生崩溃；共用 NATIVE_GEOMETRY_LOCK 串行化。
    with NATIVE_GEOMETRY_LOCK:
        reader = STEPControl_Reader()
        if reader.ReadFile(source_file) != IFSelect_RetDone or reader.TransferRoots() == 0:
            raise ValueError("STEP mesh read failed")
        shape = reader.OneShape()
        BRepMesh_IncrementalMesh(shape, 0.6)
        triangles: list[np.ndarray] = []
        explorer = TopExp_Explorer(shape, TopAbs_FACE)
        while explorer.More():
            # 必须应用面的 TopLoc_Location 变换，否则装配体子零件会错位叠回原点
            location = TopLoc_Location()
            triangulation = BRep_Tool.Triangulation_s(TopoDS.Face_s(explorer.Current()), location)
            if triangulation is not None:
                transformation = location.Transformation()
                for index in range(1, int(triangulation.NbTriangles()) + 1):
                    indices = triangulation.Triangle(index).Get()
                    points = np.array(
                        [
                            [
                                (pt := triangulation.Node(node).Transformed(transformation)).X(),
                                pt.Y(),
                                pt.Z(),
                            ]
                            for node in indices
                        ],
                        dtype=float,
                    )
                    triangles.append(points)
            explorer.Next()
    if not triangles:
        raise ValueError("STEP contains no triangulated faces")
    return np.stack(triangles)


@lru_cache(maxsize=128)
def _mesh_triangles(source_file: str) -> np.ndarray:
    """读取一次 STEP 三角网格，供缩略图和多视角统一嵌入共同复用。

    三级缓存：进程内 lru_cache -> 落盘 npz -> 真正的 OCCT 网格化。
    """
    source = Path(source_file)
    cache_key: str | None = None
    if source.is_file():
        try:
            cache_key = _visual_mesh_cache_key(source)
        except OSError:
            logger.warning("无法读取源文件计算缓存键", extra={"source_file": source_file}, exc_info=True)
        if cache_key:
            from machining_unified.observability.metrics import record_cache_event

            cached = _read_visual_mesh_cache(cache_key)
            record_cache_event("visual_mesh", hit=cached is not None)
            if cached is not None:
                return cached

    result = extract_step_triangles_uncached(source_file)
    if cache_key:
        _write_visual_mesh_cache(cache_key, result)
    return result


def _render_projection(
    triangles: np.ndarray, size: int, angle_deg: int, elevation_deg: int, max_triangles: int = 4500
) -> Image.Image:
    """把已经拿到手的三角网格投影成指定方位的预览图。

    从 ``_mesh_preview`` 里拆出来的纯函数：不碰 ``_mesh_triangles``（那一步
    可能触发几十秒级的 OCCT 网格化），只做已知网格的旋转投影 + 绘制，供
    ``model_preview``/``model_previews``（图片检索预览、CLIP 编码）复用。

    ``max_triangles``：绘制的三角面数量上限（实际按等间隔抽样，不是精确
    上限）。目录浏览缩略图不再走这个函数（见 ``cached_thumbnail`` 的
    VTK 离屏渲染，2026-08-19 改版）——这里保持改版前的实现不动，画家
    算法在默认 4500 面的密度下已经够用，不需要为已经不用它的场景保留
    额外复杂度。
    """
    all_points = triangles.reshape(-1, 3)
    center = all_points.mean(axis=0)
    angle = np.deg2rad(angle_deg)
    elevation = np.deg2rad(elevation_deg)
    rotation_z = np.array([[np.cos(angle), -np.sin(angle), 0], [np.sin(angle), np.cos(angle), 0], [0, 0, 1]])
    rotation_x = np.array([[1, 0, 0], [0, np.cos(elevation), -np.sin(elevation)], [0, np.sin(elevation), np.cos(elevation)]])
    rotated = (triangles - center) @ rotation_z.T @ rotation_x.T
    coordinates = rotated.reshape(-1, 3)
    span = max(float(np.ptp(coordinates[:, 0])), float(np.ptp(coordinates[:, 1])), 1e-6)
    scale = size * 0.78 / span
    image = Image.new("RGB", (size, size), "#f8fafc")
    draw = ImageDraw.Draw(image)
    draw_data = []
    for points in rotated[:: max(1, len(rotated) // max_triangles)]:
        xy = [(size / 2 + point[0] * scale, size / 2 - point[1] * scale) for point in points]
        normal = np.cross(points[1] - points[0], points[2] - points[0])
        normal_length = max(float(np.linalg.norm(normal)), 1e-8)
        intensity = max(0.25, min(0.95, 0.55 + (float(normal[2]) / normal_length) * 0.35))
        color = (int(30 * intensity), int(118 * intensity + 70), int(175 * intensity + 55))
        draw_data.append((float(points[:, 2].mean()), xy, color))
    for _, xy, color in sorted(draw_data):
        draw.polygon(xy, fill=color, outline="#0f4c81")
    return image


@lru_cache(maxsize=512)
def _mesh_preview(source_file: str, size: int, angle_deg: int = 38, elevation_deg: int = 28) -> Image.Image:
    """从真实 STEP 网格生成指定方位的工程预览图（网格缺失会触发网格化，见 ``_mesh_triangles``）。"""
    return _render_projection(_mesh_triangles(source_file), size, angle_deg, elevation_deg)


@lru_cache(maxsize=1)
def _thumbnail_render_pipeline(size: int) -> Any:
    """惰性创建并跨整个目录复用的离屏 VTK 渲染管线（工业化计划 L1 缩略图，
    2026-08-19 改用 VTK，取代此前手写的 PIL 三角形光栅化）。

    **为什么换成 VTK**：手写画家算法（按三角形平均 Z 排序）没有真正的深度
    测试，缩略图为了控速只抽样约 150 个面时尤其明显——抽样顺序稍不凑巧
    就会把被遮挡的背面碎片画出来，用户反馈"渲染丑、不清晰、没法看"。
    VTK 是本项目已有的硬依赖（``cadquery-ocp`` 本身要求 ``vtk==9.6.2``，
    因为 OCP 底层就用它，见 ``requirements.txt``），用它的离屏渲染管线做
    真正的 z-buffer 光栅化 + 光照 + 抗锯齿，是专业级图形管线，不是重新
    发明一遍轮子。实测效果：同样的零件，真实深度测试后画面是完整可辨的
    实体轮廓，不再是碎片状；速度也更快——全量三角形（不再需要抽样
    到 150 个）渲染全库 501 条缓存记录只要 ~1.7s，比手写实现（抽样后
    仍要 4.6s+）更快。

    渲染窗口和渲染器只建一次、跨整个目录复用（每条记录只是清空场景重新
    塞入新的 actor，不重新创建离屏上下文）——实测首次创建离屏上下文
    耗时 ~0.2~0.3s，复用后每条记录只要 5~10ms；每条记录都重新创建离屏
    窗口则每次都要重付这个固定开销，会直接超出首屏预算。
    """

    import vtk

    renderer = vtk.vtkRenderer()
    renderer.SetBackground(1.0, 1.0, 1.0)
    render_window = vtk.vtkRenderWindow()
    render_window.SetOffScreenRendering(1)
    render_window.AddRenderer(renderer)
    render_window.SetSize(size, size)
    window_to_image = vtk.vtkWindowToImageFilter()
    window_to_image.SetInput(render_window)
    return renderer, render_window, window_to_image


def _vtk_render_mesh(triangles: np.ndarray, size: int, azimuth: float = 35, elevation: float = 25) -> Image.Image:
    """用复用的离屏 VTK 管线把三角网格渲染成一张真正做过深度测试的预览图。

    白底、钢蓝灰实体（带真实高光）、深色描边——目录浏览缩略图的既定配色
    （2026-08-19 用户先要求纯黑，实测复杂零件反射光太少、看不出曲面转折，
    容易被误读成"零件缺了一块"，随后改成浅色材质 + 打开镜面高光）。
    不做三角形抽样：VTK 是真正的图形管线，全量三角形也很快（见
    ``_thumbnail_render_pipeline`` 的实测数据），抽样只会重新引入手写
    实现里那种"抽样顺序影响观感"的问题，没有必要。
    """

    import vtk
    import vtk.util.numpy_support as vtk_numpy_support

    # 离屏渲染器/窗口是跨整个目录复用的单例（见 _thumbnail_render_pipeline），
    # 并发线程同时改它的场景（RemoveAllViewProps/AddActor/Render）会互相
    # 踩踏甚至崩掉进程——原理与 NATIVE_GEOMETRY_LOCK 保护 OCP 调用一致，
    # 共用同一把锁把所有原生几何/渲染调用串行化。
    with NATIVE_GEOMETRY_LOCK:
        renderer, render_window, window_to_image = _thumbnail_render_pipeline(size)
        renderer.RemoveAllViewProps()

        points = vtk.vtkPoints()
        flat = np.ascontiguousarray(triangles.reshape(-1, 3), dtype=np.float64)
        points.SetData(vtk_numpy_support.numpy_to_vtk(flat, deep=True))
        triangle_count = len(flat) // 3
        connectivity = np.empty((triangle_count, 4), dtype=np.int64)
        connectivity[:, 0] = 3
        connectivity[:, 1:] = np.arange(len(flat), dtype=np.int64).reshape(-1, 3)
        id_array = vtk_numpy_support.numpy_to_vtkIdTypeArray(connectivity.ravel(), deep=True)
        polys = vtk.vtkCellArray()
        polys.SetCells(triangle_count, id_array)
        poly_data = vtk.vtkPolyData()
        poly_data.SetPoints(points)
        poly_data.SetPolys(polys)
        # 法线用于光照，而不是我们自己算明暗——真正的 Phong 着色比手写的
        # "朝向映射灰度"更平滑、更能体现曲面转折。
        normals = vtk.vtkPolyDataNormals()
        normals.SetInputData(poly_data)
        normals.ComputePointNormalsOn()
        normals.Update()
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputConnection(normals.GetOutputPort())
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        # 钢蓝灰材质而不是纯黑：用户反馈纯黑"不清晰、零件不完整"——根因是
        # 纯黑材质反射光很少，Phong 高光/阴影几乎不可见，复杂零件的面与面
        # 之间只能靠细描边分辨，观感上像一坨没有细节的黑色剪影，容易被
        # 误读成"这个零件缺了一块"。换成浅钢蓝灰 + 打开高光反射后，曲面
        # 转折靠真实光照体现，细节和轮廓都更容易看清，实测同一个零件肉眼
        # 对比明显更清楚。
        actor.GetProperty().SetColor(0.55, 0.63, 0.74)
        actor.GetProperty().SetAmbient(0.25)
        actor.GetProperty().SetDiffuse(0.75)
        actor.GetProperty().SetSpecular(0.3)
        actor.GetProperty().SetSpecularPower(20)
        actor.GetProperty().EdgeVisibilityOn()
        actor.GetProperty().SetEdgeColor(0.08, 0.12, 0.18)

        renderer.AddActor(actor)
        # 复用 vtkRenderer 时必须先重置相机朝向与 ViewUp，否则每次 Azimuth/Elevation 都会在上次角度上累积翻滚
        camera = renderer.GetActiveCamera()
        camera.SetPosition(0.0, 0.0, 1.0)
        camera.SetFocalPoint(0.0, 0.0, 0.0)
        camera.SetViewUp(0.0, 1.0, 0.0)
        renderer.ResetCamera()
        camera.Azimuth(azimuth)
        camera.Elevation(elevation)
        renderer.ResetCameraClippingRange()
        render_window.Render()

        window_to_image.Modified()
        window_to_image.Update()
        vtk_image = window_to_image.GetOutput()
        width, height, _ = vtk_image.GetDimensions()
        array = vtk_numpy_support.vtk_to_numpy(vtk_image.GetPointData().GetScalars())
        array = array.reshape(height, width, -1)
        # VTK 图像原点在左下角，PIL/一般图片格式原点在左上角，不翻转会上下颠倒。
        array = np.flipud(array)
        return Image.fromarray(array.astype("uint8")).convert("RGB")


def cached_thumbnail(record: dict[str, Any], size: int = 64) -> Image.Image | None:
    """只读缩略图（工业化计划 L1）：命中磁盘网格缓存才出图，未命中直接返回 ``None``。

    专供目录浏览面板使用——面板一次可能要展示几百条记录，不能对每条都触发
    一次完整的 OCCT 网格化（那是几十秒级开销，见 CLAUDE.md 记录的图片检索
    冷缓存问题）；只对已经被检索/图片比对碰过、网格已经落盘缓存的记录立即
    出图，其余记录留空——不在这里"顺便"补齐缓存，那会把一次面板渲染
    变成一次隐藏的批量网格化任务，与"复用已有缓存，避免全量重渲染"的
    验收要求相反。
    """
    source = PROJECT_ROOT / str(record.get("source_file", ""))
    if not source.is_file():
        return None
    try:
        cache_key = _visual_mesh_cache_key(source)
    except OSError:
        return None
    triangles = _read_visual_mesh_cache(cache_key)
    if triangles is None:
        return None
    try:
        return _vtk_render_mesh(triangles, size)
    except (ValueError, IndexError, RuntimeError):
        # 缓存里的网格数据本身损坏（理论上不该发生，_write_visual_mesh_cache
        # 只写合法数组）；缩略图是锦上添花的展示，不值得为此让整个面板报错。
        logger.warning("磁盘网格缓存内容异常，跳过缩略图", extra={"cache_key": cache_key}, exc_info=True)
        return None


def model_preview(record: dict[str, Any], size: int = 384) -> Image.Image:
    # 网格损坏不能导致图像检索不可用；调用方会得到确定性的降级图，
    # 而不是与零件无关的生成图标。
    source = PROJECT_ROOT / str(record.get("source_file", ""))
    try:
        return _mesh_preview(str(source.resolve()), size).copy()
    except (OSError, RuntimeError, Standard_Failure, ValueError):
        return _fallback_preview(record, size)


def model_previews(record: dict[str, Any], size: int = 256) -> list[Image.Image]:
    """返回八个真实网格视角，用于将 STEP 几何投影到 CLIP 图像空间。"""
    source = PROJECT_ROOT / str(record.get("source_file", ""))
    try:
        return [
            _mesh_preview(str(source.resolve()), size, angle, 25).copy()
            for angle in range(0, 360, 45)
        ]
    except (OSError, RuntimeError, Standard_Failure, ValueError):
        return [_fallback_preview(record, size)]


@lru_cache(maxsize=1)
def _clip_model():
    # 正常运行不会隐式下载模型；仅在本地没有 CLIP 权重时由部署人员显式开启下载。
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer("clip-ViT-B-32", local_files_only=os.getenv("ALLOW_CLIP_DOWNLOAD", "0") != "1")


def get_clip_model():
    """返回图文共享 CLIP 编码器，供统一多模态索引复用。"""
    return _clip_model()


def _shape_fingerprint(image: Image.Image) -> np.ndarray:
    pixels = np.asarray(image.convert("L").resize((64, 64)), dtype=np.float32) / 255.0
    horizontal = np.abs(np.diff(pixels, axis=1)).mean(axis=1)
    vertical = np.abs(np.diff(pixels, axis=0)).mean(axis=0)
    histogram, _ = np.histogram(pixels, bins=16, range=(0.0, 1.0), density=True)
    vector = np.concatenate([horizontal, vertical, histogram.astype(np.float32)])
    return vector / max(float(np.linalg.norm(vector)), 1e-8)


def _coarse_recall(query_image: Image.Image, records: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """用统一库的预计算几何向量圈定候选，失败或不可用时返回 None 触发全量降级。

    延迟导入：``retrieval/multimodal`` 反向依赖本模块的 ``get_clip_model``/
    ``model_previews``，模块级导入会成环。
    """
    from machining_unified.retrieval.multimodal import coarse_visual_candidates

    try:
        candidates = coarse_visual_candidates(query_image, limit=_COARSE_RECALL_THRESHOLD)
    except (FileNotFoundError, ChromaError, ImportError, OSError, RuntimeError, ValueError):
        # 统一库缺失、损坏或 CLIP 不可加载——粗召回只是加速手段，
        # 失败时退化为全量精排，不能让图片检索本身跟着失败。
        logger.warning("统一库粗召回不可用，本次图片检索退化为全量精排", exc_info=True)
        return None
    by_id = {str(record["part_id"]): record for record in records}
    narrowed = [by_id[item["part_id"]] for item in candidates if item["part_id"] in by_id]
    # 统一库可能滞后于当前目录（新导入的零件还没重建 multimodal 索引）；
    # 圈不出候选时同样退化为全量，而不是返回空结果。
    return narrowed or None


def retrieve_by_image(query_image: Image.Image, records: list[dict[str, Any]], top_k: int = 5) -> list[dict[str, Any]]:
    """逐模型视觉比对：渲染候选图并与查询图片做 CLIP/指纹相似度排序。

    全量渲染+编码在几百条目录上是几十秒级，因此候选集优先来自统一库的粗召回
    （见 ``_coarse_recall``），只对圈定出的候选渲染、编码——这是最终排序的一致性
    与检索延迟之间的权衡：粗召回本身的相似度不用于排序，只用于圈定范围，
    真正的名次仍由这里对候选重新渲染、重新比对给出。
    """
    candidate_records = records
    if len(records) > _COARSE_RECALL_THRESHOLD:
        narrowed = _coarse_recall(query_image, records)
        if narrowed is not None:
            candidate_records = narrowed

    previews = [model_preview(record) for record in candidate_records]
    method = "CLIP geometry-render embedding"
    try:
        model = _clip_model()
        query = model.encode([query_image.convert("RGB")], normalize_embeddings=True)[0]
        vectors = model.encode(previews, normalize_embeddings=True)
    except (ImportError, OSError, RuntimeError, ValueError):
        # CLIP 完全不可用时，粗召回若圈过候选也已经不可信（它用的是同一个失效的
        # 模型），必须退回全量离线指纹比较。若候选本就是全量（未缩小或缩小失败），
        # 这里是 no-op，不会重复渲染——model_preview 本身也有网格缓存兜底。
        method = "offline geometry-render fingerprint"
        if candidate_records is not records:
            candidate_records = records
            previews = [model_preview(record) for record in candidate_records]
        query = _shape_fingerprint(query_image)
        vectors = [_shape_fingerprint(preview) for preview in previews]
    scored = [
        {"record": record, "score": round((float(query @ vector) + 1) / 2, 4), "preview": preview, "method": method}
        for record, vector, preview in zip(candidate_records, vectors, previews)
    ]
    return sorted(scored, key=lambda item: item["score"], reverse=True)[:top_k]
