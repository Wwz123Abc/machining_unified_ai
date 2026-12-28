"""内置典型机械零件参数化模板（开箱即用，支持滑块调参和后续自然语言二次修改）。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CadTemplate:
    id: str
    name: str
    category: str
    description: str
    prompt_hint: str
    code: str


TEMPLATES: list[CadTemplate] = [
    CadTemplate(
        id="flange",
        name="标准法兰盘",
        category="法兰/盘类",
        description="带中心通孔、凸台颈部、均布螺栓孔与端面倒角的参数化法兰盘",
        prompt_hint="生成一个外径120mm、厚度16mm、中心孔45mm、6个M10均布螺栓孔的带颈法兰盘",
        code='''from build123d import *

PARAMS = {
    "outer_diameter": {"value": 120.0, "min": 60.0, "max": 260.0, "step": 2.0, "unit": "mm", "label": "外径"},
    "bore_diameter": {"value": 45.0, "min": 12.0, "max": 120.0, "step": 1.0, "unit": "mm", "label": "中心孔径"},
    "flange_thickness": {"value": 16.0, "min": 6.0, "max": 45.0, "step": 1.0, "unit": "mm", "label": "法兰厚度"},
    "hub_diameter": {"value": 68.0, "min": 30.0, "max": 160.0, "step": 2.0, "unit": "mm", "label": "凸台外径"},
    "hub_height": {"value": 18.0, "min": 0.0, "max": 60.0, "step": 1.0, "unit": "mm", "label": "凸台高度"},
    "bolt_circle_diameter": {"value": 92.0, "min": 45.0, "max": 220.0, "step": 2.0, "unit": "mm", "label": "螺栓圆直径"},
    "bolt_hole_diameter": {"value": 11.0, "min": 4.0, "max": 24.0, "step": 0.5, "unit": "mm", "label": "螺栓孔径"},
    "bolt_count": {"value": 6, "min": 3, "max": 12, "step": 1, "unit": "个", "label": "螺栓孔数量"},
    "chamfer_size": {"value": 1.5, "min": 0.0, "max": 4.0, "step": 0.5, "unit": "mm", "label": "外缘倒角"},
}


def build(params: dict):
    import math

    p = {k: v["value"] for k, v in PARAMS.items()}
    p.update(params or {})

    r_out = float(p["outer_diameter"]) / 2.0
    r_bore = float(p["bore_diameter"]) / 2.0
    t = float(p["flange_thickness"])
    h_hub = float(p["hub_height"])
    has_hub = h_hub > 0.0
    r_hub = float(p["hub_diameter"]) / 2.0 if has_hub else r_bore
    r_bcd = float(p["bolt_circle_diameter"]) / 2.0
    r_bolt = float(p["bolt_hole_diameter"]) / 2.0
    n_bolts = int(round(float(p["bolt_count"])))
    ch = float(p["chamfer_size"])

    if r_bore <= 0 or r_bore >= r_out:
        raise ValueError(f"参数冲突：中心孔径（{r_bore * 2:.1f} mm）必须小于外径（{r_out * 2:.1f} mm）")
    if has_hub and (r_hub <= r_bore or r_hub >= r_out):
        raise ValueError(f"参数冲突：凸台外径（{r_hub * 2:.1f} mm）必须介于中心孔径与法兰外径之间")
    inner_limit = r_hub if has_hub else r_bore
    if r_bcd - r_bolt <= inner_limit:
        raise ValueError(
            f"参数冲突：螺栓分布圆直径 {r_bcd * 2:.1f} mm 与{'凸台' if has_hub else '中心孔'}（Ø{inner_limit * 2:.1f} mm）发生干涉，请增大分布圆或减小凸台/孔径"
        )
    if r_bcd + r_bolt >= r_out:
        raise ValueError(f"参数冲突：螺栓分布圆直径 {r_bcd * 2:.1f} mm 超出法兰外径 Ø{r_out * 2:.1f} mm")
    if n_bolts >= 2 and 2.0 * r_bcd * math.sin(math.pi / n_bolts) <= r_bolt * 2.0:
        raise ValueError(f"参数冲突：{n_bolts} 个 Ø{r_bolt * 2:.1f} mm 螺栓孔在分布圆 Ø{r_bcd * 2:.1f} mm 上彼此重叠")
    if ch > 0.0 and ch >= t * 0.49:
        raise ValueError(f"参数冲突：外缘倒角 {ch:.1f} mm 超过法兰厚度 {t:.1f} mm 允许范围")

    with BuildPart() as part:
        Cylinder(radius=r_out, height=t, align=(Align.CENTER, Align.CENTER, Align.MIN))
        if has_hub:
            overlap = min(0.5, t * 0.5)
            with Locations((0, 0, t - overlap)):
                Cylinder(radius=r_hub, height=h_hub + overlap, align=(Align.CENTER, Align.CENTER, Align.MIN))
        # 中心通孔
        with Locations((0, 0, -1.0)):
            Cylinder(radius=r_bore, height=t + h_hub + 3.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)
        # 均布螺栓孔
        with Locations((0, 0, -1.0)):
            with PolarLocations(radius=r_bcd, count=n_bolts):
                Cylinder(radius=r_bolt, height=t + 3.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

        if ch > 0.0:
            top_outer = part.edges().filter_by(GeomType.CIRCLE).sort_by(SortBy.RADIUS)[-2:]
            chamfer(top_outer, length=ch)

    return part.part
''',
    ),
    CadTemplate(
        id="l_bracket",
        name="L型加强支架",
        category="支架/板金",
        description="带三角加强筋、底面与立面安装孔及过渡圆角的L型机械支架",
        prompt_hint="创建一个长80mm、宽50mm、高65mm、壁厚8mm、带加强筋和4个安装孔的L型支架",
        code='''from build123d import *

PARAMS = {
    "base_length": {"value": 80.0, "min": 40.0, "max": 200.0, "step": 2.0, "unit": "mm", "label": "底板长度"},
    "width": {"value": 50.0, "min": 25.0, "max": 150.0, "step": 2.0, "unit": "mm", "label": "支架宽度"},
    "height": {"value": 65.0, "min": 35.0, "max": 180.0, "step": 2.0, "unit": "mm", "label": "立板高度"},
    "thickness": {"value": 8.0, "min": 4.0, "max": 20.0, "step": 1.0, "unit": "mm", "label": "壁厚"},
    "rib_thickness": {"value": 6.0, "min": 0.0, "max": 16.0, "step": 1.0, "unit": "mm", "label": "加强筋厚度"},
    "hole_diameter": {"value": 8.5, "min": 4.0, "max": 18.0, "step": 0.5, "unit": "mm", "label": "安装孔径"},
    "fillet_radius": {"value": 3.0, "min": 0.0, "max": 10.0, "step": 0.5, "unit": "mm", "label": "内角圆角"},
}


def build(params: dict):
    p = {k: v["value"] for k, v in PARAMS.items()}
    p.update(params or {})

    L = p["base_length"]
    W = p["width"]
    H = p["height"]
    T = p["thickness"]
    rib_t = p["rib_thickness"]
    r_hole = p["hole_diameter"] / 2.0

    with BuildPart() as part:
        # 底板
        Box(L, W, T, align=(Align.MIN, Align.CENTER, Align.MIN))
        # 立板
        Box(T, W, H, align=(Align.MIN, Align.CENTER, Align.MIN))

        # 居中三角加强筋
        if rib_t >= 1.0:
            rib_l = max(10.0, L - T - 12.0)
            rib_h = max(10.0, H - T - 12.0)
            with BuildSketch(Plane.XZ):
                with BuildLine():
                    Polyline((T, T), (T + rib_l, T), (T, T + rib_h), close=True)
                make_face()
            extrude(amount=rib_t / 2.0, both=True)

        # 底板双孔
        hole_x = T + (L - T) * 0.62
        hole_y = W * 0.28
        with Locations((hole_x, hole_y, 0), (hole_x, -hole_y, 0)):
            Cylinder(radius=r_hole, height=T + 2.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

        # 立板双孔
        hole_z = T + (H - T) * 0.62
        with Locations(Plane.YZ.offset(0)):
            with Locations((hole_y, hole_z), (-hole_y, hole_z)):
                Cylinder(radius=r_hole, height=T + 2.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

        fr = float(p["fillet_radius"])
        if fr > 0.2:
            # 仅对底板/立板外侧竖直边倒圆角，避免加强筋交线奇异
            outer_edges = [
                e for e in part.edges().filter_by(Axis.Z)
                if abs(e.center().X - L) < 0.1
            ]
            if outer_edges:
                fillet(outer_edges, radius=min(fr, W * 0.2))

    return part.part
''',
    ),
    CadTemplate(
        id="stepped_shaft",
        name="阶梯传动轴",
        category="轴类",
        description="三段式阶梯轴，含扁平键槽与两端倒角",
        prompt_hint="设计一根总长180mm的三段阶梯轴，主轴径40mm、两端轴径28mm，带平键槽",
        code='''from build123d import *

PARAMS = {
    "d_left": {"value": 28.0, "min": 12.0, "max": 60.0, "step": 1.0, "unit": "mm", "label": "左段直径"},
    "l_left": {"value": 50.0, "min": 20.0, "max": 120.0, "step": 2.0, "unit": "mm", "label": "左段长度"},
    "d_mid": {"value": 42.0, "min": 20.0, "max": 90.0, "step": 1.0, "unit": "mm", "label": "中段直径"},
    "l_mid": {"value": 80.0, "min": 25.0, "max": 180.0, "step": 2.0, "unit": "mm", "label": "中段长度"},
    "d_right": {"value": 28.0, "min": 12.0, "max": 60.0, "step": 1.0, "unit": "mm", "label": "右段直径"},
    "l_right": {"value": 50.0, "min": 20.0, "max": 120.0, "step": 2.0, "unit": "mm", "label": "右段长度"},
    "keyway_width": {"value": 8.0, "min": 4.0, "max": 16.0, "step": 1.0, "unit": "mm", "label": "键槽宽度"},
    "keyway_depth": {"value": 4.0, "min": 1.5, "max": 8.0, "step": 0.5, "unit": "mm", "label": "键槽深度"},
}


def build(params: dict):
    p = {k: v["value"] for k, v in PARAMS.items()}
    p.update(params or {})

    rl = p["d_left"] / 2.0
    ll = p["l_left"]
    rm = max(p["d_mid"] / 2.0, max(rl, p["d_right"] / 2.0) + 2.0)
    lm = p["l_mid"]
    rr = p["d_right"] / 2.0
    lr = p["l_right"]

    with BuildPart() as part:
        with Locations(Plane.YZ):
            Cylinder(radius=rl, height=ll, align=(Align.CENTER, Align.CENTER, Align.MIN))
            with Locations((0, 0, ll)):
                Cylinder(radius=rm, height=lm, align=(Align.CENTER, Align.CENTER, Align.MIN))
            with Locations((0, 0, ll + lm)):
                Cylinder(radius=rr, height=lr, align=(Align.CENTER, Align.CENTER, Align.MIN))

        # 左轴段平键槽
        kw = min(p["keyway_width"], rl * 0.8)
        kd = min(p["keyway_depth"], rl * 0.4)
        kl = max(12.0, ll * 0.65)
        with Locations((ll * 0.5, 0, rl - kd)):
            Box(kl, kw, kd + 4.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

        # 两端轴头倒角
        end_circles = [
            e for e in part.edges().filter_by(GeomType.CIRCLE)
            if abs(e.center().X) < 0.1 or abs(e.center().X - (ll + lm + lr)) < 0.1
        ]
        if end_circles:
            chamfer(end_circles, length=min(1.5, min(rl, rr) * 0.15))

    return part.part
''',
    ),
    CadTemplate(
        id="mounting_plate",
        name="多孔定位底板",
        category="板类",
        description="带圆角轮廓、四角沉头安装孔与中心腰型调节槽的精密底板",
        prompt_hint="画一块140x90x12mm的圆角安装底板，四角M8沉头孔，中心开一个腰型槽",
        code='''from build123d import *

PARAMS = {
    "length": {"value": 140.0, "min": 60.0, "max": 300.0, "step": 5.0, "unit": "mm", "label": "长度"},
    "width": {"value": 90.0, "min": 40.0, "max": 220.0, "step": 5.0, "unit": "mm", "label": "宽度"},
    "thickness": {"value": 12.0, "min": 4.0, "max": 35.0, "step": 1.0, "unit": "mm", "label": "厚度"},
    "corner_radius": {"value": 10.0, "min": 2.0, "max": 30.0, "step": 1.0, "unit": "mm", "label": "四角圆角"},
    "slot_length": {"value": 46.0, "min": 15.0, "max": 120.0, "step": 2.0, "unit": "mm", "label": "腰型槽长度"},
    "slot_width": {"value": 16.0, "min": 6.0, "max": 40.0, "step": 1.0, "unit": "mm", "label": "腰型槽宽度"},
    "hole_diameter": {"value": 9.0, "min": 4.0, "max": 16.0, "step": 0.5, "unit": "mm", "label": "安装孔径"},
}


def build(params: dict):
    p = {k: v["value"] for k, v in PARAMS.items()}
    p.update(params or {})

    L = p["length"]
    W = p["width"]
    T = p["thickness"]
    cr = min(p["corner_radius"], min(L, W) * 0.3)
    sl = min(p["slot_length"], L * 0.65)
    sw = min(p["slot_width"], W * 0.55)
    hd = p["hole_diameter"]

    with BuildPart() as part:
        with BuildSketch():
            RectangleRounded(L, W, radius=cr)
            SlotOverall(sl, sw, mode=Mode.SUBTRACT)
        extrude(amount=T)

        # 四角沉头安装孔
        dx = L / 2.0 - max(cr, hd * 1.4)
        dy = W / 2.0 - max(cr, hd * 1.4)
        with Locations(part.faces().sort_by(Axis.Z)[-1]):
            with Locations((dx, dy), (-dx, dy), (dx, -dy), (-dx, -dy)):
                CounterBoreHole(
                    radius=hd / 2.0,
                    counter_bore_radius=hd * 0.85,
                    counter_bore_depth=min(T * 0.45, hd * 0.6),
                )

    return part.part
''',
    ),
    CadTemplate(
        id="pillow_block",
        name="立式轴承座",
        category="座体/壳体",
        description="标准带底座安装孔的立式轴承支座，含轴承定位孔与加强肩部",
        prompt_hint="生成一个底座长130mm、宽42mm、中心高50mm、轴承孔径40mm的立式轴承座",
        code='''from build123d import *

PARAMS = {
    "base_length": {"value": 130.0, "min": 80.0, "max": 240.0, "step": 2.0, "unit": "mm", "label": "底座长度"},
    "base_width": {"value": 42.0, "min": 24.0, "max": 90.0, "step": 2.0, "unit": "mm", "label": "底座宽度"},
    "base_height": {"value": 16.0, "min": 8.0, "max": 35.0, "step": 1.0, "unit": "mm", "label": "底座厚度"},
    "center_height": {"value": 52.0, "min": 32.0, "max": 110.0, "step": 2.0, "unit": "mm", "label": "轴心高度"},
    "bore_diameter": {"value": 40.0, "min": 16.0, "max": 80.0, "step": 1.0, "unit": "mm", "label": "轴承孔径"},
    "housing_wall": {"value": 14.0, "min": 8.0, "max": 30.0, "step": 1.0, "unit": "mm", "label": "座体壁厚"},
    "mount_hole_diameter": {"value": 12.0, "min": 6.0, "max": 22.0, "step": 0.5, "unit": "mm", "label": "底脚孔径"},
}


def build(params: dict):
    p = {k: v["value"] for k, v in PARAMS.items()}
    p.update(params or {})

    L = p["base_length"]
    W = p["base_width"]
    bh = p["base_height"]
    ch = max(p["center_height"], bh + p["bore_diameter"] * 0.6)
    r_bore = p["bore_diameter"] / 2.0
    r_outer = r_bore + p["housing_wall"]
    r_mount = p["mount_hole_diameter"] / 2.0

    with BuildPart() as part:
        # 底座
        Box(L, W, bh, align=(Align.CENTER, Align.CENTER, Align.MIN))
        # 支撑立柱与圆环壳体
        with Locations((0, 0, bh)):
            Box(r_outer * 2.0, W, ch - bh, align=(Align.CENTER, Align.CENTER, Align.MIN))
        with Locations(Plane.XZ.offset(-W / 2.0)):
            with Locations((0, ch)):
                Cylinder(radius=r_outer, height=W, align=(Align.CENTER, Align.CENTER, Align.MIN))
                Cylinder(radius=r_bore, height=W + 2.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

        # 两侧底脚安装孔
        mount_x = max(r_outer + r_mount + 5.0, L / 2.0 - 16.0)
        if mount_x < L / 2.0 - r_mount - 2.0:
            with Locations((mount_x, 0, 0), (-mount_x, 0, 0)):
                Cylinder(radius=r_mount, height=bh + 2.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

    return part.part
''',
    ),
    CadTemplate(
        id="spur_gear",
        name="渐开线直齿轮",
        category="传动件",
        description="基于高阶特征库 machining_cad 的精确 20° 渐开线直齿轮，含轮毂与平键槽",
        prompt_hint="生成一个模数2.5、24齿、齿宽18mm、中心孔18mm带键槽和轮毂的渐开线直齿轮",
        code='''from build123d import *
from machining_cad import spur_gear

PARAMS = {
    "module": {"value": 2.5, "min": 1.0, "max": 6.0, "step": 0.5, "unit": "mm", "label": "模数"},
    "teeth": {"value": 24, "min": 12, "max": 60, "step": 1, "unit": "齿", "label": "齿数"},
    "face_width": {"value": 18.0, "min": 6.0, "max": 50.0, "step": 1.0, "unit": "mm", "label": "齿宽"},
    "bore_diameter": {"value": 18.0, "min": 6.0, "max": 50.0, "step": 1.0, "unit": "mm", "label": "中心孔径"},
    "hub_diameter": {"value": 34.0, "min": 0.0, "max": 80.0, "step": 2.0, "unit": "mm", "label": "轮毂外径"},
    "hub_height": {"value": 10.0, "min": 0.0, "max": 35.0, "step": 1.0, "unit": "mm", "label": "轮毂凸高"},
    "keyway_width": {"value": 6.0, "min": 0.0, "max": 16.0, "step": 1.0, "unit": "mm", "label": "键槽宽度"},
    "keyway_depth": {"value": 2.8, "min": 0.0, "max": 8.0, "step": 0.2, "unit": "mm", "label": "键槽深度"},
}


def build(params: dict):
    p = {k: v["value"] for k, v in PARAMS.items()}
    p.update(params or {})
    return spur_gear(
        module=p["module"],
        teeth=int(p["teeth"]),
        face_width=p["face_width"],
        bore_diameter=p["bore_diameter"],
        hub_diameter=p["hub_diameter"],
        hub_height=p["hub_height"],
        keyway_width=p["keyway_width"],
        keyway_depth=p["keyway_depth"],
    )
''',
    ),
    CadTemplate(
        id="t_slot_table",
        name="T型槽工作台",
        category="夹具/工装",
        description="基于高阶特征库 machining_cad 的工业多槽 T 型槽夹具底板",
        prompt_hint="生成一个180x110x28mm、带3条T型槽的机械加工夹具工作台",
        code='''from build123d import *
from machining_cad import t_slot_profile

PARAMS = {
    "length": {"value": 180.0, "min": 80.0, "max": 400.0, "step": 5.0, "unit": "mm", "label": "台面长度"},
    "width": {"value": 110.0, "min": 50.0, "max": 260.0, "step": 5.0, "unit": "mm", "label": "台面宽度"},
    "height": {"value": 28.0, "min": 16.0, "max": 60.0, "step": 2.0, "unit": "mm", "label": "台面厚度"},
    "slot_count": {"value": 3, "min": 1, "max": 6, "step": 1, "unit": "条", "label": "T型槽数量"},
    "slot_top_width": {"value": 10.0, "min": 6.0, "max": 18.0, "step": 1.0, "unit": "mm", "label": "槽口宽度"},
    "slot_bottom_width": {"value": 18.0, "min": 10.0, "max": 30.0, "step": 1.0, "unit": "mm", "label": "底腔宽度"},
    "slot_total_depth": {"value": 16.0, "min": 8.0, "max": 32.0, "step": 1.0, "unit": "mm", "label": "总槽深"},
}


def build(params: dict):
    p = {k: v["value"] for k, v in PARAMS.items()}
    p.update(params or {})
    return t_slot_profile(
        length=p["length"],
        width=p["width"],
        height=p["height"],
        slot_top_width=p["slot_top_width"],
        slot_bottom_width=p["slot_bottom_width"],
        slot_neck_depth=p["slot_total_depth"] * 0.48,
        slot_total_depth=p["slot_total_depth"],
        slot_count=int(p["slot_count"]),
    )
''',
    ),
]


def list_templates() -> list[dict[str, str]]:
    return [
        {
            "id": t.id,
            "name": t.name,
            "category": t.category,
            "description": t.description,
            "prompt_hint": t.prompt_hint,
        }
        for t in TEMPLATES
    ]


def get_template(template_id: str) -> CadTemplate | None:
    for t in TEMPLATES:
        if t.id == template_id:
            return t
    return None
