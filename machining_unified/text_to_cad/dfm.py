"""可制造性预检（DFM Preflight Check）与几何健康体检（Pillar 1 & Pillar 4）。

基于 build123d / OpenCASCADE B-Rep 提取的精确拓扑与几何事实，输出：
- 综合可制造性评分（0~100）与状态（pass / warn / fail）；
- 逐项工程体检结论：实体连通性（拦截悬空碎片）、B-Rep 拓扑有效性、
  最小壁厚/细长比变形风险、深孔深径比告警、CNC 内直角圆角建议。
"""

from __future__ import annotations

from typing import Any

# 用户提示词里包含这些词时，多实体（solids > 1）视为合理的装配体而非悬空碎片
_ASSEMBLY_KEYWORDS = ("装配", "套件", "多零件", "分体", "组合体", "盖子", "上盖", "下壳", "assembly", "kit")


def is_assembly_intent(prompt: str | None) -> bool:
    if not prompt:
        return False
    lower = prompt.lower()
    return any(kw in lower for kw in _ASSEMBLY_KEYWORDS)


def evaluate_dfm(metrics: dict[str, Any], prompt: str | None = None) -> dict[str, Any]:
    """根据 B-Rep 指标与特征统计生成结构化 DFM 工艺体检报告。"""
    checks: list[dict[str, str]] = []
    score = 100

    is_valid = bool(metrics.get("is_valid", True))
    solids = int(metrics.get("solids") or 0)
    bbox = metrics.get("bbox_mm") or {}
    dims = sorted([float(bbox.get("x") or 0.0), float(bbox.get("y") or 0.0), float(bbox.get("z") or 0.0)])
    min_dim, mid_dim, max_dim = dims[0], dims[1], dims[2]
    volume = float(metrics.get("volume_mm3") or 0.0)
    area = float(metrics.get("surface_area_mm2") or 0.0)

    # 1. B-Rep 拓扑流形有效性
    if is_valid:
        checks.append(
            {
                "code": "BREP_VALID",
                "level": "pass",
                "title": "B-Rep 实体拓扑有效",
                "detail": "封闭流形几何通过 OpenCASCADE 有效性检验，可直接导出 STEP 用于 CAM/CAE。",
            }
        )
    else:
        score -= 35
        checks.append(
            {
                "code": "BREP_INVALID",
                "level": "fail",
                "title": "B-Rep 拓扑存在自相交或未缝合面",
                "detail": "建议缩小倒角/圆角半径或避免布尔减法共面，以免导入下游 CAD 报错。",
            }
        )

    # 2. 实体连通性检查（捕获悬空碎片/未贴合特征）
    assembly_ok = is_assembly_intent(prompt)
    if solids == 1:
        checks.append(
            {
                "code": "SINGLE_SOLID",
                "level": "pass",
                "title": "单一连通实体",
                "detail": "所有特征均与主体可靠融合，无悬空碎片。",
            }
        )
    elif solids > 1:
        if assembly_ok:
            checks.append(
                {
                    "code": "MULTI_SOLID_ASSEMBLY",
                    "level": "pass",
                    "title": f"多零件装配体（共 {solids} 个独立实体）",
                    "detail": "可在 3D 视口拖动「爆炸视图」滑块查看各子件装配关系。",
                }
            )
        else:
            score -= 25
            checks.append(
                {
                    "code": "DISCONNECTED_SOLIDS",
                    "level": "warn",
                    "title": f"检测到 {solids} 个分离实体（可能存在悬空特征）",
                    "detail": "若本意为单个零件，请检查加强筋/凸台是否与主体重叠贴合。",
                }
            )
    else:
        score -= 40
        checks.append(
            {
                "code": "NO_SOLID",
                "level": "fail",
                "title": "未检测到封闭三维实体",
                "detail": "当前结果可能仅为壳面或线框，无法用于实体加工或 3D 打印。",
            }
        )

    # 2.5 装配体零件两两实体干涉检测（OCCT 精确布尔交集）
    if solids > 1:
        interferences = list(metrics.get("interferences") or [])
        if interferences:
            severe = [c for c in interferences if float(c.get("volume_mm3") or 0.0) >= 10.0]
            score -= 35 if severe else 15
            top_desc = "；".join(
                f"{c.get('part_a')} ↔ {c.get('part_b')}（重叠 {float(c.get('volume_mm3') or 0.0):.1f} mm³）"
                for c in interferences[:5]
            )
            if len(interferences) > 5:
                top_desc += f" 等共 {len(interferences)} 处"
            checks.append(
                {
                    "code": "ASSEMBLY_INTERFERENCE",
                    "level": "fail" if severe else "warn",
                    "title": f"检测到 {len(interferences)} 处装配体实体穿模干涉",
                    "detail": f"以下零件发生实体重叠，请调整装配坐标或补开避让腔：{top_desc}。",
                }
            )
        else:
            checks.append(
                {
                    "code": "ASSEMBLY_INTERFERENCE_OK",
                    "level": "pass",
                    "title": "装配体实体干涉检查通过",
                    "detail": "所有独立子零件之间无实体穿模重叠。",
                }
            )

    # 3. 薄壁 / 细长比变形风险（采用 2*V/A 估算平均等效壁厚 + 外包细长比）
    est_thickness = (2.0 * volume / area) if area > 1e-3 else min_dim
    if est_thickness < 1.5 and min_dim > 0:
        score -= 15
        checks.append(
            {
                "code": "THIN_WALL",
                "level": "warn",
                "title": f"等效壁厚偏薄（约 {est_thickness:.2f} mm）",
                "detail": "CNC 金属铣削建议壁厚 >= 1.5mm，3D 打印建议 >= 1.2mm，以防加工振刀或变形。",
            }
        )
    elif max_dim > 0 and min_dim > 0 and (max_dim / min_dim) > 25.0:
        score -= 10
        checks.append(
            {
                "code": "HIGH_ASPECT_RATIO",
                "level": "warn",
                "title": f"细长比偏高（{max_dim / min_dim:.1f}:1）",
                "detail": "薄片或细长轴类件在装夹铣削/车削时易产生弹性变形，建议增加工艺筋或中心架支撑。",
            }
        )
    else:
        checks.append(
            {
                "code": "WALL_STIFFNESS_OK",
                "level": "pass",
                "title": f"结构刚性与壁厚合理（等效壁厚约 {est_thickness:.1f} mm）",
                "detail": "满足常规 CNC 切削与增材制造的最小壁厚要求。",
            }
        )

    # 4. 孔特征深径比检查（由 _runner 提取 cylindrical_holes）
    holes = list(metrics.get("holes") or [])
    deep_holes = [h for h in holes if float(h.get("depth_ratio") or 0.0) > 5.0]
    if deep_holes:
        worst = max(deep_holes, key=lambda x: float(x.get("depth_ratio") or 0.0))
        score -= 10
        checks.append(
            {
                "code": "DEEP_HOLE_RATIO",
                "level": "warn",
                "title": f"存在深径比 > 5 的深孔（Ø{worst['diameter']}mm，深径比 {worst['depth_ratio']}）",
                "detail": "普通麻花钻深径比超过 5 倍易排屑困难或偏斜，建议加大孔径或减小孔深。",
            }
        )
    elif holes:
        checks.append(
            {
                "code": "HOLES_OK",
                "level": "pass",
                "title": f"检测到 {len(holes)} 处圆柱孔特征，深径比均在常规范围",
                "detail": "标准钻削/镗削刀具即可加工。",
            }
        )

    # 4.5 残缺圆柱孔检测（孔位压在槽壁或边缘导致半圆台阶孔，易断钻头/无法密封）
    partial_holes = list((metrics.get("geometry_audit") or {}).get("partial_holes") or [])
    if partial_holes:
        score -= 15
        p_desc = "；".join(
            f"Ø{p.get('diameter_mm')}mm @({p['center_xy'][0]},{p['center_xy'][1]}) 完整度 {int(round(float(p.get('completeness') or 0) * 100))}%"
            for p in partial_holes[:4]
        )
        checks.append(
            {
                "code": "PARTIAL_BROKEN_HOLES",
                "level": "warn",
                "title": f"检测到 {len(partial_holes)} 处被槽壁/边缘切残的非完整圆柱孔",
                "detail": f"以下孔位与槽壁或外缘冲突，钻削易偏斜断刀且影响密封：{p_desc}。",
            }
        )

    # 5. CNC 内锐角提醒（由 _runner 统计平面内折角边数量）
    sharp_internal = int(metrics.get("sharp_internal_edges") or 0)
    if sharp_internal > 0:
        score -= 5
        checks.append(
            {
                "code": "INTERNAL_SHARP_CORNERS",
                "level": "warn",
                "title": f"存在 {sharp_internal} 处内直角棱边（CNC 铣削提示）",
                "detail": "立铣刀为圆柱形，无法直接铣出 R=0 内直角；若采用 CNC 铣削，建议加 R2~R5 内圆角或改线切割。",
            }
        )

    score = max(0, min(100, score))
    if any(c["level"] == "fail" for c in checks):
        status = "fail"
    elif any(c["level"] == "warn" for c in checks):
        status = "warn"
    else:
        status = "pass"

    return {
        "score": score,
        "status": status,
        "est_wall_thickness_mm": round(est_thickness, 2),
        "checks": checks,
    }
