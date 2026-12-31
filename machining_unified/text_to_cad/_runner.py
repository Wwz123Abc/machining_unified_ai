"""Text-to-CAD 隔离沙箱执行器（支持常驻预热 Worker 与单次运行双模式）。

预热 Worker 模式（``python -m machining_unified.text_to_cad._runner --worker``）：
- 启动时一次性预加载 ``build123d`` / ``nanocct``，消除每次调参 2~6 秒的冷启动导入耗时；
- 通过 stdin/stdout 逐行收发 JSON 指令，用户脚本的 stdout 被重定向到缓冲区，避免污染协议通道；
- 支持 ``action="build"``（快速编译 STEP/STL/Three.js 网格，跳过耗时的 HLR 2D 投影）与
  ``action="export_dxf"``（按需生成俯视 DXF 工程轮廓）。
"""

from __future__ import annotations

import ast
import builtins
import contextlib
import io
import json
import math
import sys
import traceback
from pathlib import Path
from typing import Any

# 允许在建模脚本中导入的模块白名单
_ALLOWED_IMPORTS = frozenset(
    {
        "build123d",
        "machining_cad",
        "math",
        "cmath",
        "typing",
        "dataclasses",
        "itertools",
        "functools",
        "collections",
        "numpy",
    }
)

# 禁止调用的危险内置函数名及文件 I/O 函数
_FORBIDDEN_CALLS = frozenset(
    {
        "open",
        "eval",
        "exec",
        "compile",
        "__import__",
        "input",
        "breakpoint",
        "globals",
        "locals",
        "vars",
        "dir",
        "getattr",
        "setattr",
        "delattr",
        "export_step",
        "export_stl",
        "export_brep",
        "export_gltf",
        "import_step",
        "import_brep",
        "import_stl",
        "import_svg",
        "import_dxf",
    }
)

# 禁止访问的双下划线反射属性及沙箱逃逸属性
_FORBIDDEN_ATTRS = frozenset(
    {
        "__class__",
        "__bases__",
        "__subclasses__",
        "__mro__",
        "__globals__",
        "__builtins__",
        "__code__",
        "__dict__",
        "__import__",
        "__loader__",
        "__spec__",
        "format",
        "format_map",
        "ctypes",
        "ctypeslib",
        "gi_frame",
        "cr_frame",
        "ag_frame",
        "f_builtins",
        "f_globals",
        "f_back",
        "f_locals",
        "fromfile",
        "tofile",
        "save",
        "savez",
        "savez_compressed",
        "savetxt",
        "load",
        "loadtxt",
        "genfromtxt",
        "memmap",
        "export_step",
        "export_stl",
        "export_brep",
        "export_gltf",
        "import_step",
        "import_brep",
        "import_stl",
        "import_svg",
        "import_dxf",
    }
)


MAX_CODE_CHARS = 65536
MAX_PARAMS_COUNT = 100


def validate_code_ast(code: str) -> str | None:
    """静态 AST 安全校验；通过返回 None，否则返回可读的拒绝原因。"""
    if len(code) > MAX_CODE_CHARS:
        return f"脚本长度超出安全上限（{len(code)} > {MAX_CODE_CHARS} 字符）"
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return f"Python 语法错误（第 {exc.lineno} 行）：{exc.msg}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root not in _ALLOWED_IMPORTS:
                    return f"安全策略禁止导入模块：{alias.name!r}（仅允许 build123d / math / numpy 等纯建模模块）"
                if any(part in _FORBIDDEN_ATTRS for part in alias.name.split(".")):
                    return f"安全策略禁止导入受限子模块：{alias.name!r}"
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                return "安全策略禁止相对导入"
            mod = node.module or ""
            root = mod.split(".")[0]
            if root not in _ALLOWED_IMPORTS:
                return f"安全策略禁止导入模块：{node.module!r}（仅允许 build123d / math / numpy 等纯建模模块）"
            if any(part in _FORBIDDEN_ATTRS for part in mod.split(".")):
                return f"安全策略禁止导入受限子模块：{node.module!r}"
            for alias in node.names:
                if alias.name in _FORBIDDEN_CALLS or alias.name in _FORBIDDEN_ATTRS:
                    return f"安全策略禁止导入受限符号：{alias.name!r}"
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in _FORBIDDEN_CALLS:
                return f"安全策略禁止调用内置函数：{node.func.id!r}"
        elif isinstance(node, ast.Attribute):
            if node.attr in _FORBIDDEN_ATTRS:
                return f"安全策略禁止访问反射属性：{node.attr!r}"
    return None


def _normalize_params_schema(raw_params: Any) -> list[dict[str, Any]]:
    """把脚本里的 PARAMS 字典规整为前端滑块可直接渲染的列表。"""
    if not isinstance(raw_params, dict):
        return []
    items: list[dict[str, Any]] = []
    for name, spec in raw_params.items():
        if not isinstance(name, str) or name.startswith("_"):
            continue
        if isinstance(spec, dict):
            val = spec.get("value")
            if isinstance(val, bool):
                items.append(
                    {
                        "name": name,
                        "label": str(spec.get("label") or name),
                        "type": "bool",
                        "value": bool(val),
                        "default": bool(val),
                        "unit": str(spec.get("unit") or ""),
                    }
                )
            elif isinstance(val, (int, float)):
                is_int = isinstance(val, int) and not isinstance(val, bool) and spec.get("type") != "float"
                fval = float(val)
                min_v = spec.get("min")
                max_v = spec.get("max")
                step_v = spec.get("step")
                if min_v is None:
                    min_v = 1 if is_int and fval >= 1 else (0.1 if fval > 0 else fval * 2.0)
                if max_v is None:
                    max_v = max(fval * 2.5, fval + (10 if is_int else 20.0))
                if step_v is None:
                    step_v = 1 if is_int else (0.5 if abs(max_v - min_v) <= 100 else 1.0)
                items.append(
                    {
                        "name": name,
                        "label": str(spec.get("label") or name),
                        "type": "int" if is_int else "float",
                        "value": int(round(fval)) if is_int else round(fval, 4),
                        "default": int(round(fval)) if is_int else round(fval, 4),
                        "min": int(min_v) if is_int else float(min_v),
                        "max": int(max_v) if is_int else float(max_v),
                        "step": int(max(1, step_v)) if is_int else float(step_v),
                        "unit": str(spec.get("unit") or "mm"),
                    }
                )
        elif isinstance(spec, (int, float)) and not isinstance(spec, bool):
            is_int = isinstance(spec, int)
            fval = float(spec)
            items.append(
                {
                    "name": name,
                    "label": name,
                    "type": "int" if is_int else "float",
                    "value": int(spec) if is_int else round(fval, 4),
                    "default": int(spec) if is_int else round(fval, 4),
                    "min": 1 if is_int and fval >= 1 else (0.1 if fval > 0 else fval * 2.0),
                    "max": max(fval * 2.5, fval + 20.0),
                    "step": 1 if is_int else 1.0,
                    "unit": "mm",
                }
            )
    return items


def _unwrap_shape(obj: Any) -> Any:
    """从 BuildPart / BuildSketch / Shape / Compound 中提取可导出的 build123d Shape。"""
    from build123d import BuildPart, Shape

    if obj is None:
        return None
    if isinstance(obj, BuildPart):
        return obj.part
    if hasattr(obj, "part") and isinstance(obj.part, Shape):
        return obj.part
    if isinstance(obj, Shape):
        return obj
    return None


