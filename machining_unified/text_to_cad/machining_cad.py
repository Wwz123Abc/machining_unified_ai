"""工艺智核高阶机械特征库（machining_cad）。

在 build123d / OpenCASCADE 之上封装经过工程验证的高阶机械特征与标准件原语：
- 真实渐开线直齿轮（spur_gear）
- 国标带颈/平焊法兰盘（gb_flange）
- 工业 T 型槽工作台/槽板（t_slot_profile）
- 参数化翅片散热器（heatsink_base）
- 防悬空三角加强筋（rib_plate）
- 内置 GB/T 5277/70.1 查表的国标沉头/过孔底板（metric_bolt_pattern_plate）
- 内置深沟球轴承表的立式轴承座（pillow_block_housing）
- 带退刀槽与 GB/T 1095 平键槽的多段阶梯轴（stepped_shaft_with_keyway）

设计原则：
1. 所有函数均做安全参数钳制，拖动滑块到边界值时也不会触发 OCCT 拓扑崩溃；
2. 返回标准 build123d Part/Solid，可直接与 Box/Cylinder/fillet/Mode.SUBTRACT 自由布尔组合；
3. 已加入沙箱模块白名单，LLM 可直接 `from machining_cad import *` 一行调用。
"""

from __future__ import annotations

import math
from typing import Sequence

from build123d import (
    Align,
    Axis,
    Box,
    BuildLine,
    BuildPart,
    BuildSketch,
    CounterBoreHole,
    Cylinder,
    GeomType,
    GridLocations,
    Locations,
    Mode,
    Part,
    Plane,
    PolarLocations,
    Polyline,
    Rectangle,
    RectangleRounded,
    SortBy,
    chamfer,
    extrude,
    make_face,
)

# GB/T 5277 过孔 & GB/T 70.1 内六角圆柱头螺钉沉头尺寸表 (mm)
GB_METRIC_BOLTS: dict[str, dict[str, float]] = {
    "M3": {"clearance": 3.4, "cb_dia": 6.0, "cb_depth": 3.5},
    "M4": {"clearance": 4.5, "cb_dia": 8.0, "cb_depth": 4.5},
    "M5": {"clearance": 5.5, "cb_dia": 9.5, "cb_depth": 5.5},
    "M6": {"clearance": 6.6, "cb_dia": 11.0, "cb_depth": 6.5},
    "M8": {"clearance": 9.0, "cb_dia": 14.5, "cb_depth": 8.5},
    "M10": {"clearance": 11.0, "cb_dia": 17.5, "cb_depth": 10.5},
    "M12": {"clearance": 13.5, "cb_dia": 20.0, "cb_depth": 12.5},
    "M16": {"clearance": 17.5, "cb_dia": 26.0, "cb_depth": 16.5},
    "M20": {"clearance": 22.0, "cb_dia": 33.0, "cb_depth": 20.5},
}

# 常用深沟球轴承尺寸表 (内径 d, 外径 D, 宽度 B)，单位 mm
GB_BEARINGS: dict[str, dict[str, float]] = {
    "6004": {"d": 20.0, "D": 42.0, "B": 12.0},
    "6005": {"d": 25.0, "D": 47.0, "B": 12.0},
    "6006": {"d": 30.0, "D": 55.0, "B": 13.0},
    "6201": {"d": 12.0, "D": 32.0, "B": 10.0},
    "6202": {"d": 15.0, "D": 35.0, "B": 11.0},
    "6203": {"d": 17.0, "D": 40.0, "B": 12.0},
    "6204": {"d": 20.0, "D": 47.0, "B": 14.0},
    "6205": {"d": 25.0, "D": 52.0, "B": 15.0},
    "6206": {"d": 30.0, "D": 62.0, "B": 16.0},
    "6207": {"d": 35.0, "D": 72.0, "B": 17.0},
    "6208": {"d": 40.0, "D": 80.0, "B": 18.0},
    "6305": {"d": 25.0, "D": 62.0, "B": 17.0},
}