def _tessellate_single(
    shape: Any,
    cx: float,
    cy: float,
    cz: float,
    scale: float,
    max_dim: float,
    max_triangles: int = 180000,
) -> tuple[list[float], list[int], list[float]]:
    """在共享归一化坐标系下高精度离散化单个形状为 (vertices, indices, edges)。"""
    # 工业级自适应弦高容差（上限 0.10mm，较原 0.002*max_dim 精细 4 倍，小圆孔/倒角/密封槽不再多边形化）
    tolerance = min(max(max_dim * 0.0005, 0.015), 0.10)
    raw_verts, raw_tris = shape.tessellate(tolerance, angular_tolerance=0.08)

    step = max(1, len(raw_tris) // max_triangles) if len(raw_tris) > max_triangles else 1
    vertices: list[float] = []
    indices: list[int] = []
    v_idx = 0
    for t_i in range(0, len(raw_tris), step):
        i0, i1, i2 = raw_tris[t_i]
        for idx in (i0, i1, i2):
            v = raw_verts[idx]
            vertices.append(round((float(v.X) - cx) * scale, 5))
            vertices.append(round((float(v.Y) - cy) * scale, 5))
            vertices.append(round((float(v.Z) - cz) * scale, 5))
        indices.extend((v_idx, v_idx + 1, v_idx + 2))
        v_idx += 3

    edge_segments: list[float] = []
    try:
        all_edges = list(shape.edges())
        for edge in all_edges[:4000]:
            length = float(edge.length)
            if length <= 1e-5:
                continue
            geom_type = str(edge.geom_type)
            if "LINE" in geom_type.upper():
                samples = 2
            else:
                samples = min(48, max(16, int(length / max(max_dim * 0.008, 0.4))))
            pts = [edge.position_at(i / (samples - 1)) for i in range(samples)]
            for k in range(len(pts) - 1):
                p0, p1 = pts[k], pts[k + 1]
                edge_segments.extend(
                    (
                        round((float(p0.X) - cx) * scale, 5),
                        round((float(p0.Y) - cy) * scale, 5),
                        round((float(p0.Z) - cz) * scale, 5),
                        round((float(p1.X) - cx) * scale, 5),
                        round((float(p1.Y) - cy) * scale, 5),
                        round((float(p1.Z) - cz) * scale, 5),
                    )
                )
    except Exception:
        edge_segments = []

    return vertices, indices, edge_segments


def _extract_labeled_solids(shape: Any) -> list[tuple[Any, str]]:
    """提取装配体中全部独立 Solid 并继承 Compound 子节点的自定义中文/英文 label。"""
    labeled: list[tuple[Any, str]] = []
    children = list(getattr(shape, "children", None) or [])
    if len(children) > 1:
        for child in children:
            c_label = str(getattr(child, "label", "") or "").strip()
            c_solids = list(child.solids()) if hasattr(child, "solids") else []
            for s_idx, sol in enumerate(c_solids):
                s_label = str(getattr(sol, "label", "") or "").strip()
                if s_label:
                    name = s_label
                elif c_label:
                    name = f"{c_label} #{s_idx + 1}" if len(c_solids) > 1 else c_label
                else:
                    name = f"零件 {len(labeled) + 1}"
                labeled.append((sol, name))
    if len(labeled) <= 1:
        solids = list(shape.solids()) if hasattr(shape, "solids") else []
        labeled = [
            (sol, str(getattr(sol, "label", "") or f"零件 {idx + 1}"))
            for idx, sol in enumerate(solids)
        ]
    return labeled


def _detect_assembly_interferences(
    shape: Any,
    *,
    max_parts: int = 24,
    min_clash_volume_mm3: float = 1.0,
) -> list[dict[str, Any]]:
    """OpenCASCADE 装配体精确干涉检测（Clash Detection）：先 AABB 粗筛，再计算两两布尔交集体积。"""
    labeled_solids = _extract_labeled_solids(shape)
    if len(labeled_solids) <= 1:
        return []

    items = labeled_solids[:max_parts]
    bboxes = []
    for sol, _ in items:
        try:
            bboxes.append(sol.bounding_box())
        except Exception:
            bboxes.append(None)

    clashes: list[dict[str, Any]] = []
    tol = 0.02  # mm，排除纯面贴合/接触，仅对存在实质穿透的零件对执行布尔交集
    for i in range(len(items)):
        bb_a = bboxes[i]
        if bb_a is None:
            continue
        sol_a, name_a = items[i]
        for j in range(i + 1, len(items)):
            bb_b = bboxes[j]
            if bb_b is None:
                continue
            overlap_x = min(float(bb_a.max.X), float(bb_b.max.X)) - max(float(bb_a.min.X), float(bb_b.min.X))
            overlap_y = min(float(bb_a.max.Y), float(bb_b.max.Y)) - max(float(bb_a.min.Y), float(bb_b.min.Y))
            overlap_z = min(float(bb_a.max.Z), float(bb_b.max.Z)) - max(float(bb_a.min.Z), float(bb_b.min.Z))
            if overlap_x <= tol or overlap_y <= tol or overlap_z <= tol:
                continue

            sol_b, name_b = items[j]
            try:
                common = sol_a & sol_b
                if common is None:
                    vol = 0.0
                elif hasattr(common, "volume"):
                    vol = float(getattr(common, "volume", 0.0) or 0.0)
                elif hasattr(common, "__iter__"):
                    vol = sum(float(getattr(x, "volume", 0.0) or 0.0) for x in common)
                else:
                    vol = 0.0
            except Exception:
                vol = 0.0
            if vol >= min_clash_volume_mm3:
                clash_bbox = None
                try:
                    cbb = common.bounding_box() if hasattr(common, "bounding_box") else None
                    if cbb is not None:
                        clash_bbox = {
                            "x": [round(float(cbb.min.X), 1), round(float(cbb.max.X), 1)],
                            "y": [round(float(cbb.min.Y), 1), round(float(cbb.max.Y), 1)],
                            "z": [round(float(cbb.min.Z), 1), round(float(cbb.max.Z), 1)],
                        }
                except Exception:
                    clash_bbox = None
                entry: dict[str, Any] = {
                    "part_a": name_a,
                    "part_b": name_b,
                    "volume_mm3": round(vol, 2),
                    "severity": "fail" if vol >= 10.0 else "warn",
                }
                if clash_bbox is not None:
                    entry["clash_bbox_mm"] = clash_bbox
                clashes.append(entry)

    clashes.sort(key=lambda item: float(item["volume_mm3"]), reverse=True)
    return clashes[:15]


def _classify_cylinder_internal(face: Any) -> bool | None:
    """判断圆柱面是否为内孔/内腔（concave -> True）或外轴/凸柱/外圆弧（convex -> False）。

    原理：在圆柱面上取采样点 p 与实体外法向 n（OCCT/build123d 已考虑面拓扑方向），
    计算从旋转轴指向 p 的径向向量 rad：
    - 若 n·rad < 0（外法向指向轴心），说明实体在圆柱外侧 -> 内孔/内腔（去料）；
    - 若 n·rad > 0（外法向背离轴心），说明实体在圆柱内侧 -> 外轴/凸柱（加料）。
    """
    ax = getattr(face, "axis_of_rotation", None)
    if ax is None or getattr(ax, "direction", None) is None or getattr(ax, "position", None) is None:
        return None
    try:
        p = face.position_at(0.5, 0.5)
        n = face.normal_at(p)
    except Exception:
        try:
            p = face.center()
            n = face.normal_at()
        except Exception:
            return None
    try:
        d = ax.direction.normalized()
        v = p - ax.position
        rad = v - d * v.dot(d)
        if float(rad.length) <= 1e-6:
            return None
        dot = float(rad.dot(n))
        if abs(dot) <= 1e-6:
            return None
        return bool(dot < 0.0)
    except Exception:
        return None


def _extract_geometry_audit_facts(shape: Any) -> dict[str, Any]:
    """基于最终 B-Rep 实体提取结构化几何审图事实：内孔表、腰形槽、残缺孔、Z 分层、圆柱/圆环弯头/圆锥特征及覆盖率元数据。"""
    facts: dict[str, Any] = {
        "hole_summary": [],
        "slot_summary": [],
        "partial_holes": [],
        "z_face_layers": [],
        "cylinders_summary": [],
        "torus_summary": [],
        "cones_summary": [],
        "audit_coverage": {
            "faces_total": 0,
            "faces_scanned": 0,
            "faces_truncated": False,
            "z_layers_total": 0,
            "z_layers_truncated": False,
            "hole_groups_total": 0,
            "hole_centers_truncated": False,
            "slots_total": 0,
            "slots_truncated": False,
            "partial_holes_total": 0,
            "partial_holes_truncated": False,
            "cylinders_total": 0,
            "cylinders_truncated": False,
            "torus_total": 0,
            "torus_truncated": False,
            "cones_total": 0,
            "cones_truncated": False,
        },
    }
    try:
        from collections import defaultdict
        from build123d import GeomType

        max_audit_faces = 4000
        max_z_layers = 32
        max_hole_centers = 128
        max_slots = 64
        max_partial = 32
        max_cyls = 128
        max_toruses = 32
        max_cones = 32

        all_faces = list(shape.faces())
        scanned_faces = all_faces[:max_audit_faces]

        # 1. 水平面 Z 分层统计（判断特征位于正面 Z_max 还是背面 Z_min，以及是否存在沉孔台肩/槽底）
        z_buckets: dict[float, list[float]] = defaultdict(list)
        for face in scanned_faces:
            if face.geom_type != GeomType.PLANE:
                continue
            try:
                n = face.normal_at()
                if abs(abs(float(n.Z)) - 1.0) > 0.05:
                    continue
                z_val = round(float(face.bounding_box().center().Z), 2)
                area = round(float(getattr(face, "area", 0.0) or 0.0), 1)
                if area >= 1.0:
                    z_buckets[z_val].append(area)
            except Exception:
                continue
        total_z_layers = len(z_buckets)
        for z_val in sorted(z_buckets.keys()):
            areas = z_buckets[z_val]
            facts["z_face_layers"].append(
                {
                    "z_mm": z_val,
                    "face_count": len(areas),
                    "total_area_mm2": round(sum(areas), 1),
                }
            )
        if len(facts["z_face_layers"]) > max_z_layers:
            # 保留最底、最顶及总面积最大的中间层
            layers = facts["z_face_layers"]
            middle = sorted(layers[1:-1], key=lambda x: x["total_area_mm2"], reverse=True)[: max_z_layers - 2]
            middle.sort(key=lambda x: x["z_mm"])
            facts["z_face_layers"] = [layers[0], *middle, layers[-1]]

        # 2. 内孔圆柱面盘点：严格区分内孔（is_internal!=False）与外轴/凸柱（is_internal==False），
        #    按同轴中心 (x, y) + 直径聚合完整内孔，识别腰形槽（成对半圆 + 平行直壁），并捕获被槽壁/边缘切残的半圆孔
        vert_planes: list[dict[str, Any]] = []
        cyl_groups: list[dict[str, Any]] = []
        for face in scanned_faces:
            gt = face.geom_type
            if gt == GeomType.PLANE:
                try:
                    n = face.normal_at()
                    if abs(float(n.Z)) > 0.1:
                        continue
                    fbb = face.bounding_box()
                    z0, z1 = float(fbb.min.Z), float(fbb.max.Z)
                    if (z1 - z0) < 1.5:
                        continue
                    span_xy = math.hypot(float(fbb.max.X - fbb.min.X), float(fbb.max.Y - fbb.min.Y))
                    if span_xy < 0.4:
                        continue
                    fc = fbb.center()
                    vert_planes.append(
                        {
                            "nx": float(n.X),
                            "ny": float(n.Y),
                            "cx": float(fc.X),
                            "cy": float(fc.Y),
                            "z0": z0,
                            "z1": z1,
                            "span_xy": span_xy,
                        }
                    )
                except Exception:
                    continue
                continue
            if gt != GeomType.CYLINDER:
                continue
            try:
                # 排除外轴、外凸台、法兰外圆与外倒圆角，避免加料外圆柱误计入内孔/残缺孔
                is_internal = _classify_cylinder_internal(face)
                if is_internal is False:
                    continue
                r = float(getattr(face, "radius", 0.0) or 0.0)
                if r <= 0.2:
                    continue
                fbb = face.bounding_box()
                z0, z1 = float(fbb.min.Z), float(fbb.max.Z)
                height = z1 - z0
                if height < 0.4:
                    continue
                # 仅检查竖直轴圆柱孔（以旋转轴方向 Z 分量判断，防止水平轴轴承孔在 3/9 点法向 Z≈0 时误混入）
                ax = getattr(face, "axis_of_rotation", None)
                if ax is not None and getattr(ax, "direction", None) is not None:
                    if abs(float(ax.direction.Z)) < 0.92:
                        continue
                else:
                    n = face.normal_at()
                    if abs(float(n.Z)) > 0.2:
                        continue
                apos = ax.position if ax is not None else fbb.center()
                cx = float(apos.X)
                cy = float(apos.Y)
                try:
                    fmid = face.center()
                    mid_x, mid_y = float(fmid.X), float(fmid.Y)
                except Exception:
                    mid_x, mid_y = float(fbb.center().X), float(fbb.center().Y)
                area = float(getattr(face, "area", 0.0) or 0.0)
                d_mm = round(r * 2.0, 2)
                matched = None
                for g in cyl_groups:
                    if (
                        abs(g["d_mm"] - d_mm) <= 0.15
                        and math.hypot(g["cx"] - cx, g["cy"] - cy) <= 0.35
                        and not (z1 < g["z0"] - 0.2 or z0 > g["z1"] + 0.2)
                    ):
                        matched = g
                        break
                if matched is not None:
                    total_a = matched["area"] + area
                    if total_a > 1e-6:
                        matched["mid_x"] = (matched["mid_x"] * matched["area"] + mid_x * area) / total_a
                        matched["mid_y"] = (matched["mid_y"] * matched["area"] + mid_y * area) / total_a
                    matched["area"] = total_a
                    matched["z0"] = min(matched["z0"], z0)
                    matched["z1"] = max(matched["z1"], z1)
                else:
                    cyl_groups.append(
                        {
                            "d_mm": d_mm,
                            "r": r,
                            "cx": cx,
                            "cy": cy,
                            "mid_x": mid_x,
                            "mid_y": mid_y,
                            "z0": z0,
                            "z1": z1,
                            "area": area,
                            "is_internal": is_internal,
                        }
                    )
            except Exception:
                continue

        by_diameter: dict[float, list[dict[str, Any]]] = defaultdict(list)
        partial_candidates: list[dict[str, Any]] = []
        for g in cyl_groups:
            h = max(g["z1"] - g["z0"], 0.05)
            full_area = 2.0 * math.pi * g["r"] * h
            ratio = g["area"] / max(full_area, 1e-6)
            g["ratio"] = ratio
            if ratio >= 0.78:
                by_diameter[g["d_mm"]].append(g)
            elif 0.38 <= ratio < 0.78 and h >= 2.0:
                partial_candidates.append(g)

        # 2.5 腰形槽（Stadium/Obround Slot）配对识别与豁免：
        # 两个同径、同 Z 区间、背向而立的 ~180° 半圆柱面 + 两侧平行相切的竖直平面直壁 = 标准腰形槽，绝非残缺孔
        used_as_slot: set[int] = set()
        slot_summary: list[dict[str, Any]] = []
        for i in range(len(partial_candidates)):
            if i in used_as_slot:
                continue
            a = partial_candidates[i]
            if not (0.42 <= a["ratio"] <= 0.58):
                continue
            best_j = None
            best_dist = float("inf")
            for j in range(i + 1, len(partial_candidates)):
                if j in used_as_slot:
                    continue
                b = partial_candidates[j]
                if not (0.42 <= b["ratio"] <= 0.58):
                    continue
                if abs(a["d_mm"] - b["d_mm"]) > 0.15:
                    continue
                if abs(a["z0"] - b["z0"]) > 1.2 or abs(a["z1"] - b["z1"]) > 1.2:
                    continue
                dx = b["cx"] - a["cx"]
                dy = b["cy"] - a["cy"]
                sep = math.hypot(dx, dy)
                if sep < 0.5 or sep >= best_dist:
                    continue
                ux, uy = dx / sep, dy / sep
                # 两端半圆必须背向而立（a 的弧心朝 -u，b 的弧心朝 +u）
                r = (a["r"] + b["r"]) / 2.0
                dot_a = (a["mid_x"] - a["cx"]) * ux + (a["mid_y"] - a["cy"]) * uy
                dot_b = (b["mid_x"] - b["cx"]) * ux + (b["mid_y"] - b["cy"]) * uy
                if dot_a > -0.35 * r or dot_b < 0.35 * r:
                    continue
                # 检查连接两端半圆的两条平行相切竖直平面直壁（分别位于 +perp 与 -perp 侧，距轴线 ≈ r）
                px, py = -uy, ux
                has_pos_wall = False
                has_neg_wall = False
                z0_slot = min(a["z0"], b["z0"])
                z1_slot = max(a["z1"], b["z1"])
                for wp in vert_planes:
                    if abs(wp["z0"] - z0_slot) > 1.2 or abs(wp["z1"] - z1_slot) > 1.2:
                        continue
                    # 平面法向垂直于槽轴线 u
                    if abs(wp["nx"] * ux + wp["ny"] * uy) > 0.18:
                        continue
                    # 平面中心落在两圆心之间，且距槽中心线垂直距离 ≈ r
                    rel_x = wp["cx"] - a["cx"]
                    rel_y = wp["cy"] - a["cy"]
                    proj_u = rel_x * ux + rel_y * uy
                    proj_p = rel_x * px + rel_y * py
                    if not (-0.6 <= proj_u <= sep + 0.6):
                        continue
                    if abs(abs(proj_p) - r) > 0.35:
                        continue
                    if abs(wp["span_xy"] - sep) > max(1.2, 0.28 * sep):
                        continue
                    if proj_p > 0:
                        has_pos_wall = True
                    else:
                        has_neg_wall = True
                    if has_pos_wall and has_neg_wall:
                        break
                if has_pos_wall and has_neg_wall:
                    best_j = j
                    best_dist = sep
            if best_j is not None:
                b = partial_candidates[best_j]
                used_as_slot.add(i)
                used_as_slot.add(best_j)
                slot_w = round((a["d_mm"] + b["d_mm"]) / 2.0, 2)
                slot_l = round(best_dist + slot_w, 2)
                slot_summary.append(
                    {
                        "width_mm": slot_w,
                        "length_mm": slot_l,
                        "center_xy": [
                            round((a["cx"] + b["cx"]) / 2.0, 2),
                            round((a["cy"] + b["cy"]) / 2.0, 2),
                        ],
                        "z_range": [
                            round(min(a["z0"], b["z0"]), 1),
                            round(max(a["z1"], b["z1"]), 1),
                        ],
                    }
                )

        partial_holes: list[dict[str, Any]] = []
        for idx_p, g in enumerate(partial_candidates):
            if idx_p in used_as_slot:
                continue
            # 排除 0.25 左右的 90° 四分之一圆角与已识别的腰形槽端弧，专门捕获被槽壁/边切残的非完整孔
            partial_holes.append(
                {
                    "diameter_mm": g["d_mm"],
                    "center_xy": [round(g["cx"], 1), round(g["cy"], 1)],
                    "z_range": [round(g["z0"], 1), round(g["z1"], 1)],
                    "completeness": round(g["ratio"], 2),
                }
            )

        any_hole_centers_truncated = False
        for d_mm in sorted(by_diameter.keys()):
            items = by_diameter[d_mm]
            z_min = round(min(it["z0"] for it in items), 1)
            z_max = round(max(it["z1"] for it in items), 1)
            centers_trunc = len(items) > max_hole_centers
            if centers_trunc:
                any_hole_centers_truncated = True
            facts["hole_summary"].append(
                {
                    "diameter_mm": d_mm,
                    "count": len(items),
                    "z_range": [z_min, z_max],
                    "centers_xy": [[round(it["cx"], 2), round(it["cy"], 2)] for it in items[:max_hole_centers]],
                    "is_internal": True,
                    "centers_truncated": centers_trunc,
                }
            )
        facts["slot_summary"] = slot_summary[:max_slots]
        facts["partial_holes"] = partial_holes[:max_partial]

        # 3. 通用圆柱面（含水平/竖直轴及内外属性 is_internal，供弯杆、销轴、套筒与水平轴承孔验收）、圆环弯头面与圆锥面提取
        cyls_all: list[dict[str, Any]] = []
        toruses: list[dict[str, Any]] = []
        cones: list[dict[str, Any]] = []
        for face in scanned_faces:
            gt = face.geom_type
            try:
                fbb = face.bounding_box()
                fc = fbb.center()
                area = round(float(getattr(face, "area", 0.0) or 0.0), 2)
                if gt == GeomType.CYLINDER:
                    r = float(getattr(face, "radius", 0.0) or 0.0)
                    if r <= 0.25 or area < 2.0:
                        continue
                    is_internal = _classify_cylinder_internal(face)
                    ax = getattr(face, "axis_of_rotation", None)
                    adir = ax.direction if ax is not None else None
                    dx = round(float(adir.X), 3) if adir is not None else 0.0
                    dy = round(float(adir.Y), 3) if adir is not None else 0.0
                    dz = round(float(adir.Z), 3) if adir is not None else 0.0
                    # 计算沿轴向近似长度
                    span_x = float(fbb.max.X - fbb.min.X)
                    span_y = float(fbb.max.Y - fbb.min.Y)
                    span_z = float(fbb.max.Z - fbb.min.Z)
                    span = abs(dx) * span_x + abs(dy) * span_y + abs(dz) * span_z
                    # 取轴线位置作为真实中心（避免半圆柱面 bbox 中心偏移）
                    apos = ax.position if ax is not None else fc
                    axis_center_z = float(apos.Z) if abs(dz) < 0.2 else float(fc.Z)
                    cyls_all.append(
                        {
                            "diameter_mm": round(r * 2.0, 2),
                            "axis": [dx, dy, dz],
                            "center": [round(float(fc.X), 2), round(float(fc.Y), 2), round(axis_center_z, 2)],
                            "span_mm": round(span, 2),
                            "z_range": [round(float(fbb.min.Z), 2), round(float(fbb.max.Z), 2)],
                            "area_mm2": area,
                            "is_internal": is_internal,
                        }
                    )
                elif gt == GeomType.TORUS and area >= 1.0:
                    major_r = None
                    minor_r = None
                    t_center = [round(float(fc.X), 2), round(float(fc.Y), 2), round(float(fc.Z), 2)]
                    try:
                        from nanocct.BRepAdaptor import BRepAdaptor_Surface

                        surf = BRepAdaptor_Surface(face.wrapped)
                        tor = surf.Torus()
                        major_r = round(float(tor.MajorRadius()), 2)
                        minor_r = round(float(tor.MinorRadius()), 2)
                        loc = tor.Location()
                        t_center = [round(float(loc.X()), 2), round(float(loc.Y()), 2), round(float(loc.Z()), 2)]
                    except Exception:
                        pass
                    toruses.append(
                        {
                            "major_radius_mm": major_r,
                            "minor_radius_mm": minor_r,
                            "center": t_center,
                            "z_range": [round(float(fbb.min.Z), 2), round(float(fbb.max.Z), 2)],
                            "area_mm2": area,
                        }
                    )
                elif gt == GeomType.CONE and area >= 1.0:
                    cones.append(
                        {
                            "center": [round(float(fc.X), 2), round(float(fc.Y), 2), round(float(fc.Z), 2)],
                            "z_range": [round(float(fbb.min.Z), 2), round(float(fbb.max.Z), 2)],
                            "area_mm2": area,
                        }
                    )
            except Exception:
                continue

        cyls_all.sort(key=lambda x: x["area_mm2"], reverse=True)
        toruses.sort(key=lambda x: x["area_mm2"], reverse=True)
        cones.sort(key=lambda x: x["area_mm2"], reverse=True)
        facts["cylinders_summary"] = cyls_all[:max_cyls]
        facts["torus_summary"] = toruses[:max_toruses]
        facts["cones_summary"] = cones[:max_cones]
        facts["audit_coverage"] = {
            "faces_total": len(all_faces),
            "faces_scanned": len(scanned_faces),
            "faces_truncated": len(scanned_faces) < len(all_faces),
            "z_layers_total": total_z_layers,
            "z_layers_truncated": total_z_layers > len(facts["z_face_layers"]),
            "hole_groups_total": len(by_diameter),
            "hole_centers_truncated": any_hole_centers_truncated,
            "slots_total": len(slot_summary),
            "slots_truncated": len(slot_summary) > max_slots,
            "partial_holes_total": len(partial_holes),
            "partial_holes_truncated": len(partial_holes) > max_partial,
            "cylinders_total": len(cyls_all),
            "cylinders_truncated": len(cyls_all) > max_cyls,
            "torus_total": len(toruses),
            "torus_truncated": len(toruses) > max_toruses,
            "cones_total": len(cones),
            "cones_truncated": len(cones) > max_cones,
        }
    except Exception:
        pass
    return facts


def _tessellate_for_threejs(shape: Any, max_triangles: int = 120000) -> dict[str, Any]:
    """把 build123d Shape 离散化为归一化 Three.js 网格 + B-Rep 特征边线（多实体支持分件爆炸视图）。"""
    bb = shape.bounding_box()
    size_x = max(0.0, float(bb.max.X - bb.min.X))
    size_y = max(0.0, float(bb.max.Y - bb.min.Y))
    size_z = max(0.0, float(bb.max.Z - bb.min.Z))
    max_dim = max(size_x, size_y, size_z, 1e-6)
    cx = float(bb.min.X + bb.max.X) * 0.5
    cy = float(bb.min.Y + bb.max.Y) * 0.5
    cz = float(bb.min.Z + bb.max.Z) * 0.5
    scale = 1.6 / max_dim

    vertices, indices, edge_segments = _tessellate_single(shape, cx, cy, cz, scale, max_dim, max_triangles)

    # 若包含多个实体（装配体），分别输出每个子件的网格和归一化质心，供前端分色与爆炸视图使用
    parts_payload: list[dict[str, Any]] = []
    try:
        labeled_solids = _extract_labeled_solids(shape)
        if len(labeled_solids) > 1:
            per_limit = max(5000, max_triangles // len(labeled_solids))
            for idx, (sol, label) in enumerate(labeled_solids[:24]):
                sv, si, se = _tessellate_single(sol, cx, cy, cz, scale, max_dim, per_limit)
                sbb = sol.bounding_box()
                scx = (float(sbb.min.X + sbb.max.X) * 0.5 - cx) * scale
                scy = (float(sbb.min.Y + sbb.max.Y) * 0.5 - cy) * scale
                scz = (float(sbb.min.Z + sbb.max.Z) * 0.5 - cz) * scale
                parts_payload.append(
                    {
                        "name": label or f"零件 {idx + 1}",
                        "center_norm": [round(scx, 5), round(scy, 5), round(scz, 5)],
                        "vertices": sv,
                        "indices": si,
                        "edges": se,
                        "volume_mm3": round(float(getattr(sol, "volume", 0.0) or 0.0), 2),
                    }
                )
    except Exception:
        parts_payload = []

    return {
        "vertices": vertices,
        "indices": indices,
        "edges": edge_segments,
        "parts": parts_payload,
        "triangle_count": len(indices) // 3,
        "scale": scale,
        "center": [round(cx, 3), round(cy, 3), round(cz, 3)],
    }


def _extract_dfm_features(shape: Any) -> dict[str, Any]:
    """提取用于 DFM 工艺体检的圆柱孔深径比与内直角棱边统计。"""
    holes: list[dict[str, float]] = []
    try:
        from build123d import GeomType

        for face in list(shape.faces().filter_by(GeomType.CYLINDER))[:2000]:
            if _classify_cylinder_internal(face) is False:
                continue
            radius = getattr(face, "radius", None)
            if radius is None or float(radius) <= 0.2:
                continue
            r = float(radius)
            area = float(getattr(face, "area", 0.0) or 0.0)
            if area <= 1e-3:
                continue
            # 圆柱面近似深度 = 面积 / (2*pi*r)，仅统计近似完整圆孔（排除极小圆弧倒角）
            depth = area / (2.0 * math.pi * r)
            fbb = face.bounding_box()
            max_span = max(
                float(fbb.max.X - fbb.min.X),
                float(fbb.max.Y - fbb.min.Y),
                float(fbb.max.Z - fbb.min.Z),
            )
            if depth >= 1.0 and max_span >= r * 1.5 and r <= 40.0:
                diameter = round(r * 2.0, 2)
                ratio = round(depth / max(diameter, 0.1), 2)
                holes.append({"diameter": diameter, "depth": round(depth, 2), "depth_ratio": ratio})
    except Exception:
        holes = []

    # 简化估算内部锐角棱边数（直线边且两端点均不在最外包盒面上）
    sharp_internal = 0
    try:
        from build123d import GeomType

        bb = shape.bounding_box()
        eps = 0.2
        for edge in list(shape.edges().filter_by(GeomType.LINE))[:400]:
            c = edge.center()
            on_outer = (
                abs(float(c.X) - float(bb.min.X)) < eps
                or abs(float(c.X) - float(bb.max.X)) < eps
                or abs(float(c.Y) - float(bb.min.Y)) < eps
                or abs(float(c.Y) - float(bb.max.Y)) < eps
                or abs(float(c.Z) - float(bb.min.Z)) < eps
                or abs(float(c.Z) - float(bb.max.Z)) < eps
            )
            if not on_outer and float(edge.length) >= 2.0:
                sharp_internal += 1
    except Exception:
        sharp_internal = 0

    return {"holes": holes[:40], "sharp_internal_edges": sharp_internal}


def _export_four_view_svg(
    shape: Any,
    svg_path: Path,
    title: str = "参数化零件工程图",
    params_schema: list[dict[str, Any]] | None = None,
) -> bool:
    """导出工业级 GB/T A3 比例四视图工程图 SVG（含尺寸标注、中心线、孔特征明细表、设计参数、多材料净重与技术要求）。"""
    import datetime
    import html
    from collections import Counter

    import numpy as np

    bb = shape.bounding_box()
    sx = round(float(bb.max.X - bb.min.X), 2)
    sy = round(float(bb.max.Y - bb.min.Y), 2)
    sz = round(float(bb.max.Z - bb.min.Z), 2)
    vol_mm3 = float(getattr(shape, "volume", 0.0) or 0.0)
    vol_cm3 = round(vol_mm3 / 1000.0, 2)
    area_cm2 = round(float(getattr(shape, "area", 0.0) or 0.0) / 100.0, 2)
    solids_cnt = len(list(shape.solids())) if hasattr(shape, "solids") else 1
    faces_cnt = len(list(shape.faces())) if hasattr(shape, "faces") else 0
    edges_cnt = len(list(shape.edges())) if hasattr(shape, "edges") else 0
    is_valid = bool(getattr(shape, "is_valid", True))
    est_wall = round((2.0 * vol_mm3) / max(float(getattr(shape, "area", 0.0) or 1.0), 1e-3), 2) if vol_mm3 > 0 else 0.0

    com = (0.0, 0.0, 0.0)
    try:
        c = shape.center()
        com = (round(float(c.X), 1), round(float(c.Y), 1), round(float(c.Z), 1))
    except Exception:
        pass

    dfm_feats = _extract_dfm_features(shape)
    holes_raw = dfm_feats.get("holes") or []
    hole_groups: Counter[tuple[float, float, float]] = Counter()
    for h in holes_raw:
        hole_groups[(round(float(h["diameter"]), 1), round(float(h["depth"]), 1), round(float(h["depth_ratio"]), 1))] += 1
    top_holes = sorted(hole_groups.items(), key=lambda kv: (-kv[1], -kv[0][0]))[:7]

    # 画布 1480 x 1020（标准 A3 横向比例），左侧四视图区 + 右侧工程信息与明细栏
    W, H = 1480, 1020
    svg_parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
        'style="background:#ffffff;font-family:\'Microsoft YaHei\',\'PingFang SC\',\'Noto Sans CJK SC\',sans-serif;">',
        "  <defs>",
        '    <marker id="dim-arr-end" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">',
        '      <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="#1d4ed8"/>',
        "    </marker>",
        '    <marker id="dim-arr-start" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="6" markerHeight="6" orient="auto">',
        '      <path d="M 10 1.5 L 0 5 L 10 8.5 z" fill="#1d4ed8"/>',
        "    </marker>",
        "  </defs>",
        # A3 双层标准图框 + 分区刻度
        f'  <rect x="12" y="12" width="{W - 24}" height="{H - 24}" fill="#ffffff" stroke="#0f172a" stroke-width="2.4"/>',
        f'  <rect x="30" y="28" width="{W - 48}" height="{H - 46}" fill="none" stroke="#0f172a" stroke-width="1.1"/>',
    ]

    # 图幅分区编号（顶部/底部 1~6，左侧 A~D）
    for col_i in range(6):
        cx_z = 30 + (W - 48) * (col_i + 0.5) / 6.0
        svg_parts.append(f'  <text x="{cx_z:.1f}" y="23" text-anchor="middle" font-size="10" fill="#475569">{col_i + 1}</text>')
        svg_parts.append(f'  <text x="{cx_z:.1f}" y="{H - 6}" text-anchor="middle" font-size="10" fill="#475569">{col_i + 1}</text>')
        if col_i > 0:
            lx = 30 + (W - 48) * col_i / 6.0
            svg_parts.append(f'  <line x1="{lx:.1f}" y1="12" x2="{lx:.1f}" y2="28" stroke="#64748b" stroke-width="0.8"/>')
            svg_parts.append(f'  <line x1="{lx:.1f}" y1="{H - 18}" x2="{lx:.1f}" y2="{H - 12}" stroke="#64748b" stroke-width="0.8"/>')
    for row_i, row_ch in enumerate(("A", "B", "C", "D")):
        cy_z = 28 + (H - 46) * (row_i + 0.5) / 4.0
        svg_parts.append(f'  <text x="21" y="{cy_z + 3:.1f}" text-anchor="middle" font-size="10" fill="#475569">{row_ch}</text>')
        if row_i > 0:
            ly = 28 + (H - 46) * row_i / 4.0
            svg_parts.append(f'  <line x1="12" y1="{ly:.1f}" x2="30" y2="{ly:.1f}" stroke="#64748b" stroke-width="0.8"/>')

    # 四视图布局（左侧 2x2 工程视图区，每个 500x456）
    views = [
        ("主视图  FRONT (XZ)", (0.0, -1.0, 0.0), (0.0, 0.0, 1.0), (42, 40, 500, 456), sx, sz, True),
        ("左视图  LEFT (YZ)", (-1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (554, 40, 500, 456), sy, sz, True),
        ("俯视图  TOP (XY)", (0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (42, 508, 500, 456), sx, sy, True),
        ("等轴测图  ISOMETRIC", (1.0, -1.0, 0.85), (0.0, 0.0, 1.0), (554, 508, 500, 456), None, None, False),
    ]

    # 复杂零件（>60 面）使用极速 B-Rep 棱边向量投影避免 OCCT HLR 超时
    use_fast_proj = faces_cnt > 60
    fast_edge_pts: Any = None
    if use_fast_proj:
        segs: list[list[tuple[float, float, float]]] = []
        for edge in list(shape.edges())[:1500]:
            try:
                elen = float(edge.length)
                if elen <= 1e-4:
                    continue
                n_s = 2 if "LINE" in str(edge.geom_type).upper() else 14
                pts3 = [(float(edge.position_at(i / (n_s - 1)).X), float(edge.position_at(i / (n_s - 1)).Y), float(edge.position_at(i / (n_s - 1)).Z)) for i in range(n_s)]
                segs.append(pts3)
            except Exception:
                continue
        fast_edge_pts = segs

    computed_scales: list[float] = []

    for label, origin, up_dir, (vx, vy, vw, vh), dim_h, dim_v, draw_dims in views:
        svg_parts.append(f'  <rect x="{vx}" y="{vy}" width="{vw}" height="{vh}" fill="#fbfdff" stroke="#cbd5e1" stroke-width="1"/>')
        svg_parts.append(f'  <rect x="{vx}" y="{vy}" width="{vw}" height="26" fill="#f1f5f9" stroke="#cbd5e1" stroke-width="1"/>')
        svg_parts.append(f'  <text x="{vx + 12}" y="{vy + 18}" font-size="12.5" font-weight="700" fill="#0f172a">{html.escape(label)}</text>')

        try:
            vis_lines: list[list[tuple[float, float]]] = []
            hid_lines: list[list[tuple[float, float]]] = []

            if use_fast_proj and fast_edge_pts is not None:
                z_ax = np.asarray(origin, dtype=np.float64)
                z_ax /= float(np.linalg.norm(z_ax))
                up_a = np.asarray(up_dir, dtype=np.float64)
                x_ax = np.cross(up_a, z_ax)
                x_ax = np.array([1.0, 0.0, 0.0]) if float(np.linalg.norm(x_ax)) < 1e-6 else x_ax / float(np.linalg.norm(x_ax))
                y_ax = np.cross(z_ax, x_ax)
                rot = np.stack([x_ax, y_ax], axis=1)  # (3, 2)
                for seg in fast_edge_pts:
                    arr = np.asarray(seg, dtype=np.float64) @ rot
                    vis_lines.append([(float(p[0]), float(p[1])) for p in arr])
            else:
                projected = shape.project_to_viewport(origin, viewport_up=up_dir)
                visible_edges = projected[0] if isinstance(projected, tuple) else projected
                hidden_edges = projected[1] if isinstance(projected, tuple) and len(projected) > 1 else []

                def _sample_edges(edges_obj: Any) -> list[list[tuple[float, float]]]:
                    polylines: list[list[tuple[float, float]]] = []
                    edge_list = list(edges_obj.edges()) if hasattr(edges_obj, "edges") else list(edges_obj or [])
                    for edge in edge_list[:700]:
                        length = float(edge.length)
                        if length <= 1e-4:
                            continue
                        samples = 2 if "LINE" in str(edge.geom_type).upper() else 16
                        pts = [(float(edge.position_at(i / (samples - 1)).X), float(edge.position_at(i / (samples - 1)).Y)) for i in range(samples)]
                        polylines.append(pts)
                    return polylines

                vis_lines = _sample_edges(visible_edges)
                hid_lines = _sample_edges(hidden_edges)

            all_pts = [pt for line in (vis_lines + hid_lines) for pt in line]
            if all_pts:
                min_x = min(p[0] for p in all_pts)
                max_x = max(p[0] for p in all_pts)
                min_y = min(p[1] for p in all_pts)
                max_y = max(p[1] for p in all_pts)
                span_x = max(max_x - min_x, 1e-3)
                span_y = max(max_y - min_y, 1e-3)
                pad_l, pad_r, pad_t, pad_b = (56.0, 62.0, 52.0, 56.0) if draw_dims else (36.0, 36.0, 44.0, 30.0)
                scale = min((vw - pad_l - pad_r) / span_x, (vh - pad_t - pad_b) / span_y)
                if draw_dims:
                    computed_scales.append(scale)
                cx_box = vx + pad_l + (vw - pad_l - pad_r) * 0.5
                cy_box = vy + pad_t + (vh - pad_t - pad_b) * 0.5
                ox = cx_box - (min_x + max_x) * 0.5 * scale
                oy = cy_box + (min_y + max_y) * 0.5 * scale

                x_left = ox + min_x * scale
                x_right = ox + max_x * scale
                y_top = oy - max_y * scale
                y_bot = oy - min_y * scale

                # 中心点划线（工程图基准线）
                if draw_dims:
                    mx = (x_left + x_right) * 0.5
                    my = (y_top + y_bot) * 0.5
                    svg_parts.append(f'  <line x1="{mx:.1f}" y1="{y_top - 10:.1f}" x2="{mx:.1f}" y2="{y_bot + 10:.1f}" stroke="#ef4444" stroke-width="0.7" stroke-dasharray="10,3,2,3" opacity="0.65"/>')
                    svg_parts.append(f'  <line x1="{x_left - 10:.1f}" y1="{my:.1f}" x2="{x_right + 10:.1f}" y2="{my:.1f}" stroke="#ef4444" stroke-width="0.7" stroke-dasharray="10,3,2,3" opacity="0.65"/>')

                for line in hid_lines:
                    pts_str = " ".join(f"{ox + x * scale:.1f},{oy - y * scale:.1f}" for x, y in line)
                    svg_parts.append(f'  <polyline points="{pts_str}" fill="none" stroke="#94a3b8" stroke-width="0.75" stroke-dasharray="4,3"/>')
                for line in vis_lines:
                    pts_str = " ".join(f"{ox + x * scale:.1f},{oy - y * scale:.1f}" for x, y in line)
                    svg_parts.append(f'  <polyline points="{pts_str}" fill="none" stroke="#0f172a" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>')

                # 视图外包尺寸标注（水平 + 垂直延伸线、箭头与精确数值）
                if draw_dims and dim_h is not None and dim_v is not None:
                    dim_y = y_bot + 24.0
                    svg_parts.append(f'  <line x1="{x_left:.1f}" y1="{y_bot + 3:.1f}" x2="{x_left:.1f}" y2="{dim_y + 5:.1f}" stroke="#2563eb" stroke-width="0.8"/>')
                    svg_parts.append(f'  <line x1="{x_right:.1f}" y1="{y_bot + 3:.1f}" x2="{x_right:.1f}" y2="{dim_y + 5:.1f}" stroke="#2563eb" stroke-width="0.8"/>')
                    svg_parts.append(f'  <line x1="{x_left + 2:.1f}" y1="{dim_y:.1f}" x2="{x_right - 2:.1f}" y2="{dim_y:.1f}" stroke="#1d4ed8" stroke-width="1.0" marker-start="url(#dim-arr-start)" marker-end="url(#dim-arr-end)"/>')
                    svg_parts.append(f'  <rect x="{(x_left + x_right) * 0.5 - 26:.1f}" y="{dim_y - 13:.1f}" width="52" height="14" fill="#fbfdff"/>')
                    svg_parts.append(f'  <text x="{(x_left + x_right) * 0.5:.1f}" y="{dim_y - 2:.1f}" text-anchor="middle" font-size="11.5" font-weight="600" fill="#1d4ed8">{dim_h:g}</text>')

                    dim_x = x_right + 24.0
                    svg_parts.append(f'  <line x1="{x_right + 3:.1f}" y1="{y_top:.1f}" x2="{dim_x + 5:.1f}" y2="{y_top:.1f}" stroke="#2563eb" stroke-width="0.8"/>')
                    svg_parts.append(f'  <line x1="{x_right + 3:.1f}" y1="{y_bot:.1f}" x2="{dim_x + 5:.1f}" y2="{y_bot:.1f}" stroke="#2563eb" stroke-width="0.8"/>')
                    svg_parts.append(f'  <line x1="{dim_x:.1f}" y1="{y_top + 2:.1f}" x2="{dim_x:.1f}" y2="{y_bot - 2:.1f}" stroke="#1d4ed8" stroke-width="1.0" marker-start="url(#dim-arr-start)" marker-end="url(#dim-arr-end)"/>')
                    my_d = (y_top + y_bot) * 0.5
                    svg_parts.append(f'  <text x="{dim_x + 6:.1f}" y="{my_d + 4:.1f}" font-size="11.5" font-weight="600" fill="#1d4ed8">{dim_v:g}</text>')

                # 视图右上角显示本视图比例
                ratio_txt = f"1:{round(3.78 / max(scale, 1e-3), 1)}" if scale < 3.78 else f"{round(scale / 3.78, 1)}:1"
                svg_parts.append(f'  <text x="{vx + vw - 10}" y="{vy + 18}" text-anchor="end" font-size="10.5" fill="#475569">参考比例 {ratio_txt}</text>')
        except Exception:
            svg_parts.append(f'  <text x="{vx + vw / 2}" y="{vy + vh / 2}" text-anchor="middle" font-size="12" fill="#94a3b8">投影视图不可用</text>')

    # ================= 右侧工程数据、孔特征明细表、参数表、技术要求与 GB/T 标题栏 =================
    rx, rw = 1066, 386
    svg_parts.append(f'  <rect x="{rx}" y="40" width="{rw}" height="924" fill="#f8fafc" stroke="#0f172a" stroke-width="1.2"/>')

    y_cur = 40

    def _section_header(sec_title: str) -> None:
        nonlocal y_cur
        svg_parts.append(f'  <rect x="{rx}" y="{y_cur}" width="{rw}" height="24" fill="#1e293b"/>')
        svg_parts.append(f'  <text x="{rx + 10}" y="{y_cur + 16}" font-size="12" font-weight="700" fill="#ffffff">{html.escape(sec_title)}</text>')
        y_cur += 24

    # 模块 1：几何与质量明细
    _section_header("一、几何规格与质量核算")
    blank_str = f"{math.ceil(sx + 6)} × {math.ceil(sy + 6)} × {math.ceil(sz + 6)} mm"
    geo_rows = [
        ("外包总尺寸 (X×Y×Z)", f"{sx} × {sy} × {sz} mm"),
        ("推荐机加毛坯 (+6mm)", blank_str),
        ("净体积 / 总表面积", f"{vol_cm3} cm³  /  {area_cm2} cm²"),
        ("估算等效壁厚", f"{est_wall} mm"),
        ("质心坐标 (Cx,Cy,Cz)", f"({com[0]}, {com[1]}, {com[2]}) mm"),
        ("B-Rep 拓扑统计", f"{solids_cnt} 实体 / {faces_cnt} 面 / {edges_cnt} 边"),
        ("水密校验 (BRepCheck)", "PASS 有效封闭实体" if is_valid else "WARN 需复核"),
    ]
    for idx_r, (k_txt, v_txt) in enumerate(geo_rows):
        bg = "#ffffff" if idx_r % 2 == 0 else "#f1f5f9"
        svg_parts.append(f'  <rect x="{rx}" y="{y_cur}" width="{rw}" height="22" fill="{bg}" stroke="#e2e8f0" stroke-width="0.6"/>')
        svg_parts.append(f'  <text x="{rx + 10}" y="{y_cur + 15}" font-size="11" fill="#475569">{html.escape(k_txt)}</text>')
        svg_parts.append(f'  <text x="{rx + rw - 10}" y="{y_cur + 15}" text-anchor="end" font-size="11" font-weight="600" fill="#0f172a">{html.escape(v_txt)}</text>')
        y_cur += 22

    # 模块 2：多材料理论净重对照表
    _section_header("二、常用材料估算净重对照")
    mats = [
        ("45号钢 (7.85)", vol_cm3 * 7.85),
        ("6061铝 (2.70)", vol_cm3 * 2.70),
        ("304不锈钢 (7.93)", vol_cm3 * 7.93),
        ("POM赛钢 (1.41)", vol_cm3 * 1.41),
    ]
    for row_pair in (mats[:2], mats[2:]):
        svg_parts.append(f'  <rect x="{rx}" y="{y_cur}" width="{rw}" height="24" fill="#ffffff" stroke="#e2e8f0" stroke-width="0.6"/>')
        svg_parts.append(f'  <line x1="{rx + rw / 2:.1f}" y1="{y_cur}" x2="{rx + rw / 2:.1f}" y2="{y_cur + 24}" stroke="#e2e8f0" stroke-width="0.8"/>')
        for c_i, (m_name, grams) in enumerate(row_pair):
            w_str = f"{grams / 1000:.2f} kg" if grams >= 1000 else f"{grams:.1f} g"
            cx_cell = rx + c_i * (rw / 2)
            svg_parts.append(f'  <text x="{cx_cell + 8:.1f}" y="{y_cur + 16}" font-size="10.5" fill="#475569">{html.escape(m_name)}</text>')
            svg_parts.append(f'  <text x="{cx_cell + rw / 2 - 8:.1f}" y="{y_cur + 16}" text-anchor="end" font-size="11" font-weight="700" fill="#0369a1">{w_str}</text>')
        y_cur += 24

    # 模块 3：自动识别孔特征明细表（Hole Table）
    _section_header(f"三、圆柱孔特征明细表（共 {len(holes_raw)} 处）")
    if top_holes:
        svg_parts.append(f'  <rect x="{rx}" y="{y_cur}" width="{rw}" height="20" fill="#e2e8f0"/>')
        svg_parts.append(f'  <text x="{rx + 10}" y="{y_cur + 14}" font-size="10.5" font-weight="600" fill="#334155">数量 × 孔径</text>')
        svg_parts.append(f'  <text x="{rx + 205}" y="{y_cur + 14}" font-size="10.5" font-weight="600" fill="#334155">深度 (mm)</text>')
        svg_parts.append(f'  <text x="{rx + rw - 10}" y="{y_cur + 14}" text-anchor="end" font-size="10.5" font-weight="600" fill="#334155">深径比 L/D</text>')
        y_cur += 20
        for idx_h, ((dia, dep, ratio), cnt) in enumerate(top_holes):
            bg = "#ffffff" if idx_h % 2 == 0 else "#f8fafc"
            warn_col = "#dc2626" if ratio > 5.0 else "#0f172a"
            svg_parts.append(f'  <rect x="{rx}" y="{y_cur}" width="{rw}" height="20" fill="{bg}" stroke="#e2e8f0" stroke-width="0.5"/>')
            svg_parts.append(f'  <text x="{rx + 10}" y="{y_cur + 14}" font-size="10.5" font-weight="600" fill="#0f172a">{cnt} × Ø{dia:g} mm</text>')
            svg_parts.append(f'  <text x="{rx + 205}" y="{y_cur + 14}" font-size="10.5" fill="#334155">{dep:g} mm</text>')
            svg_parts.append(f'  <text x="{rx + rw - 10}" y="{y_cur + 14}" text-anchor="end" font-size="10.5" font-weight="600" fill="{warn_col}">{ratio:g}:1</text>')
            y_cur += 20
    else:
        svg_parts.append(f'  <rect x="{rx}" y="{y_cur}" width="{rw}" height="24" fill="#ffffff" stroke="#e2e8f0" stroke-width="0.5"/>')
        svg_parts.append(f'  <text x="{rx + 10}" y="{y_cur + 16}" font-size="10.5" fill="#64748b">未检测到标准圆柱孔特征</text>')
        y_cur += 24

    # 模块 4：关键设计参数（PARAMS 表，自动填充剩余高度）
    schema_items = list(params_schema or [])
    if schema_items and y_cur < 660:
        max_rows = max(2, min(len(schema_items), (675 - y_cur - 24) // 19))
        _section_header(f"四、关键设计参数（前 {max_rows}/{len(schema_items)} 项）")
        for idx_p, item in enumerate(schema_items[:max_rows]):
            bg = "#ffffff" if idx_p % 2 == 0 else "#f1f5f9"
            lbl = str(item.get("label") or item.get("name") or "")[:18]
            val = item.get("value")
            unit = str(item.get("unit") or "")
            svg_parts.append(f'  <rect x="{rx}" y="{y_cur}" width="{rw}" height="19" fill="{bg}" stroke="#e2e8f0" stroke-width="0.5"/>')
            svg_parts.append(f'  <text x="{rx + 10}" y="{y_cur + 13.5}" font-size="10.5" fill="#334155">{html.escape(lbl)}</text>')
            svg_parts.append(f'  <text x="{rx + rw - 10}" y="{y_cur + 13.5}" text-anchor="end" font-size="10.5" font-weight="600" fill="#0f172a">{html.escape(f"{val} {unit}".strip())}</text>')
            y_cur += 19

    # 模块 5：通用机加工技术要求（固定在标题栏上方）
    tech_y = 708
    svg_parts.append(f'  <rect x="{rx}" y="{tech_y}" width="{rw}" height="24" fill="#1e293b"/>')
    svg_parts.append(f'  <text x="{rx + 10}" y="{tech_y + 16}" font-size="12" font-weight="700" fill="#ffffff">技术要求（GB/T 参考）</text>')
    notes = [
        "1. 未注线性公差按 GB/T 1804-m（中等级），形位公差按 GB/T 1184-K。",
        "2. 锐边去毛刺飞边，未注倒角 C0.5~C1.0，内直角按刀具圆角清根。",
        "3. 未注机加工表面粗糙度 Ra 3.2，精密配合孔及止口 Ra 1.6。",
        "4. 加工前请以配套导出 STEP 无损模型核对基准面与装配公差。",
    ]
    svg_parts.append(f'  <rect x="{rx}" y="{tech_y + 24}" width="{rw}" height="96" fill="#ffffff" stroke="#cbd5e1" stroke-width="0.8"/>')
    for n_i, n_txt in enumerate(notes):
        svg_parts.append(f'  <text x="{rx + 10}" y="{tech_y + 44 + n_i * 21}" font-size="10.3" fill="#1e293b">{html.escape(n_txt)}</text>')

    # 模块 6：右下角标准 GB/T 工程标题栏（含第一角投影符号）
    tb_y = 834
    svg_parts.extend(
        [
            f'  <rect x="{rx}" y="{tb_y}" width="{rw}" height="130" fill="#ffffff" stroke="#0f172a" stroke-width="1.6"/>',
            f'  <line x1="{rx}" y1="{tb_y + 44}" x2="{rx + rw}" y2="{tb_y + 44}" stroke="#0f172a" stroke-width="1.0"/>',
            f'  <line x1="{rx}" y1="{tb_y + 88}" x2="{rx + rw}" y2="{tb_y + 88}" stroke="#0f172a" stroke-width="1.0"/>',
            f'  <line x1="{rx + 190}" y1="{tb_y + 44}" x2="{rx + 190}" y2="{tb_y + 130}" stroke="#0f172a" stroke-width="1.0"/>',
            f'  <line x1="{rx + 295}" y1="{tb_y + 44}" x2="{rx + 295}" y2="{tb_y + 130}" stroke="#0f172a" stroke-width="1.0"/>',
            f'  <text x="{rx + 10}" y="{tb_y + 16}" font-size="9.5" fill="#64748b">零件名称 / PART NAME</text>',
            f'  <text x="{rx + 10}" y="{tb_y + 36}" font-size="14" font-weight="700" fill="#0f172a">{html.escape(title[:26])}</text>',
            f'  <text x="{rx + 10}" y="{tb_y + 60}" font-size="9.5" fill="#64748b">制图系统</text>',
            f'  <text x="{rx + 10}" y="{tb_y + 78}" font-size="11.5" font-weight="600" fill="#0f172a">工艺智核 Text-to-CAD</text>',
            f'  <text x="{rx + 200}" y="{tb_y + 60}" font-size="9.5" fill="#64748b">单位 / UNIT</text>',
            f'  <text x="{rx + 200}" y="{tb_y + 78}" font-size="12" font-weight="700" fill="#0f172a">mm</text>',
            f'  <text x="{rx + 305}" y="{tb_y + 60}" font-size="9.5" fill="#64748b">图幅</text>',
            f'  <text x="{rx + 305}" y="{tb_y + 78}" font-size="12" font-weight="700" fill="#0f172a">A3</text>',
            f'  <text x="{rx + 10}" y="{tb_y + 104}" font-size="9.5" fill="#64748b">出图日期</text>',
            f'  <text x="{rx + 10}" y="{tb_y + 122}" font-size="11.5" font-weight="600" fill="#0f172a">{datetime.date.today().isoformat()}</text>',
            f'  <text x="{rx + 200}" y="{tb_y + 104}" font-size="9.5" fill="#64748b">视角 / 投影</text>',
            f'  <text x="{rx + 200}" y="{tb_y + 122}" font-size="11" font-weight="600" fill="#0f172a">第一角投影</text>',
            # 第一角投影国标几何符号（梯形 + 同心圆）
            f'  <polygon points="{rx + 312},{tb_y + 106} {rx + 334},{tb_y + 100} {rx + 334},{tb_y + 124} {rx + 312},{tb_y + 118}" fill="none" stroke="#0f172a" stroke-width="1.2"/>',
            f'  <circle cx="{rx + 358}" cy="{tb_y + 112}" r="11" fill="none" stroke="#0f172a" stroke-width="1.2"/>',
            f'  <circle cx="{rx + 358}" cy="{tb_y + 112}" r="5.5" fill="none" stroke="#0f172a" stroke-width="1.2"/>',
            f'  <line x1="{rx + 307}" y1="{tb_y + 112}" x2="{rx + 373}" y2="{tb_y + 112}" stroke="#ef4444" stroke-width="0.7" stroke-dasharray="5,2,1.5,2"/>',
            "</svg>",
        ]
    )
    svg_path.write_text("\n".join(svg_parts), encoding="utf-8")
    return svg_path.is_file() and svg_path.stat().st_size > 0


def _render_inspection_png(
    shape: Any,
    png_path: Path,
    title: str = "4-View Inspection",
    mesh: dict[str, Any] | None = None,
) -> bool:
    """无头极速渲染 1200x840 四视图着色工程图 PNG（NumPy 向量投影 + PIL 画家算法，~0.25s，永不因复杂曲面 HLR 超时）。"""
    try:
        import numpy as np
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        return False

    img = Image.new("RGB", (1200, 840), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    bb = shape.bounding_box()
    sx = round(float(bb.max.X - bb.min.X), 2)
    sy = round(float(bb.max.Y - bb.min.Y), 2)
    sz = round(float(bb.max.Z - bb.min.Z), 2)

    font = None
    for font_candidate in (
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        try:
            if Path(font_candidate).is_file():
                font = ImageFont.truetype(font_candidate, 14)
                break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()

    mesh_data = mesh if mesh is not None else _tessellate_for_threejs(shape, max_triangles=24000)
    raw_verts = mesh_data.get("vertices") or []
    raw_edges = mesh_data.get("edges") or []
    verts = np.asarray(raw_verts, dtype=np.float32).reshape(-1, 3) if raw_verts else np.zeros((0, 3), dtype=np.float32)
    n_tris = len(verts) // 3
    tris = verts[: n_tris * 3].reshape(n_tris, 3, 3) if n_tris > 0 else np.zeros((0, 3, 3), dtype=np.float32)
    # 超过 14,000 三角面时均匀抽样，确保 4 视图总渲染耗时恒定 < 0.4s
    if len(tris) > 14000:
        stride = max(1, len(tris) // 14000)
        tris = tris[::stride]

    edge_pts = (
        np.asarray(raw_edges, dtype=np.float32).reshape(-1, 2, 3)
        if len(raw_edges) >= 6
        else np.zeros((0, 2, 3), dtype=np.float32)
    )
    if len(edge_pts) > 6000:
        edge_pts = edge_pts[:: max(1, len(edge_pts) // 6000)]

    draw.rectangle([10, 10, 1189, 829], outline=(30, 41, 59), width=2)
    views = [
        ("FRONT (XZ)", (0.0, -1.0, 0.0), (0.0, 0.0, 1.0), (24, 24, 560, 360)),
        ("LEFT (YZ)", (-1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (612, 24, 560, 360)),
        ("TOP (XY)", (0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (24, 404, 560, 360)),
        ("ISOMETRIC", (1.0, -1.0, 0.85), (0.0, 0.0, 1.0), (612, 404, 560, 360)),
    ]

    light_cam = np.array([0.35, 0.45, 0.82], dtype=np.float32)
    light_cam /= float(np.linalg.norm(light_cam))

    for label, view_vec, up_vec, (vx, vy, vw, vh) in views:
        draw.rectangle([vx, vy, vx + vw, vy + vh], fill=(248, 250, 252), outline=(203, 213, 225), width=1)
        draw.text((vx + 10, vy + 8), label, fill=(15, 23, 42), font=font)
        if len(tris) == 0:
            continue

        z_ax = np.asarray(view_vec, dtype=np.float32)
        z_ax /= float(np.linalg.norm(z_ax))
        up_a = np.asarray(up_vec, dtype=np.float32)
        x_ax = np.cross(up_a, z_ax)
        if float(np.linalg.norm(x_ax)) < 1e-5:
            x_ax = np.array([1.0, 0.0, 0.0], dtype=np.float32)
        else:
            x_ax /= float(np.linalg.norm(x_ax))
        y_ax = np.cross(z_ax, x_ax)
        rot = np.stack([x_ax, y_ax, z_ax], axis=1)  # (3, 3)

        t_cam = tris @ rot  # (N, 3, 3)
        e1 = t_cam[:, 1, :] - t_cam[:, 0, :]
        e2 = t_cam[:, 2, :] - t_cam[:, 0, :]
        normals = np.cross(e1, e2)
        norms = np.linalg.norm(normals, axis=1, keepdims=True)
        valid_mask = (norms[:, 0] > 1e-9) & (normals[:, 2] > -0.05)
        if not np.any(valid_mask):
            valid_mask = norms[:, 0] > 1e-9
        t_vis = t_cam[valid_mask]
        n_vis = normals[valid_mask] / np.maximum(norms[valid_mask], 1e-9)

        all_xy = t_cam[:, :, :2].reshape(-1, 2)
        min_x, min_y = float(all_xy[:, 0].min()), float(all_xy[:, 1].min())
        max_x, max_y = float(all_xy[:, 0].max()), float(all_xy[:, 1].max())
        scale = min((vw - 64) / max(max_x - min_x, 1e-3), (vh - 76) / max(max_y - min_y, 1e-3))
        ox = vx + vw * 0.5 - (min_x + max_x) * 0.5 * scale
        oy = vy + (vh + 16) * 0.5 + (min_y + max_y) * 0.5 * scale

        # 画家算法按深度从远到近绘制漫反射着色三角面
        depths = t_vis[:, :, 2].mean(axis=1)
        order = np.argsort(depths)
        t_sorted = t_vis[order]
        intensity = np.clip(np.abs(n_vis[order] @ light_cam), 0.25, 1.0)

        px = ox + t_sorted[:, :, 0] * scale
        py = oy - t_sorted[:, :, 1] * scale
        for idx_t in range(len(t_sorted)):
            shade = float(intensity[idx_t])
            r = int(135 + 88 * shade)
            g = int(162 + 72 * shade)
            b = int(190 + 55 * shade)
            draw.polygon(
                [
                    (float(px[idx_t, 0]), float(py[idx_t, 0])),
                    (float(px[idx_t, 1]), float(py[idx_t, 1])),
                    (float(px[idx_t, 2]), float(py[idx_t, 2])),
                ],
                fill=(r, g, b),
            )

        # 叠加清晰的 B-Rep 特征棱边
        if len(edge_pts) > 0:
            e_cam = edge_pts @ rot  # (M, 2, 3)
            ex0 = ox + e_cam[:, 0, 0] * scale
            ey0 = oy - e_cam[:, 0, 1] * scale
            ex1 = ox + e_cam[:, 1, 0] * scale
            ey1 = oy - e_cam[:, 1, 1] * scale
            for idx_e in range(len(e_cam)):
                draw.line(
                    [(float(ex0[idx_e]), float(ey0[idx_e])), (float(ex1[idx_e]), float(ey1[idx_e]))],
                    fill=(28, 42, 62),
                    width=1,
                )

    draw.rectangle([24, 780, 1172, 816], fill=(241, 245, 249), outline=(100, 116, 139), width=1)
    safe_title = title.strip()[:48]
    draw.text((36, 790), f"BBOX: {sx} x {sy} x {sz} mm  |  {safe_title}", fill=(15, 23, 42), font=font)
    img.save(str(png_path), format="PNG")
    return png_path.is_file() and png_path.stat().st_size > 0


def _apply_xcaf_metadata(shape: Any, part_name: str) -> None:
    """为 B-Rep 实体/装配子件写入 XCAF 零件名称与工业色标，避免 SolidWorks 打开显示默认译名。"""
    try:
        from build123d import Color

        clean_name = (part_name or "MachiningPart").strip()[:60] or "MachiningPart"
        if not getattr(shape, "label", None):
            shape.label = clean_name
        palette = [
            Color(0.22, 0.52, 0.74),
            Color(0.20, 0.62, 0.54),
            Color(0.82, 0.54, 0.20),
            Color(0.55, 0.45, 0.80),
            Color(0.75, 0.36, 0.48),
        ]
        children = list(getattr(shape, "children", None) or [])
        if len(children) > 1:
            for idx, child in enumerate(children):
                if not getattr(child, "label", None):
                    child.label = f"{clean_name}_Part{idx + 1}"
                if getattr(child, "color", None) is None:
                    child.color = palette[idx % len(palette)]
        elif getattr(shape, "color", None) is None:
            shape.color = palette[0]
    except Exception:
        pass


def _export_dxf_top_projection(shape: Any, dxf_path: Path) -> bool:
    """导出俯视（XY 平面）2D 工程轮廓 DXF；失败时优雅兜底。"""
    try:
        from build123d import ExportDXF

        projected = shape.project_to_viewport((0, 0, 1), viewport_up=(0, 1, 0))
        visible_edges = projected[0] if isinstance(projected, tuple) else projected
        exporter = ExportDXF()
        exporter.add_shape(visible_edges)
        exporter.write(str(dxf_path))
        return dxf_path.is_file() and dxf_path.stat().st_size > 0
    except Exception:
        try:
            import ezdxf

            doc = ezdxf.new("R2010")
            msp = doc.modelspace()
            for edge in list(shape.edges())[:1000]:
                length = float(edge.length)
                if length <= 1e-5:
                    continue
                samples = 2 if "LINE" in str(edge.geom_type).upper() else 16
                pts = [edge.position_at(i / (samples - 1)) for i in range(samples)]
                for k in range(len(pts) - 1):
                    p0, p1 = pts[k], pts[k + 1]
                    if abs(float(p0.X - p1.X)) + abs(float(p0.Y - p1.Y)) > 1e-4:
                        msp.add_line((float(p0.X), float(p0.Y)), (float(p1.X), float(p1.Y)))
            doc.saveas(str(dxf_path))
            return dxf_path.is_file() and dxf_path.stat().st_size > 0
        except Exception:
            return False


def _safe_import(
    name: str,
    globals: Any = None,
    locals: Any = None,
    fromlist: Any = (),
    level: int = 0,
) -> Any:
    if level != 0:
        raise ImportError("安全策略禁止相对导入")
    root = name.split(".")[0]
    if root not in _ALLOWED_IMPORTS:
        raise ImportError(f"安全策略禁止导入模块：{name!r}")
    return __import__(name, globals, locals, fromlist, level)


def _ensure_machining_cad_alias() -> Any:
    """将 machining_unified.text_to_cad.machining_cad 注册为顶层别名 machining_cad。"""
    if "machining_cad" not in sys.modules:
        from machining_unified.text_to_cad import machining_cad as _mc

        sys.modules["machining_cad"] = _mc
    return sys.modules["machining_cad"]


def _eval_user_shape(code: str, param_overrides: dict[str, Any]) -> tuple[Any, list[dict[str, Any]], dict[str, Any]]:
    mc_mod = _ensure_machining_cad_alias()
    safe_builtins = {k: v for k, v in vars(builtins).items() if k not in _FORBIDDEN_CALLS}
    safe_builtins["__import__"] = _safe_import

    namespace: dict[str, Any] = {
        "__builtins__": safe_builtins,
        "__name__": "__cad_script__",
        "math": math,
        "machining_cad": mc_mod,
    }

    # 隔离用户脚本的 stdout，防止 print() 污染常驻 worker 的 JSON-RPC 通道
    with contextlib.redirect_stdout(io.StringIO()):
        exec(compile(code, "<cad_model.py>", "exec"), namespace)  # noqa: S102
        raw_params = namespace.get("PARAMS")
        params_schema = _normalize_params_schema(raw_params)

        resolved_params: dict[str, Any] = {item["name"]: item["value"] for item in params_schema}
        for key, val in param_overrides.items():
            if key in resolved_params:
                schema_item = next((x for x in params_schema if x["name"] == key), None)
                if schema_item and schema_item["type"] == "int":
                    resolved_params[key] = int(round(float(val)))
                    schema_item["value"] = resolved_params[key]
                elif schema_item and schema_item["type"] == "bool":
                    resolved_params[key] = bool(val)
                    schema_item["value"] = resolved_params[key]
                else:
                    resolved_params[key] = float(val)
                    if schema_item:
                        schema_item["value"] = resolved_params[key]
            else:
                resolved_params[key] = val

        shape_obj: Any = None
        build_fn = namespace.get("build")
        if callable(build_fn):
            shape_obj = build_fn(resolved_params)
        else:
            for candidate_name in ("result", "part", "model", "assembly", "solid"):
                if candidate_name in namespace:
                    shape_obj = namespace[candidate_name]
                    break

    shape = _unwrap_shape(shape_obj)
    if shape is None:
        raise ValueError("脚本未返回有效的 build123d 几何体（请定义 def build(params) 并返回 Part/Compound）")
    return shape, params_schema, resolved_params


def run_build(request_path: Path, result_path: Path) -> None:
    req = json.loads(request_path.read_text(encoding="utf-8"))
    code: str = str(req.get("code") or "")
    param_overrides: dict[str, Any] = dict(req.get("params") or {})
    output_dir = Path(req["output_dir"])
    action: str = str(req.get("action") or "build")
    include_dxf: bool = bool(req.get("include_dxf", False))
    output_dir.mkdir(parents=True, exist_ok=True)

    ast_err = validate_code_ast(code)
    if ast_err:
        result_path.write_text(
            json.dumps({"ok": False, "error": ast_err, "traceback": ast_err}, ensure_ascii=False),
            encoding="utf-8",
        )
        return

    import build123d
    from build123d import Unit, export_brep, export_step, export_stl

    part_name = str(req.get("part_name") or "MachiningPart")
    render_png = bool(req.get("render_inspection_png", False))
    preview_only = bool(req.get("preview_only", False))

    try:
        shape, params_schema, resolved_params = _eval_user_shape(code, param_overrides)

        if action == "export_dxf":
            dxf_path = output_dir / "model.dxf"
            ok_dxf = _export_dxf_top_projection(shape, dxf_path)
            result_path.write_text(
                json.dumps({"ok": ok_dxf, "error": None if ok_dxf else "DXF 投影导出失败"}, ensure_ascii=False),
                encoding="utf-8",
            )
            return

        if action == "export_drawing_svg":
            svg_path = output_dir / "drawing.svg"
            title = str(req.get("title") or "参数化零件工程图")
            ok_svg = _export_four_view_svg(shape, svg_path, title=title, params_schema=params_schema)
            result_path.write_text(
                json.dumps({"ok": ok_svg, "error": None if ok_svg else "四视图工程图生成失败"}, ensure_ascii=False),
                encoding="utf-8",
            )
            return

        if action == "render_inspection_png":
            png_path = output_dir / "inspection_4view.png"
            ok_png = _render_inspection_png(shape, png_path, title=part_name)
            result_path.write_text(
                json.dumps({"ok": ok_png, "error": None if ok_png else "四视图 PNG 渲染失败"}, ensure_ascii=False),
                encoding="utf-8",
            )
            return

        # 工业级第 1 层：UnifySameDomain 碎面合并 + ShapeFix_Shape 拓扑微小缝隙修复
        faces_before_clean = len(list(shape.faces())) if hasattr(shape, "faces") else 0
        unified_same_domain = False
        shape_fixed = False
        try:
            if hasattr(shape, "clean"):
                cleaned = shape.clean()
                if cleaned is not None and bool(getattr(cleaned, "is_valid", True)):
                    shape = cleaned
                    unified_same_domain = True
        except Exception:
            unified_same_domain = False

        try:
            if not bool(getattr(shape, "is_valid", True)) and hasattr(shape, "wrapped"):
                from nanocct.ShapeFix import ShapeFix_Shape

                fixer = ShapeFix_Shape(shape.wrapped)
                fixer.Perform()
                fixed_topo = fixer.Shape()
                if fixed_topo is not None:
                    candidate = type(shape)(fixed_topo)
                    if bool(getattr(candidate, "is_valid", False)):
                        shape = candidate
                        shape_fixed = True
        except Exception:
            shape_fixed = False

        # 工业级第 3 层：写入 XCAF 零件名称与颜色编码
        _apply_xcaf_metadata(shape, part_name)

        bb = shape.bounding_box()
        size_x = float(bb.max.X - bb.min.X)
        size_y = float(bb.max.Y - bb.min.Y)
        size_z = float(bb.max.Z - bb.min.Z)
        if max(size_x, size_y, size_z) <= 1e-6:
            raise ValueError("生成的几何体尺寸为空（外包盒为 0），请检查建模参数与布尔运算")

        volume = float(getattr(shape, "volume", 0.0) or 0.0)
        area = float(getattr(shape, "area", 0.0) or 0.0)
        is_valid = bool(shape.is_valid) if hasattr(shape, "is_valid") else True
        solids = len(list(shape.solids())) if hasattr(shape, "solids") else 0
        faces = len(list(shape.faces())) if hasattr(shape, "faces") else 0
        edges = len(list(shape.edges())) if hasattr(shape, "edges") else 0
        vertices = len(list(shape.vertices())) if hasattr(shape, "vertices") else 0

        com = [0.0, 0.0, 0.0]
        try:
            c = shape.center()
            com = [round(float(c.X), 2), round(float(c.Y), 2), round(float(c.Z), 2)]
        except Exception:
            pass

        step_path = output_dir / "model.step"
        stl_path = output_dir / "model.stl"
        brep_path = output_dir / "model.brep"
        dxf_path = output_dir / "model.dxf"
        mesh_path = output_dir / "mesh.json"
        png_path = output_dir / "inspection_4view.png"

        # 每次重算后清除旧衍生缓存，避免下载到过期尺寸
        dxf_path.unlink(missing_ok=True)
        (output_dir / "drawing.svg").unlink(missing_ok=True)
        png_path.unlink(missing_ok=True)

        if preview_only:
            # 预览/精算分离：滑块调参阶段跳过磁盘 STEP/STL/BREP 导出，点击下载/查重时再按需导出
            step_path.unlink(missing_ok=True)
            stl_path.unlink(missing_ok=True)
            brep_path.unlink(missing_ok=True)
            has_step = True
            has_stl = True
            has_dxf = True
        else:
            export_step(shape, str(step_path), unit=Unit.MM, write_pcurves=True)
            export_stl(shape, str(stl_path), tolerance=max(max(size_x, size_y, size_z) * 0.001, 0.02))
            try:
                export_brep(shape, str(brep_path), binary=True, triangulation=True)
            except Exception:
                pass
            has_step = step_path.is_file()
            has_stl = stl_path.is_file()
            has_dxf = _export_dxf_top_projection(shape, dxf_path) if include_dxf else has_step
        mesh = _tessellate_for_threejs(shape)
        mesh_path.write_text(json.dumps(mesh), encoding="utf-8")

        if not preview_only and render_png:
            _render_inspection_png(shape, png_path, title=part_name, mesh=mesh)

        dfm_feats = _extract_dfm_features(shape)
        interferences = _detect_assembly_interferences(shape) if solids > 1 else []
        geometry_audit = _extract_geometry_audit_facts(shape)
        metrics = {
            "is_valid": is_valid,
            "unit": "MM",
            "part_label": str(getattr(shape, "label", "") or part_name),
            "unified_same_domain": unified_same_domain,
            "shape_fixed": shape_fixed,
            "faces_before_clean": faces_before_clean,
            "bbox_mm": {
                "x": round(size_x, 2),
                "y": round(size_y, 2),
                "z": round(size_z, 2),
            },
            "volume_mm3": round(volume, 2),
            "surface_area_mm2": round(area, 2),
            "solids": solids,
            "faces": faces,
            "edges": edges,
            "vertices": vertices,
            "center_of_mass_mm": com,
            "holes": dfm_feats["holes"],
            "sharp_internal_edges": dfm_feats["sharp_internal_edges"],
            "interferences": interferences,
            "interference_count": len(interferences),
            "geometry_audit": geometry_audit,
            "build123d_version": getattr(build123d, "__version__", "unknown"),
        }

        payload = {
            "ok": True,
            "params_schema": params_schema,
            "resolved_params": resolved_params,
            "metrics": metrics,
            "exports": {
                "step": has_step,
                "stl": has_stl,
                "dxf": has_dxf,
                "py": True,
            },
        }
        result_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 - 子进程沙箱边界，需要完整捕获并返回堆栈供 LLM 自愈
        tb = traceback.format_exc()
        result_path.write_text(
            json.dumps(
                {
                    "ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                    "traceback": tb[-3000:],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )


def _serve_worker_loop() -> None:
    """常驻预热 Worker 主循环：启动时一次性导入 build123d 与 machining_cad，随后逐条处理任务。"""
    import build123d  # noqa: F401 - 预热 OpenCASCADE/nanocct 内核

    _ensure_machining_cad_alias()

    sys.stdout.write(json.dumps({"ready": True}) + "\n")
    sys.stdout.flush()

    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        try:
            job = json.loads(text)
            if job.get("cmd") == "quit":
                break
            run_build(Path(job["req_path"]), Path(job["res_path"]))
            sys.stdout.write(json.dumps({"done": True}) + "\n")
            sys.stdout.flush()
        except Exception as exc:  # noqa: BLE001
            sys.stdout.write(json.dumps({"done": False, "error": str(exc)}) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "--worker":
        _serve_worker_loop()
    elif len(sys.argv) == 3:
        run_build(Path(sys.argv[1]), Path(sys.argv[2]))
    else:
        sys.exit(2)