def lookup_metric_bolt(spec: str) -> dict[str, float]:
    """按规格名（如 'M8'）查国标螺栓过孔与沉头尺寸，未知规格默认回退 M8。"""
    key = str(spec or "M8").strip().upper()
    return dict(GB_METRIC_BOLTS.get(key, GB_METRIC_BOLTS["M8"]))


def lookup_bearing(code: str) -> dict[str, float]:
    """按轴承代号（如 '6205'）查深沟球轴承外径/内径/宽度，未知代号默认回退 6205。"""
    key = str(code or "6205").strip()
    return dict(GB_BEARINGS.get(key, GB_BEARINGS["6205"]))


def spur_gear(
    module: float = 2.0,
    teeth: int = 24,
    face_width: float = 16.0,
    bore_diameter: float = 16.0,
    hub_diameter: float = 0.0,
    hub_height: float = 0.0,
    keyway_width: float = 0.0,
    keyway_depth: float = 0.0,
    pressure_angle: float = 20.0,
) -> Part:
    """生成数学精确的渐开线直齿轮（支持中心孔、轮毂凸台与平键槽）。"""
    m = max(0.5, float(module))
    z = max(8, min(120, int(round(teeth))))
    fw = max(2.0, float(face_width))
    alpha = math.radians(max(14.5, min(25.0, float(pressure_angle))))

    r_pitch = m * z / 2.0
    r_base = r_pitch * math.cos(alpha)
    r_tip = r_pitch + 1.0 * m
    r_root = max(2.0, r_pitch - 1.25 * m)

    # 渐开线展开角函数 inv(phi) = tan(phi) - phi
    inv_alpha = math.tan(alpha) - alpha
    half_tooth_angle = math.pi / (2.0 * z) + inv_alpha

    # 沿渐开线采样 6 个点生成单齿右侧/左侧平滑齿廓
    def _involute_point(r: float, sign: float, base_theta: float) -> tuple[float, float]:
        if r <= r_base:
            ang = base_theta + sign * half_tooth_angle
            return (r * math.cos(ang), r * math.sin(ang))
        phi = math.acos(min(1.0, r_base / r))
        inv_phi = math.tan(phi) - phi
        ang = base_theta + sign * (half_tooth_angle - inv_phi)
        return (r * math.cos(ang), r * math.sin(ang))

    r_start = max(r_root, r_base)
    radii = [r_start + (r_tip - r_start) * i / 5.0 for i in range(6)]

    pts: list[tuple[float, float]] = []
    pitch_step = 2.0 * math.pi / z
    for k in range(z):
        theta = k * pitch_step
        # 齿根左过渡点
        a_root_l = theta - (half_tooth_angle + 0.12 * pitch_step)
        pts.append((r_root * math.cos(a_root_l), r_root * math.sin(a_root_l)))
        # 左侧渐开线（从根到顶）
        for r in radii:
            pts.append(_involute_point(r, -1.0, theta))
        # 右侧渐开线（从顶到根）
        for r in reversed(radii):
            pts.append(_involute_point(r, 1.0, theta))
        # 齿根右过渡点
        a_root_r = theta + (half_tooth_angle + 0.12 * pitch_step)
        pts.append((r_root * math.cos(a_root_r), r_root * math.sin(a_root_r)))

    with BuildPart() as part:
        with BuildSketch(Plane.XY):
            with BuildLine():
                Polyline(*pts, close=True)
            make_face()
        extrude(amount=fw)

        # 可选轮毂凸台
        hh = max(0.0, float(hub_height))
        hd = float(hub_diameter)
        if hh > 0.5 and hd > 2.0:
            r_hub = min(hd / 2.0, r_root - 0.5)
            if r_hub > 2.0:
                with Locations((0, 0, fw - 0.5)):
                    Cylinder(radius=r_hub, height=hh + 0.5, align=(Align.CENTER, Align.CENTER, Align.MIN))

        # 可选中心孔与平键槽
        bd = float(bore_diameter)
        if bd > 1.0:
            r_bore = min(bd / 2.0, r_root - 2.0)
            if r_bore > 0.5:
                total_h = fw + hh + 2.0
                with Locations((0, 0, -1.0)):
                    Cylinder(
                        radius=r_bore,
                        height=total_h,
                        align=(Align.CENTER, Align.CENTER, Align.MIN),
                        mode=Mode.SUBTRACT,
                    )
                kw = float(keyway_width)
                kd = float(keyway_depth)
                if kw > 0.5 and kd > 0.3 and (r_bore + kd) < (r_root - 1.0):
                    with Locations((r_bore + kd / 2.0 - 0.5, 0, -1.0)):
                        Box(
                            kd + 1.0,
                            min(kw, r_bore * 1.4),
                            total_h,
                            align=(Align.CENTER, Align.CENTER, Align.MIN),
                            mode=Mode.SUBTRACT,
                        )

    return part.part


def gb_flange(
    outer_diameter: float = 120.0,
    bore_diameter: float = 45.0,
    thickness: float = 16.0,
    bolt_circle_diameter: float = 92.0,
    bolt_hole_diameter: float = 11.0,
    bolt_count: int = 6,
    hub_diameter: float = 68.0,
    hub_height: float = 18.0,
    chamfer_size: float = 1.5,
) -> Part:
    """生成国标带颈/平焊法兰盘（严格保留用户显式尺寸，几何冲突时显式报错而不静默篡改）。"""
    d_out = float(outer_diameter)
    d_bore = float(bore_diameter)
    t = float(thickness)
    d_bcd = float(bolt_circle_diameter)
    d_bolt = float(bolt_hole_diameter)
    h_hub = float(hub_height)
    d_hub = float(hub_diameter)
    n_bolts = int(round(float(bolt_count)))
    ch = float(chamfer_size)

    if d_out <= 0:
        raise ValueError(f"法兰外径必须大于 0（当前={d_out} mm）")
    if t <= 0:
        raise ValueError(f"法兰厚度必须大于 0（当前={t} mm）")
    if d_bore <= 0 or d_bore >= d_out:
        raise ValueError(f"中心孔径（{d_bore} mm）必须大于 0 且小于外径（{d_out} mm）")
    if h_hub < 0:
        raise ValueError(f"凸台高度不能为负数（当前={h_hub} mm）")
    if d_bolt <= 0:
        raise ValueError(f"螺栓孔径必须大于 0（当前={d_bolt} mm）")
    if n_bolts < 1:
        raise ValueError(f"螺栓孔数量必须不少于 1（当前={n_bolts}）")
    if ch < 0:
        raise ValueError(f"倒角尺寸不能为负数（当前={ch} mm）")

    r_out = d_out / 2.0
    r_bore = d_bore / 2.0
    r_bolt = d_bolt / 2.0
    r_bcd = d_bcd / 2.0
    has_hub = h_hub > 0.0
    r_hub = d_hub / 2.0 if has_hub else r_bore

    if has_hub:
        if r_hub <= r_bore:
            raise ValueError(f"凸台外径（{d_hub} mm）必须大于中心孔径（{d_bore} mm）")
        if r_hub >= r_out:
            raise ValueError(f"凸台外径（{d_hub} mm）必须小于法兰外径（{d_out} mm）")

    # 校验螺栓孔分布圆与内侧（凸台或中心孔）及外缘的几何干涉，禁止静默挪动分布圆
    inner_limit = r_hub if has_hub else r_bore
    if r_bcd - r_bolt <= inner_limit:
        inner_label = f"凸台外径 {d_hub} mm" if has_hub else f"中心孔径 {d_bore} mm"
        raise ValueError(
            f"参数冲突：螺栓分布圆直径 {d_bcd} mm（孔内缘半径 {r_bcd - r_bolt:.2f} mm）"
            f"与{inner_label}（半径 {inner_limit:.2f} mm）发生干涉，请增大分布圆或减小凸台/孔径"
        )
    if r_bcd + r_bolt >= r_out:
        raise ValueError(
            f"参数冲突：螺栓分布圆直径 {d_bcd} mm（孔外缘半径 {r_bcd + r_bolt:.2f} mm）"
            f"超出法兰外径 {d_out} mm（半径 {r_out:.2f} mm）"
        )
    if n_bolts >= 2:
        chord_dist = 2.0 * r_bcd * math.sin(math.pi / n_bolts)
        if chord_dist <= d_bolt:
            raise ValueError(
                f"参数冲突：{n_bolts} 个 Ø{d_bolt} mm 螺栓孔在分布圆 Ø{d_bcd} mm 上相邻孔距仅 {chord_dist:.2f} mm，彼此重叠干涉"
            )
    if ch > 0.0 and ch >= t * 0.49:
        raise ValueError(f"参数冲突：外缘倒角 {ch} mm 过大，超过法兰厚度 {t} mm 允许范围")

    with BuildPart() as part:
        Cylinder(radius=r_out, height=t, align=(Align.CENTER, Align.CENTER, Align.MIN))
        if has_hub:
            overlap = min(0.5, t * 0.5)
            with Locations((0, 0, t - overlap)):
                Cylinder(radius=r_hub, height=h_hub + overlap, align=(Align.CENTER, Align.CENTER, Align.MIN))
        with Locations((0, 0, -1.0)):
            Cylinder(radius=r_bore, height=t + h_hub + 3.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)
        with Locations((0, 0, -1.0)):
            with PolarLocations(radius=r_bcd, count=n_bolts):
                Cylinder(radius=r_bolt, height=t + 3.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

        if ch > 0.0:
            outer_circles = part.edges().filter_by(GeomType.CIRCLE).sort_by(SortBy.RADIUS)[-2:]
            if outer_circles:
                chamfer(outer_circles, length=ch)

    return part.part


def heatsink_base(
    length: float = 90.0,
    width: float = 60.0,
    base_thickness: float = 6.0,
    fin_height: float = 22.0,
    fin_thickness: float = 2.5,
    fin_count: int = 9,
    mount_hole_diameter: float = 4.5,
) -> Part:
    """生成参数化翅片散热器底座（自动防止翅片重叠与悬空）。"""
    L = max(20.0, float(length))
    W = max(20.0, float(width))
    bt = max(2.0, float(base_thickness))
    fh = max(3.0, float(fin_height))
    n = max(2, min(40, int(round(fin_count))))
    ft = min(max(1.0, float(fin_thickness)), (L / n) * 0.75)

    with BuildPart() as part:
        Box(L, W, bt, align=(Align.CENTER, Align.CENTER, Align.MIN))
        spacing = (L - ft) / max(1, n - 1)
        with Locations((0, 0, bt - 0.5)):
            with GridLocations(spacing, 0, n, 1):
                Box(ft, W, fh + 0.5, align=(Align.CENTER, Align.CENTER, Align.MIN))

        hd = float(mount_hole_diameter)
        if hd > 1.0 and L > 30.0 and W > 30.0:
            dx = L / 2.0 - max(hd * 1.3, 6.0)
            dy = W / 2.0 - max(hd * 1.3, 6.0)
            with Locations((dx, dy, -1.0), (-dx, dy, -1.0), (dx, -dy, -1.0), (-dx, -dy, -1.0)):
                Cylinder(radius=hd / 2.0, height=bt + fh + 3.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

    return part.part


def rib_plate(length: float = 35.0, height: float = 35.0, thickness: float = 6.0, embed: float = 0.5) -> Part:
    """生成在 X-Z 平面内的防悬空三角加强筋（自动向 -X/-Z 嵌入 embed mm 避免分离实体）。"""
    L = max(4.0, float(length))
    H = max(4.0, float(height))
    T = max(1.5, float(thickness))
    e = max(0.0, float(embed))

    with BuildPart() as part:
        with BuildSketch(Plane.XZ):
            with BuildLine():
                Polyline((-e, -e), (L, -e), (-e, H), close=True)
            make_face()
        extrude(amount=T / 2.0, both=True)
    return part.part


def t_slot_profile(
    length: float = 160.0,
    width: float = 100.0,
    height: float = 28.0,
    slot_top_width: float = 10.0,
    slot_bottom_width: float = 18.0,
    slot_neck_depth: float = 8.0,
    slot_total_depth: float = 16.0,
    slot_count: int = 2,
) -> Part:
    """生成工业机械 T 型槽工作台/夹具槽板（沿 X 轴贯通）。"""
    L = max(30.0, float(length))
    W = max(30.0, float(width))
    H = max(12.0, float(height))
    n = max(1, min(8, int(round(slot_count))))

    bw = min(max(6.0, float(slot_bottom_width)), (W / n) * 0.72)
    tw = min(max(3.0, float(slot_top_width)), bw - 2.0)
    td = min(max(6.0, float(slot_total_depth)), H - 4.0)
    nd = min(max(2.0, float(slot_neck_depth)), td - 3.0)

    spacing = W / n
    y_centers = [-W / 2.0 + spacing * (i + 0.5) for i in range(n)]

    with BuildPart() as part:
        Box(L, W, H, align=(Align.CENTER, Align.CENTER, Align.MIN))
        for yc in y_centers:
            # 顶部窄颈槽
            with Locations((0, yc, H - nd)):
                Box(L + 2.0, tw, nd + 1.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)
            # 底部宽 T 腔
            with Locations((0, yc, H - td)):
                Box(L + 2.0, bw, td - nd + 0.5, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

    return part.part


def metric_bolt_pattern_plate(
    length: float = 120.0,
    width: float = 80.0,
    thickness: float = 14.0,
    bolt_spec: str = "M8",
    hole_type: str = "counterbore",
    corner_radius: float = 8.0,
    margin: float = 15.0,
    center_hole_diameter: float = 0.0,
) -> Part:
    """生成内置 GB/T 5277 & GB/T 70.1 查表的四角国标螺栓安装底板。"""
    L = max(30.0, float(length))
    W = max(30.0, float(width))
    T = max(4.0, float(thickness))
    bolt = lookup_metric_bolt(bolt_spec)
    cr = min(max(0.0, float(corner_radius)), min(L, W) * 0.3)
    m = max(bolt["cb_dia"] * 0.65, min(float(margin), min(L, W) * 0.3))

    with BuildPart() as part:
        with BuildSketch():
            if cr > 0.5:
                RectangleRounded(L, W, radius=cr)
            else:
                Rectangle(L, W)
        extrude(amount=T)

        dx = L / 2.0 - m
        dy = W / 2.0 - m
        if dx > 2.0 and dy > 2.0:
            if hole_type == "counterbore" and T > bolt["cb_depth"] + 2.0:
                with Locations(part.faces().sort_by(Axis.Z)[-1]):
                    with Locations((dx, dy), (-dx, dy), (dx, -dy), (-dx, -dy)):
                        CounterBoreHole(
                            radius=bolt["clearance"] / 2.0,
                            counter_bore_radius=bolt["cb_dia"] / 2.0,
                            counter_bore_depth=bolt["cb_depth"],
                        )
            else:
                with Locations((dx, dy, -1.0), (-dx, dy, -1.0), (dx, -dy, -1.0), (-dx, -dy, -1.0)):
                    Cylinder(
                        radius=bolt["clearance"] / 2.0,
                        height=T + 2.0,
                        align=(Align.CENTER, Align.CENTER, Align.MIN),
                        mode=Mode.SUBTRACT,
                    )

        chd = float(center_hole_diameter)
        if chd > 2.0 and chd < min(L, W) - 10.0:
            with Locations((0, 0, -1.0)):
                Cylinder(radius=chd / 2.0, height=T + 2.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

    return part.part


def pillow_block_housing(
    bearing_code: str = "6205",
    base_length: float = 140.0,
    base_width: float = 42.0,
    base_height: float = 16.0,
    center_height: float = 55.0,
    wall_thickness: float = 14.0,
    mount_bolt: str = "M10",
) -> Part:
    """按常用深沟球轴承代号（如 6205）自动匹配轴承外径生成的立式轴承座。"""
    brg = lookup_bearing(bearing_code)
    bolt = lookup_metric_bolt(mount_bolt)
    r_bore = brg["D"] / 2.0
    r_outer = r_bore + max(6.0, float(wall_thickness))
    W = max(float(base_width), brg["B"] + 10.0)
    bh = max(8.0, float(base_height))
    ch = max(float(center_height), bh + r_bore + 6.0)
    L = max(float(base_length), r_outer * 2.0 + bolt["clearance"] * 4.0 + 16.0)

    with BuildPart() as part:
        Box(L, W, bh, align=(Align.CENTER, Align.CENTER, Align.MIN))
        with Locations((0, 0, bh - 0.5)):
            Box(r_outer * 2.0, W, ch - bh + 0.5, align=(Align.CENTER, Align.CENTER, Align.MIN))
        with Locations(Plane.XZ.offset(-W / 2.0)):
            with Locations((0, ch)):
                Cylinder(radius=r_outer, height=W, align=(Align.CENTER, Align.CENTER, Align.MIN))
        with Locations(Plane.XZ.offset(-W / 2.0 - 1.0)):
            with Locations((0, ch)):
                Cylinder(radius=r_bore, height=W + 2.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

        mx = max(r_outer + bolt["clearance"] * 0.8 + 4.0, L / 2.0 - 16.0)
        if mx < L / 2.0 - bolt["clearance"] * 0.6:
            with Locations((mx, 0, -1.0), (-mx, 0, -1.0)):
                Cylinder(
                    radius=bolt["clearance"] / 2.0,
                    height=bh + 2.0,
                    align=(Align.CENTER, Align.CENTER, Align.MIN),
                    mode=Mode.SUBTRACT,
                )

    return part.part


def stepped_shaft_with_keyway(
    sections: Sequence[tuple[float, float]] = ((28.0, 50.0), (42.0, 80.0), (28.0, 50.0)),
    keyway_section: int = 0,
    keyway_width: float = 8.0,
    keyway_depth: float = 4.0,
    relief_groove: bool = True,
    end_chamfer: float = 1.5,
) -> Part:
    """生成带退刀槽（Relief Groove）与平键槽的多段阶梯轴（沿 X 轴）。

    sections: [(直径 mm, 长度 mm), ...]
    """
    secs = [(max(6.0, float(d)), max(8.0, float(l))) for d, l in (sections or ((28.0, 50.0), (42.0, 80.0), (28.0, 50.0)))]

    with BuildPart() as part:
        x_cursor = 0.0
        sec_ranges: list[tuple[float, float, float]] = []
        for idx, (dia, length) in enumerate(secs):
            r = dia / 2.0
            overlap = 0.2 if idx > 0 else 0.0
            with Locations(Plane.YZ.offset(x_cursor - overlap)):
                Cylinder(radius=r, height=length + overlap, align=(Align.CENTER, Align.CENTER, Align.MIN))
            sec_ranges.append((x_cursor, x_cursor + length, r))
            x_cursor += length

        # 阶梯根部退刀槽（当相邻轴径差 >= 6mm 时在小轴根部切 2.5mm 宽、1mm 深退刀槽）
        if relief_groove and len(sec_ranges) > 1:
            for idx in range(len(sec_ranges) - 1):
                x0_a, x1_a, ra = sec_ranges[idx]
                x0_b, x1_b, rb = sec_ranges[idx + 1]
                if abs(ra - rb) >= 3.0:
                    gw = 2.5
                    gd = min(1.2, min(ra, rb) * 0.12)
                    if ra < rb and (x1_a - x0_a) > 12.0:
                        gx = x1_a - gw
                        r_small = ra
                    elif rb < ra and (x1_b - x0_b) > 12.0:
                        gx = x0_b
                        r_small = rb
                    else:
                        continue
                    with Locations(Plane.YZ.offset(gx)):
                        Cylinder(
                            radius=r_small + 1.0,
                            height=gw,
                            align=(Align.CENTER, Align.CENTER, Align.MIN),
                            mode=Mode.SUBTRACT,
                        )
                        Cylinder(
                            radius=r_small - gd,
                            height=gw + 0.4,
                            align=(Align.CENTER, Align.CENTER, Align.MIN),
                        )

        # 平键槽
        if keyway_width > 0.5 and keyway_depth > 0.3 and 0 <= keyway_section < len(sec_ranges):
            kx0, kx1, kr = sec_ranges[keyway_section]
            kl = max(10.0, (kx1 - kx0) * 0.65)
            kw = min(float(keyway_width), kr * 0.9)
            kd = min(float(keyway_depth), kr * 0.45)
            with Locations(((kx0 + kx1) * 0.5, 0, kr - kd)):
                Box(kl, kw, kd + 4.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

        # 两端轴头倒角
        ch = float(end_chamfer)
        if ch > 0.1:
            total_l = x_cursor
            end_circles = [
                e
                for e in part.edges().filter_by(GeomType.CIRCLE)
                if abs(float(e.center().X)) < 0.15 or abs(float(e.center().X) - total_l) < 0.15
            ]
            if end_circles:
                chamfer(end_circles, length=min(ch, min(sec_ranges[0][2], sec_ranges[-1][2]) * 0.15))

    return part.part


def cut_clearance(host: Any, cutter: Any, clearance: float = 0.2) -> Any:
    """装配体防穿模辅助函数：按每个插入子件自身中心微扩 clearance (mm) 后从宿主零件中扣除避让孔/腔。

    - 支持 cutter 为单个 Solid/Part 或包含多个销/螺栓的 Compound；
    - 每个独立 Solid 绕自身包围盒中心扩大，绝不偏移多销/多孔阵列的位置；
    - 保留 host 原有的 label 属性。
    """
    if host is None or cutter is None:
        return host
    orig_label = getattr(host, "label", "")
    clr = max(0.0, float(clearance))

    try:
        solids = list(cutter.solids()) if hasattr(cutter, "solids") else [cutter]
    except Exception:
        solids = [cutter]
    if not solids:
        return host

    result = host
    for sol in solids:
        try:
            hbb = result.bounding_box()
            sbb = sol.bounding_box()
            # 快速 AABB 过滤：不相交的子件直接跳过
            if (
                float(hbb.max.X) < float(sbb.min.X) - clr
                or float(hbb.min.X) > float(sbb.max.X) + clr
                or float(hbb.max.Y) < float(sbb.min.Y) - clr
                or float(hbb.min.Y) > float(sbb.max.Y) + clr
                or float(hbb.max.Z) < float(sbb.min.Z) - clr
                or float(hbb.min.Z) > float(sbb.max.Z) + clr
            ):
                continue

            tool = sol
            if clr > 1e-4:
                dx = max(float(sbb.max.X - sbb.min.X), 1e-3)
                dy = max(float(sbb.max.Y - sbb.min.Y), 1e-3)
                dz = max(float(sbb.max.Z - sbb.min.Z), 1e-3)
                cx = (float(sbb.min.X) + float(sbb.max.X)) * 0.5
                cy = (float(sbb.min.Y) + float(sbb.max.Y)) * 0.5
                cz = (float(sbb.min.Z) + float(sbb.max.Z)) * 0.5
                sx = (dx + 2.0 * clr) / dx
                sy = (dy + 2.0 * clr) / dy
                sz = (dz + 2.0 * clr) / dz
                try:
                    # 优先沿各轴围绕自身中心精确放大；若非均匀缩放受限则退化为最大轴等比缩放
                    moved = sol.translate((-cx, -cy, -cz))
                    expanded = moved.scale((sx, sy, sz))
                    tool = expanded.translate((cx, cy, cz))
                except Exception:
                    try:
                        s_uni = max(sx, sy, sz)
                        tool = sol.translate((-cx, -cy, -cz)).scale(s_uni).translate((cx, cy, cz))
                    except Exception:
                        tool = sol
            cut_res = result - tool
            if cut_res is not None and bool(getattr(cut_res, "is_valid", True)):
                result = cut_res
            else:
                fallback = result - sol
                if fallback is not None and bool(getattr(fallback, "is_valid", True)):
                    result = fallback
        except Exception:
            try:
                fallback = result - sol
                if fallback is not None:
                    result = fallback
            except Exception:
                continue

    if orig_label:
        try:
            result.label = orig_label
        except Exception:
            pass
    return result


def split_sleeve(
    outer_diameter: float = 16.0,
    inner_diameter: float = 12.0,
    length: float = 18.0,
    opening_angle_deg: float = 60.0,
) -> Part:
    """生成同轴等厚开口卷筒 / 开口卡环（扇形圆柱布尔切除，严格保证有效非零实体，底面位于 Z=0）。"""
    od = max(2.0, float(outer_diameter))
    id_val = max(0.5, min(float(inner_diameter), od - 0.6))
    h = max(0.5, float(length))
    ang = max(5.0, min(300.0, float(opening_angle_deg)))

    r_out = od / 2.0
    r_in = id_val / 2.0
    half_rad = math.radians(ang / 2.0)
    cut_r = r_out * 2.5

    # 构造以 +X 方向为对称轴的扇形切除楔体（覆盖 opening_angle_deg）
    # 分多段逼近保证大开口角（> 120°）也能精确切除
    n_seg = max(2, int(math.ceil(ang / 30.0)))
    pts: list[tuple[float, float]] = [(0.0, 0.0)]
    for i in range(n_seg + 1):
        theta = -half_rad + (2.0 * half_rad) * (i / n_seg)
        pts.append((cut_r * math.cos(theta), cut_r * math.sin(theta)))

    with BuildPart() as part:
        Cylinder(radius=r_out, height=h, align=(Align.CENTER, Align.CENTER, Align.MIN))
        with Locations((0.0, 0.0, -1.0)):
            Cylinder(
                radius=r_in,
                height=h + 2.0,
                align=(Align.CENTER, Align.CENTER, Align.MIN),
                mode=Mode.SUBTRACT,
            )
        with BuildSketch(Plane.XY.offset(-1.0)):
            with BuildLine():
                Polyline(*pts, close=True)
            make_face()
        extrude(amount=h + 2.0, mode=Mode.SUBTRACT)

    return part.part


def l_bent_rod(
    diameter: float = 6.0,
    straight_length: float = 64.0,
    bend_radius: float = 4.0,
    horizontal_length: float = 20.0,
) -> Part:
    """生成精确 90° L 形弯杆（解析圆柱 + 90° 圆环体弯头 + 水平圆柱精准切点融合）。

    几何关系严格满足：
    - 竖直直杆：沿 Z 轴从 Z=0 到 Z=straight_length，轴心 (0, 0, z)；
    - 90° 圆环弯头：弯曲半径 bend_radius，圆心 (bend_radius, 0, straight_length)；
    - 水平直杆：沿 +X 方向从 X=bend_radius 到 X=bend_radius+horizontal_length，轴心高度 Z = straight_length + bend_radius。
    """
    from build123d import Circle, Pos, Rot, revolve

    d = max(0.5, float(diameter))
    r_rod = d / 2.0
    h_straight = max(1.0, float(straight_length))
    # 弯曲中心线半径须大于杆半径，防止内侧自相交
    r_bend = max(r_rod + 0.3, float(bend_radius))
    l_horiz = max(1.0, float(horizontal_length))

    with BuildPart() as part:
        # 1. 竖直直杆（Z: 0 -> h_straight）
        Cylinder(radius=r_rod, height=h_straight, align=(Align.CENTER, Align.CENTER, Align.MIN))
        # 2. 90° 解析圆环弯头（将 Z=h_straight 处的圆绕轴 (bend_radius, 0, h_straight) 沿 +Y 方向旋转 90°）
        with BuildSketch(Plane.XY.offset(h_straight)):
            Circle(r_rod)
        revolve(axis=Axis((r_bend, 0.0, h_straight), (0.0, 1.0, 0.0)), revolution_arc=90.0)
        # 3. 水平直杆（X: r_bend -> r_bend + l_horiz，中心高度 Z = h_straight + r_bend）
        with Locations(Pos(r_bend, 0.0, h_straight + r_bend) * Rot(0.0, 90.0, 0.0)):
            Cylinder(radius=r_rod, height=l_horiz, align=(Align.CENTER, Align.CENTER, Align.MIN))

    return part.part


__all__ = [
    "GB_BEARINGS",
    "GB_METRIC_BOLTS",
    "cut_clearance",
    "gb_flange",
    "heatsink_base",
    "l_bent_rod",
    "lookup_bearing",
    "lookup_metric_bolt",
    "metric_bolt_pattern_plate",
    "pillow_block_housing",
    "rib_plate",
    "split_sleeve",
    "spur_gear",
    "stepped_shaft_with_keyway",
    "t_slot_profile",
]
