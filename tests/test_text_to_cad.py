"""Text-to-CAD 模块自动化测试（覆盖 Pillar 1~5 全部核心能力）。"""

from __future__ import annotations

import io
import json
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from machining_unified.api.service import app
from machining_unified.text_to_cad._runner import validate_code_ast
from machining_unified.text_to_cad.dfm import evaluate_dfm
from machining_unified.text_to_cad.sandbox import execute_cad_script
from machining_unified.text_to_cad.standards_kb import retrieve_engineering_context
from machining_unified.text_to_cad.telemetry import SlidingWindowRateLimiter
from machining_unified.text_to_cad.templates import TEMPLATES


def test_ast_security_blocks_dangerous_code() -> None:
    assert validate_code_ast("import os\nos.system('whoami')") is not None
    assert validate_code_ast("from subprocess import run") is not None
    assert validate_code_ast("open('/etc/passwd')") is not None
    assert validate_code_ast("x = ().__class__.__bases__") is not None
    assert validate_code_ast("from build123d import *\nfrom machining_cad import spur_gear\nimport math\n") is None


def test_extract_python_code_handles_plan_prose_and_unclosed_fences() -> None:
    from machining_unified.text_to_cad.generator import extract_python_code

    # 1. 未闭合 ```python 代码块前带中文《建模规划》与全角冒号
    unclosed_reply = (
        "《建模规划》：\n"
        "1. 基准坐标系：原点在底面中心\n"
        "2. 主体：先建方块再开孔\n"
        "```python\n"
        "from build123d import *\n"
        "def build(params):\n"
        "    return Box(20, 20, 10)\n"
    )
    summary1, code1 = extract_python_code(unclosed_reply)
    assert "建模规划" in summary1
    assert code1.startswith("from build123d import *")
    assert validate_code_ast(code1) is None

    # 2. 完全无围栏、中文说明直接接 Python 代码
    fenceless_reply = (
        "建模规划：\n"
        "基准面：XY 平面\n\n"
        "from build123d import *\n"
        "PARAMS = {}\n"
        "def build(params):\n"
        "    return Cylinder(10, 20)\n"
    )
    summary2, code2 = extract_python_code(fenceless_reply)
    assert "基准面" in summary2
    assert code2.startswith("from build123d import *")
    assert validate_code_ast(code2) is None


def test_machining_cad_all_high_level_primitives_in_sandbox() -> None:
    """验证高阶机械特征库 8 个核心原语全部在沙箱中稳定编译为有效单一实体。"""
    cases = [
        ("spur_gear", "from machining_cad import spur_gear\ndef build(p): return spur_gear(module=2.0, teeth=20, face_width=14, bore_diameter=12, hub_diameter=24, hub_height=8, keyway_width=4, keyway_depth=1.8)"),
        ("gb_flange", "from machining_cad import gb_flange\ndef build(p): return gb_flange(outer_diameter=120, bore_diameter=40, thickness=16, bolt_circle_diameter=92, bolt_hole_diameter=11, bolt_count=6)"),
        ("heatsink_base", "from machining_cad import heatsink_base\ndef build(p): return heatsink_base(length=80, width=50, base_thickness=5, fin_height=18, fin_thickness=2.5, fin_count=7)"),
        ("rib_plate", "from machining_cad import rib_plate\ndef build(p): return rib_plate(length=30, height=30, thickness=6)"),
        ("t_slot_profile", "from machining_cad import t_slot_profile\ndef build(p): return t_slot_profile(length=150, width=90, height=24, slot_top_width=10, slot_bottom_width=18, slot_neck_depth=7, slot_total_depth=14, slot_count=2)"),
        ("metric_bolt_pattern_plate", "from machining_cad import metric_bolt_pattern_plate\ndef build(p): return metric_bolt_pattern_plate(length=120, width=80, thickness=14, bolt_spec='M8', hole_type='counterbore', center_hole_diameter=25)"),
        ("pillow_block_housing", "from machining_cad import pillow_block_housing\ndef build(p): return pillow_block_housing(bearing_code='6205', mount_bolt='M10')"),
        ("stepped_shaft_with_keyway", "from machining_cad import stepped_shaft_with_keyway\ndef build(p): return stepped_shaft_with_keyway(sections=[(24, 40), (38, 60), (24, 40)], keyway_section=0, keyway_width=8, keyway_depth=4, relief_groove=True)"),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        for name, code in cases:
            r = execute_cad_script(code, Path(tmp) / name)
            assert r.ok, f"{name} failed: {r.error}"
            assert r.metrics["is_valid"] is True, f"{name} invalid B-Rep"
            assert r.metrics["solids"] == 1, f"{name} solids={r.metrics['solids']}"
            assert r.metrics["volume_mm3"] > 100.0, f"{name} volume too small"


def test_standards_kb_matches_gb_specs_and_snippets() -> None:
    ctx, tags = retrieve_engineering_context("画一个配6205轴承的轴承座，底座打M8沉头孔")
    assert "GB/T 5277 螺栓过孔与沉头孔" in tags
    assert "深沟球轴承常用尺寸" in tags
    assert "Ø14.5" in ctx and "52" in ctx

    ctx2, tags2 = retrieve_engineering_context("设计一个铝散热器带键槽")
    assert "散热片阵列模板" in tags2
    assert "GB/T 1095 平键槽" in tags2

    # P0.3.2 & P1.4.2：中文混排 ASCII 负向环视正则 + 口语同义词归一化验证
    ctx3, tags3 = retrieve_engineering_context("4040铝型材支架，带2个M6沉头孔")
    assert "常用工业铝型材规格" in tags3
    assert "GB/T 5277 螺栓过孔与沉头孔" in tags3
    assert "40×40" in ctx3 and "Ø11.0" in ctx3

    ctx4, tags4 = retrieve_engineering_context("42电机支架，打牙M4，加一个跑道孔")
    assert "步进/伺服电机安装法兰" in tags4
    assert "GB/T 196 螺纹攻丝底孔速查" in tags4
    assert "GB/T 119 定位销与调节腰型孔" in tags4


def test_sandbox_executes_flange_and_multi_solid_assembly() -> None:
    flange = next(t for t in TEMPLATES if t.id == "flange")
    with tempfile.TemporaryDirectory() as tmp:
        out_dir = Path(tmp)
        r1 = execute_cad_script(flange.code, out_dir)
        assert r1.ok, r1.error
        assert r1.metrics["bbox_mm"]["x"] == 120.0
        assert r1.exports["step"] and r1.exports["stl"] and r1.exports["dxf"]
        assert r1.mesh and len(r1.mesh["vertices"]) > 0

        dfm = evaluate_dfm(r1.metrics, prompt="标准法兰盘")
        assert 0 <= dfm["score"] <= 100
        assert any(c["code"] == "SINGLE_SOLID" for c in dfm["checks"])

        r2 = execute_cad_script(flange.code, out_dir, params={"outer_diameter": 160.0})
        assert r2.ok, r2.error
        assert r2.metrics["bbox_mm"]["x"] == 160.0

        # 多零件装配体应产出 parts 列表供爆炸视图使用
        asm_code = (
            "from build123d import *\n"
            "def build(params):\n"
            "    p1 = Box(20, 20, 10)\n"
            "    p2 = Pos(0, 0, 25) * Box(12, 12, 10)\n"
            "    return Compound(children=[p1, p2])\n"
        )
        r3 = execute_cad_script(asm_code, out_dir)
        assert r3.ok, r3.error
        assert r3.metrics["solids"] == 2
        assert len((r3.mesh or {}).get("parts") or []) == 2


def test_api_full_lifecycle_dfm_svg_versions_and_silent_defect_repair() -> None:
    client = TestClient(app)

    # 1. 状态与多模型列表
    st = client.get("/api/text-to-cad/status")
    assert st.status_code == 200
    assert st.json()["build123d_ready"] is True
    assert st.json()["warm_worker"] is True
    assert len(st.json()["models"]) >= 4

    # 2. 模板编译 -> 参数重算 -> 代码新版本 -> 版本回退 -> 四视图 SVG & 多格式下载 -> 会话列表与删除
    created = client.post("/api/text-to-cad/templates/flange")
    assert created.status_code == 200, created.text
    body = created.json()
    sid = body["session_id"]
    assert body["dfm"]["score"] >= 70
    assert len(body["versions"]) == 1

    rebuilt = client.post(f"/api/text-to-cad/sessions/{sid}/rebuild", json={"params": {"outer_diameter": 150.0}})
    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["metrics"]["bbox_mm"]["x"] == 150.0

    # 手改代码触发 v2 快照，再回退到 v1
    v2_code = (
        "from build123d import *\n"
        "def build(params):\n"
        "    with BuildPart() as p:\n"
        "        Box(40, 40, 20)\n"
        "    return p.part\n"
    )
    rebuilt_v2 = client.post(f"/api/text-to-cad/sessions/{sid}/rebuild", json={"code": v2_code})
    assert rebuilt_v2.status_code == 200
    assert rebuilt_v2.json()["current_version"] == 2
    assert rebuilt_v2.json()["metrics"]["bbox_mm"]["x"] == 40.0

    reverted = client.post(f"/api/text-to-cad/sessions/{sid}/revert/1")
    assert reverted.status_code == 200
    assert reverted.json()["current_version"] == 1
    assert reverted.json()["metrics"]["bbox_mm"]["x"] == 120.0

    # 四视图工程图 SVG 与多格式下载
    svg_resp = client.get(f"/api/text-to-cad/sessions/{sid}/drawing.svg")
    assert svg_resp.status_code == 200
    assert "<svg" in svg_resp.text and "主视图" in svg_resp.text

    for fmt in ("step", "stl", "dxf", "svg", "py"):
        dl = client.get(f"/api/text-to-cad/sessions/{sid}/download/{fmt}")
        assert dl.status_code == 200
        assert len(dl.content) > 50

    # 企业级一键工程交付包 ZIP 检验（含 build_manifest.json）
    zip_resp = client.get(f"/api/text-to-cad/sessions/{sid}/download-package")
    assert zip_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
        names = zf.namelist()
        assert any(n.endswith(".step") for n in names)
        assert any(n.endswith(".stl") for n in names)
        assert any(n.endswith(".dxf") for n in names)
        assert any(n.endswith("_4view.svg") for n in names)
        assert any(n.endswith(".py") for n in names)
        assert "build_manifest.json" in names
        assert any("工程规格与DFM报告.txt" in n for n in names)
        import json as _json

        manifest = _json.loads(zf.read("build_manifest.json").decode("utf-8"))
        assert len(manifest["script_sha256"]) == 64
        assert manifest["geometry_verification"]["unit"] == "MM"
        assert manifest["geometry_verification"]["brep_valid"] is True
        assert manifest["geometry_verification"]["unified_same_domain"] is True

    # 监控指标接口与限流器单测
    metrics_resp = client.get("/api/text-to-cad/metrics")
    assert metrics_resp.status_code == 200
    assert "generations" in metrics_resp.json() and "storage" in metrics_resp.json()

    # 外观概念 3D 多引擎注册表与历史接口
    prov_resp = client.get("/api/text-to-cad/concept/providers")
    assert prov_resp.status_code == 200
    prov_ids = [p["id"] for p in prov_resp.json()["providers"]]
    assert {"tripo3d", "meshy", "hunyuan3d"}.issubset(set(prov_ids))
    assert client.get("/api/text-to-cad/concept/jobs").status_code == 200

    limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=60.0)
    assert limiter.allow("10.0.0.1")[0] is True
    assert limiter.allow("10.0.0.1")[0] is True
    assert limiter.allow("10.0.0.1")[0] is False

    # 历史会话列表与清理
    sessions = client.get("/api/text-to-cad/sessions").json()["sessions"]
    assert any(s["session_id"] == sid for s in sessions)
    assert client.delete(f"/api/text-to-cad/sessions/{sid}").status_code == 200

    # 3. Pillar 1：模拟代码没报错但生成 2 个悬空分离实体 -> 触发自动几何纠错合并为单一实体
    floating_code = (
        "from build123d import *\n"
        "def build(params):\n"
        "    return Compound(children=[Box(30, 30, 10), Pos(60, 0, 0) * Box(10, 10, 10)])\n"
    )
    merged_code = (
        "from build123d import *\n"
        "PARAMS = {'size': {'value': 30.0, 'min': 10.0, 'max': 100.0, 'step': 1.0, 'unit': 'mm', 'label': '边长'}}\n"
        "def build(params):\n"
        "    s = float((params or {}).get('size', 30.0))\n"
        "    with BuildPart() as p:\n"
        "        Box(s, s, s)\n"
        "    return p.part\n"
    )
    with (
        patch("machining_unified.text_to_cad.service.get_vlm_status", return_value={"configured": False, "model": None}),
        patch(
            "machining_unified.text_to_cad.service.generate_cad_code",
            return_value=("初版支架", floating_code, "deepseek-reasoner", ["加强筋建模规范"], {"prompt": 120, "completion": 80}),
        ),
        patch("machining_unified.text_to_cad.service.repair_cad_code", return_value=("已合并分离实体", merged_code)),
    ):
        gen = client.post(
            "/api/text-to-cad/generate",
            json={"prompt": "画一个30mm立方体支架", "model_id": "deepseek-reasoner"},
        )
        assert gen.status_code == 200, gen.text
        gdata = gen.json()
        assert gdata["error"] is None
        assert gdata["attempts"] == 2
        assert gdata["metrics"]["solids"] == 1
        assert gdata["kb_tags"] == ["加强筋建模规范"]
        client.delete(f"/api/text-to-cad/sessions/{gdata['session_id']}")


def test_industrial_unify_xcaf_brep_cache_and_4view_png() -> None:
    """验证工业级 6 层能力：UnifySameDomain 碎面合并、XCAF STEP 零件名/单位、.brep 与 SHA-256 缓存命中、无头四视图 PNG。"""
    # 两个共面堆叠方块：clean() 应把 10 个碎面合并回 6 个干净面
    stacked_code = (
        "from build123d import *\n"
        "def build(params):\n"
        "    with BuildPart() as p:\n"
        "        Box(40, 20, 10, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
        "        with Locations((0, 0, 10)):\n"
        "            Box(40, 20, 10, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
        "    return p.part\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        d1 = Path(tmp) / "run1"
        r1 = execute_cad_script(
            stacked_code,
            d1,
            part_name="IndustrialTestBlock",
            render_inspection_png=True,
            use_cache=True,
        )
        assert r1.ok, r1.error
        assert r1.metrics["unified_same_domain"] is True
        assert r1.metrics["faces"] == 6
        assert r1.metrics["unit"] == "MM"
        assert (d1 / "model.brep").is_file() and (d1 / "model.brep").stat().st_size > 100
        assert (d1 / "inspection_4view.png").is_file() and (d1 / "inspection_4view.png").stat().st_size > 1000
        step_txt = (d1 / "model.step").read_text(encoding="utf-8", errors="ignore")
        assert "IndustrialTestBlock" in step_txt

        # 第二次相同代码与参数应命中 SHA-256 指纹缓存
        d2 = Path(tmp) / "run2"
        r2 = execute_cad_script(stacked_code, d2, part_name="IndustrialTestBlock", use_cache=True)
        assert r2.ok and r2.cache_hit is True
        assert r2.elapsed_ms < 200.0
        assert (d2 / "model.step").is_file() and (d2 / "model.brep").is_file()


def test_preview_only_rebuild_and_on_demand_materialization() -> None:
    """验证预览/导出分离：preview_only=True 拖动滑块时不写 STEP，点击下载时透明按需补算。"""
    from machining_unified.text_to_cad.service import _artifact_dir, _load_session

    client = TestClient(app)

    tpl = client.post("/api/text-to-cad/templates/flange")
    assert tpl.status_code == 200, tpl.text
    sid = tpl.json()["session_id"]
    try:
        # 滑块预览模式重算：当前产物目录不写 STEP，但仍返回 exports.step=True（延迟物化）
        reb = client.post(
            f"/api/text-to-cad/sessions/{sid}/rebuild",
            json={"params": {"outer_diameter": 136.0}, "preview_only": True},
        )
        assert reb.status_code == 200, reb.text
        rdata = reb.json()
        assert rdata["exports"]["step"] is True
        assert rdata["exports"].get("deferred") is True
        assert not (_artifact_dir(sid, _load_session(sid)) / "model.step").is_file()

        # 点击下载 STEP 时应透明触发全量补算并返回合法 STEP 文件
        dl = client.get(f"/api/text-to-cad/sessions/{sid}/download/step")
        assert dl.status_code == 200
        assert "ISO-10303-21" in dl.text
        assert (_artifact_dir(sid, _load_session(sid)) / "model.step").is_file()
    finally:
        client.delete(f"/api/text-to-cad/sessions/{sid}")


def test_generate_stream_sse_events() -> None:
    """验证 SSE 流式生成接口按阶段推送进度并最终返回完整会话 JSON。"""
    client = TestClient(app)

    simple_code = (
        "from build123d import *\n"
        "PARAMS = {'w': {'value': 40.0, 'min': 10.0, 'max': 100.0, 'step': 1.0, 'unit': 'mm', 'label': '宽'}}\n"
        "def build(params):\n"
        "    w = float((params or {}).get('w', 40.0))\n"
        "    return Box(w, 25, 10)\n"
    )

    def _fake_generate(*args, **kwargs):
        on_progress = kwargs.get("on_progress")
        if on_progress:
            on_progress(120, 40)
        return ("测试流式安装块", simple_code, "deepseek-chat", [], {"prompt": 80, "completion": 60})

    with patch("machining_unified.text_to_cad.service.generate_cad_code", side_effect=_fake_generate):
        resp = client.post(
            "/api/text-to-cad/generate-stream",
            json={"prompt": "生成一个40x25x10的安装块", "model_id": "deepseek-chat"},
        )
        assert resp.status_code == 200, resp.text
        assert "text/event-stream" in resp.headers.get("content-type", "")
        events = []
        for line in resp.text.splitlines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
        stages = [e.get("stage") for e in events]
        assert "llm" in stages
        assert "compile" in stages
        assert stages[-1] == "done"
        sid = events[-1]["session"]["session_id"]
        assert events[-1]["session"]["metrics"]["solids"] == 1
        client.delete(f"/api/text-to-cad/sessions/{sid}")


def test_machining_cad_boundary_stress() -> None:
    """对 8 个高阶机械特征库原语进行边界尺寸压测，确保极端合理参数下 100% 有效单实体。"""
    cases = [
        ("spur_gear_small", "return spur_gear(module=1.5, teeth=14, face_width=10, bore_diameter=8)"),
        ("spur_gear_large", "return spur_gear(module=3.0, teeth=30, face_width=24, bore_diameter=24, hub_diameter=42, hub_height=10, keyway_width=8, keyway_depth=3.3)"),
        ("heatsink_dense", "return heatsink_base(length=90, width=56, base_thickness=4, fin_height=22, fin_thickness=1.8, fin_count=10)"),
        ("tslot_1", "return t_slot_profile(length=80, width=50, height=18, slot_top_width=8, slot_bottom_width=14, slot_neck_depth=5, slot_total_depth=11, slot_count=1)"),
        ("tslot_3", "return t_slot_profile(length=180, width=120, height=28, slot_top_width=10, slot_bottom_width=18, slot_neck_depth=7, slot_total_depth=14, slot_count=3)"),
        ("flange_small", "return gb_flange(outer_diameter=85, bore_diameter=25, thickness=12, bolt_circle_diameter=62, bolt_hole_diameter=7, bolt_count=4, hub_diameter=44, hub_height=12)"),
        ("bolt_plate_m3", "return metric_bolt_pattern_plate(length=60, width=40, thickness=8, bolt_spec='M3', hole_type='counterbore')"),
        ("pillow_6208", "return pillow_block_housing(bearing_code='6208', mount_bolt='M12')"),
        ("stepped_shaft", "return stepped_shaft_with_keyway(sections=[(18, 25), (25, 45), (32, 30), (20, 20)], keyway_section=1, keyway_width=8, keyway_depth=4)"),
        ("rib_plate_tall", "return rib_plate(length=45, height=65, thickness=6)"),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        for name, body in cases:
            code = f"from build123d import *\nfrom machining_cad import *\ndef build(params):\n    {body}\n"
            res = execute_cad_script(code, Path(tmp) / name, preview_only=True, use_cache=False)
            assert res.ok, f"{name} failed: {res.error}"
            assert res.metrics["is_valid"] is True, f"{name} invalid B-Rep"
            assert res.metrics["solids"] == 1, f"{name} solids={res.metrics['solids']}"


def test_archive_uid_uniqueness_and_failed_rebuild_version_isolation() -> None:
    """验证 3 项架构加固：归档无下划线唯一 part_id、失败重算不污染最近成功构建、SQLite 增量状态机恢复。"""
    from scripts.incremental_import_steps import IndexStateStore

    client = TestClient(app)
    tpl = client.post("/api/text-to-cad/templates/flange")
    assert tpl.status_code == 200
    orig = tpl.json()
    sid = orig["session_id"]
    orig_code = orig["code"]
    orig_build_id = orig["build_id"]
    assert orig_build_id

    try:
        # 1. 手工提交语法错误的草稿代码 -> 重算报错 422，但 session.code / build_id 仍保持上一次成功版本
        bad_code = "from build123d import *\ndef build(params):\n    return Box(10, 10, )  # broken\n"
        bad_resp = client.post(f"/api/text-to-cad/sessions/{sid}/rebuild", json={"code": bad_code})
        assert bad_resp.status_code == 422

        after = client.get(f"/api/text-to-cad/sessions/{sid}").json()
        assert after["code"] == orig_code
        assert after["draft_code"] == bad_code
        assert after["build_id"] == orig_build_id
        assert after["error"]

        # 2. 归档命名：按首个 '_' 拆分得到的 part_id 必须以无下划线的 T2C-<sid>-<ts> 开头，避免与同名件冲突
        arch = client.post(f"/api/text-to-cad/sessions/{sid}/archive", json={"part_name": "SCARA_壳体_测试"})
        assert arch.status_code == 200, arch.text
        adata = arch.json()
        stem = Path(adata["step_path"]).stem
        split_id = stem.split("_", 1)[0]
        assert split_id == adata["part_id"]
        assert split_id.startswith(f"T2C-{sid[:8]}-")
        # 清理测试归档文件
        for ext in (".step", ".py", "_manifest.json"):
            p = Path(adata["step_path"]).with_name(f"{stem}{ext}")
            if p.is_file():
                p.unlink()
    finally:
        client.delete(f"/api/text-to-cad/sessions/{sid}")

    # 3. SQLite 增量索引状态机：Pending -> GeometryReady -> Failed -> list_incomplete() -> Ready
    with tempfile.TemporaryDirectory() as tmp:
        store = IndexStateStore(Path(tmp) / "state.db")
        try:
            store.upsert_job("T2C-abc-001", "T2C-abc-001_test.step", "md5aaa", "Pending")
            store.upsert_job("T2C-abc-001", "T2C-abc-001_test.step", "md5aaa", "GeometryReady", record={"part_id": "T2C-abc-001"})
            assert len(store.list_incomplete()) == 1
            store.set_status("T2C-abc-001", "Failed", error="simulated vector crash")
            inc = store.list_incomplete()
            assert len(inc) == 1 and inc[0]["status"] == "Failed"
            store.set_status("T2C-abc-001", "SemanticReady")
            store.set_status("T2C-abc-001", "MultimodalReady")
            store.set_status("T2C-abc-001", "Ready")
            assert store.list_incomplete() == []
        finally:
            store.close()


def test_repair_loop_final_attempt_validation_and_exception_preservation() -> None:
    """回归验证：末轮仍多实体必须判失败、末轮恢复单实体判成功、修复异常不消除缺陷、装配体不强行合并。"""
    client = TestClient(app)
    two_solids_code = (
        "from build123d import *\n"
        "def build(params):\n"
        "    return Compound(children=[Box(30, 30, 10), Pos(60, 0, 0) * Box(10, 10, 10)])\n"
    )
    single_solid_code = (
        "from build123d import *\n"
        "def build(params):\n"
        "    return Box(30, 30, 10)\n"
    )

    # 1. 三次均可执行但均产出 2 个分离实体 -> 末轮必须经过验收并判失败，且保留上一次成功版本
    tpl = client.post("/api/text-to-cad/templates/flange")
    assert tpl.status_code == 200
    orig = tpl.json()
    sid = orig["session_id"]
    orig_code = orig["code"]
    orig_build_id = orig["build_id"]
    try:
        with (
            patch(
                "machining_unified.text_to_cad.service.generate_cad_code",
                return_value=("两块分离件", two_solids_code, "deepseek-chat", [], {"prompt": 50, "completion": 50}),
            ),
            patch(
                "machining_unified.text_to_cad.service.repair_cad_code",
                side_effect=[("第1次修复仍分离", two_solids_code), ("第2次修复仍分离", two_solids_code)],
            ),
        ):
            r = client.post("/api/text-to-cad/generate", json={"session_id": sid, "prompt": "改为单个底座零件"})
            assert r.status_code == 200
            data = r.json()
            assert data["error"] and "分离" in data["error"]
            assert data["attempts"] == 3
            assert data["code"] == orig_code
            assert data["build_id"] == orig_build_id

        # 2. 前两次多实体，第三次（末轮）恢复单实体 -> 验收通过并判成功
        with (
            patch(
                "machining_unified.text_to_cad.service.generate_cad_code",
                return_value=("初版分离", two_solids_code, "deepseek-chat", [], {"prompt": 50, "completion": 50}),
            ),
            patch(
                "machining_unified.text_to_cad.service.repair_cad_code",
                side_effect=[("第1次仍分离", two_solids_code), ("第2次合并成功", single_solid_code)],
            ),
        ):
            r2 = client.post("/api/text-to-cad/generate", json={"session_id": sid, "prompt": "改为30x30x10单零件块"})
            assert r2.status_code == 200
            d2 = r2.json()
            assert d2["error"] is None
            assert d2["attempts"] == 3
            assert d2["metrics"]["solids"] == 1
            prev_good_code = d2["code"]
            prev_good_build_id = d2["build_id"]

        # 3. 修复调用抛出异常 -> 不得沿用上一轮 run.ok=True 误判成功，必须保留缺陷与上次成功版本
        with (
            patch(
                "machining_unified.text_to_cad.service.generate_cad_code",
                return_value=("初版分离", two_solids_code, "deepseek-chat", [], {"prompt": 50, "completion": 50}),
            ),
            patch(
                "machining_unified.text_to_cad.service.repair_cad_code",
                side_effect=RuntimeError("LLM gateway 503"),
            ),
        ):
            r3 = client.post("/api/text-to-cad/generate", json={"session_id": sid, "prompt": "改为单零件支架"})
            assert r3.status_code == 200
            d3 = r3.json()
            assert d3["error"] and "分离" in d3["error"] and "503" in d3["error"]
            assert d3["code"] == prev_good_code
            assert d3["build_id"] == prev_good_build_id
    finally:
        client.delete(f"/api/text-to-cad/sessions/{sid}")

    # 4. 明确要求装配体 -> 允许 2 个实体直接通过
    with patch(
        "machining_unified.text_to_cad.service.generate_cad_code",
        return_value=("双件装配体", two_solids_code, "deepseek-chat", [], {"prompt": 50, "completion": 50}),
    ):
        r4 = client.post("/api/text-to-cad/generate", json={"prompt": "生成一个两件套装配体"})
        assert r4.status_code == 200
        d4 = r4.json()
        try:
            assert d4["error"] is None
            assert d4["attempts"] == 1
            assert d4["metrics"]["solids"] == 2
        finally:
            client.delete(f"/api/text-to-cad/sessions/{d4['session_id']}")


def test_explicit_dimension_fidelity_and_conflict_rejection() -> None:
    """回归验证：法兰显式尺寸（含孔中心半径与夹角）精确保真，冲突参数显式报错不静默篡改。"""
    import math
    from build123d import GeomType, import_step

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        # 1. 精确法兰样例：外径 120、厚 10、中心孔 50、分布圆 90、6×Ø9 通孔
        exact_code = (
            "from build123d import *\n"
            "from machining_cad import gb_flange\n"
            "def build(params):\n"
            "    return gb_flange(outer_diameter=120, bore_diameter=50, thickness=10, "
            "bolt_circle_diameter=90, bolt_hole_diameter=9, bolt_count=6, hub_height=0, chamfer_size=0)\n"
        )
        res = execute_cad_script(exact_code, tmp_dir / "exact_flange", use_cache=False)
        assert res.ok, res.error
        assert res.metrics["bbox_mm"] == {"x": 120.0, "y": 120.0, "z": 10.0}
        assert res.metrics["solids"] == 1

        # 回读 STEP 核对 6 个 Ø9mm 孔中心半径=45mm、相邻夹角=60°
        imported = import_step(str(tmp_dir / "exact_flange" / "model.step"))
        hole_centers: list[tuple[float, float]] = []
        for f in imported.faces():
            if f.geom_type != GeomType.CYLINDER:
                continue
            r = round(float(f.radius), 2)
            if abs(r - 4.5) > 0.1:
                continue
            c = f.bounding_box().center()
            xy = (round(float(c.X), 2), round(float(c.Y), 2))
            if not any(math.hypot(xy[0] - hx, xy[1] - hy) < 0.2 for hx, hy in hole_centers):
                hole_centers.append(xy)
        assert len(hole_centers) == 6, f"期望 6 个 Ø9mm 孔，实测 {len(hole_centers)}: {hole_centers}"
        radii = [math.hypot(x, y) for x, y in hole_centers]
        assert all(abs(r - 45.0) < 0.08 for r in radii), f"孔中心半径偏离 45mm: {radii}"
        angles = sorted(math.degrees(math.atan2(y, x)) % 360.0 for x, y in hole_centers)
        diffs = [((angles[(i + 1) % 6] - angles[i]) % 360.0) for i in range(6)]
        assert all(abs(d - 60.0) < 0.2 for d in diffs), f"相邻孔夹角偏离 60°: {diffs}"

        # 2. 厚度 2mm 不应被静默改为 3mm
        thin_code = (
            "from build123d import *\n"
            "from machining_cad import gb_flange\n"
            "def build(params):\n"
            "    return gb_flange(outer_diameter=120, bore_diameter=50, thickness=2.0, "
            "bolt_circle_diameter=90, bolt_hole_diameter=9, bolt_count=6, hub_height=0, chamfer_size=0)\n"
        )
        r_thin = execute_cad_script(thin_code, tmp_dir / "thin_flange", use_cache=False)
        assert r_thin.ok, r_thin.error
        assert abs(r_thin.metrics["bbox_mm"]["z"] - 2.0) < 0.05

        # 3. 36 孔在 Ø92mm 分布圆上重叠 -> 必须显式失败而非静默截断为 32
        too_many_code = (
            "from build123d import *\n"
            "from machining_cad import gb_flange\n"
            "def build(params):\n"
            "    return gb_flange(outer_diameter=120, bore_diameter=45, thickness=16, "
            "bolt_circle_diameter=92, bolt_hole_diameter=11, bolt_count=36, hub_height=0)\n"
        )
        r_many = execute_cad_script(too_many_code, tmp_dir / "many_bolts", use_cache=False)
        assert not r_many.ok and "冲突" in (r_many.error or "")

        # 4. 法兰模板复现算例：外径120、凸台68、孔径11、分布圆70 -> 必须报错干涉，不能静默改为 81.2mm
        flange_tpl = next(t for t in TEMPLATES if t.id == "flange")
        r_conflict = execute_cad_script(
            flange_tpl.code,
            tmp_dir / "flange_conflict",
            params={"bolt_circle_diameter": 70.0},
            use_cache=False,
        )
        assert not r_conflict.ok and "干涉" in (r_conflict.error or "")

        # 5. 安装板厚度由 10mm 调至 15mm，板厚变化且孔位/孔径不变、通孔仍贯穿
        plate_code = (
            "from build123d import *\n"
            "from machining_cad import metric_bolt_pattern_plate\n"
            "PARAMS = {'thickness': {'value': 10.0, 'min': 4.0, 'max': 30.0, 'step': 1.0, 'unit': 'mm', 'label': '板厚'}}\n"
            "def build(params):\n"
            "    t = float((params or {}).get('thickness', 10.0))\n"
            "    return metric_bolt_pattern_plate(length=100, width=80, thickness=t, bolt_spec='M6', hole_type='through', center_hole_diameter=20)\n"
        )
        p10 = execute_cad_script(plate_code, tmp_dir / "plate10", params={"thickness": 10.0}, use_cache=False)
        p15 = execute_cad_script(plate_code, tmp_dir / "plate15", params={"thickness": 15.0}, use_cache=False)
        assert p10.ok and p15.ok
        assert p10.metrics["bbox_mm"] == {"x": 100.0, "y": 80.0, "z": 10.0}
        assert p15.metrics["bbox_mm"] == {"x": 100.0, "y": 80.0, "z": 15.0}
        # 15mm 体积应严格等于 10mm 体积的 1.5 倍（证明所有通孔贯穿且孔径/孔位完全一致）
        assert abs(p15.metrics["volume_mm3"] - p10.metrics["volume_mm3"] * 1.5) < 1.0


def test_cache_aba_switch_and_preview_export_consistency() -> None:
    """回归验证：A -> B -> A 缓存命中后四视图 PNG 与 STEP 一致，preview_only 调参后下载与当前参数一致。"""
    from build123d import import_step
    from machining_unified.text_to_cad.service import _artifact_dir, _load_session, _read_inspection_png_key

    client = TestClient(app)
    tpl = client.post("/api/text-to-cad/templates/flange")
    assert tpl.status_code == 200
    tpl_data = tpl.json()
    sid = tpl_data["session_id"]
    a_params = dict(tpl_data["resolved_params"])
    a_params.update({"outer_diameter": 120.0, "bolt_count": 6})
    b_params = dict(a_params)
    b_params.update({"outer_diameter": 150.0, "bolt_count": 8})

    try:
        # A (outer=120, bolts=6) 完整构建并生成四视图 PNG
        a1_resp = client.post(
            f"/api/text-to-cad/sessions/{sid}/rebuild",
            json={"params": a_params, "preview_only": False},
        )
        assert a1_resp.status_code == 200
        a_build_key = a1_resp.json()["build_key"]
        png_a1 = client.get(f"/api/text-to-cad/sessions/{sid}/inspection.png")
        assert png_a1.status_code == 200 and len(png_a1.content) > 1000
        assert _read_inspection_png_key(_artifact_dir(sid, _load_session(sid))) == a_build_key

        # 切换到 B (outer=150, bolts=8) 并生成四视图 PNG
        b_resp = client.post(
            f"/api/text-to-cad/sessions/{sid}/rebuild",
            json={"params": b_params, "preview_only": False},
        )
        assert b_resp.status_code == 200
        b_data = b_resp.json()
        b_build_key = b_data["build_key"]
        assert b_build_key != a_build_key
        png_b = client.get(f"/api/text-to-cad/sessions/{sid}/inspection.png")
        assert png_b.status_code == 200
        assert _read_inspection_png_key(_artifact_dir(sid, _load_session(sid))) == b_build_key

        # 切回 A (outer=120, bolts=6) 命中缓存
        a2_resp = client.post(
            f"/api/text-to-cad/sessions/{sid}/rebuild",
            json={"params": a_params, "preview_only": False},
        )
        assert a2_resp.status_code == 200
        a2_data = a2_resp.json()
        assert a2_data["cache_hit"] is True
        assert a2_data["build_key"] == a_build_key
        # 缓存恢复后旧 B 图必须已被清除，再次获取四视图应重绘并绑定 A 的 build_key
        png_a2 = client.get(f"/api/text-to-cad/sessions/{sid}/inspection.png")
        assert png_a2.status_code == 200
        assert _read_inspection_png_key(_artifact_dir(sid, _load_session(sid))) == a_build_key
        assert png_a2.content != png_b.content

        # 回读下载的 STEP 外径应严格为 120mm
        step_a = client.get(f"/api/text-to-cad/sessions/{sid}/download/step")
        assert step_a.status_code == 200
        with tempfile.TemporaryDirectory() as tmp:
            sp = Path(tmp) / "a.step"
            sp.write_bytes(step_a.content)
            bb = import_step(str(sp)).bounding_box()
            assert abs((bb.max.X - bb.min.X) - 120.0) < 0.2

        # 仅通过 preview_only=True 滑块改变厚度为 24mm（总高 24+18=42mm），再直接下载 STEP
        prev_resp = client.post(
            f"/api/text-to-cad/sessions/{sid}/rebuild",
            json={"params": {"outer_diameter": 120.0, "bolt_count": 6, "flange_thickness": 24.0}, "preview_only": True},
        )
        assert prev_resp.status_code == 200
        assert abs(prev_resp.json()["metrics"]["bbox_mm"]["z"] - 42.0) < 0.1
        step_prev = client.get(f"/api/text-to-cad/sessions/{sid}/download/step")
        assert step_prev.status_code == 200
        with tempfile.TemporaryDirectory() as tmp:
            sp = Path(tmp) / "prev.step"
            sp.write_bytes(step_prev.content)
            bb = import_step(str(sp)).bounding_box()
            assert abs((bb.max.Z - bb.min.Z) - 42.0) < 0.2
    finally:
        client.delete(f"/api/text-to-cad/sessions/{sid}")


def test_review_p0_failed_session_export_and_mesh_isolation() -> None:
    """复审 P0-01 & P0-02：首次失败拒绝所有导出/归档/查重且返回空预览；修改失败不污染原成功网格与 STEP；兼容有效旧会话。"""
    from build123d import import_step
    from machining_unified.text_to_cad.service import _load_session, _save_session, _session_dir

    client = TestClient(app)
    two_solids_code = (
        "from build123d import *\n"
        "def build(params):\n"
        "    return Compound(children=[Box(30, 30, 10), Pos(60, 0, 0) * Box(10, 10, 10)])\n"
    )

    # P0-01: 新会话连续 3 次返回分离实体 -> 预览为空、保留 draft_code，STEP/STL/交付包/归档/相似检索全部拒绝
    with (
        patch(
            "machining_unified.text_to_cad.service.generate_cad_code",
            return_value=("分离底座", two_solids_code, "deepseek-chat", [], {"prompt": 30, "completion": 30}),
        ),
        patch(
            "machining_unified.text_to_cad.service.repair_cad_code",
            side_effect=[("仍分离1", two_solids_code), ("仍分离2", two_solids_code)],
        ),
    ):
        r = client.post("/api/text-to-cad/generate", json={"prompt": "生成一个单零件底座"})
        assert r.status_code == 200
        d = r.json()
        sid_fail = d["session_id"]
        try:
            assert d["error"] and "分离" in d["error"]
            assert d["mesh"] is None
            assert d["draft_code"] == two_solids_code
            assert not (d.get("code") or "").strip()

            assert client.get(f"/api/text-to-cad/sessions/{sid_fail}/download/step").status_code == 404
            assert client.get(f"/api/text-to-cad/sessions/{sid_fail}/download/stl").status_code == 404
            assert client.get(f"/api/text-to-cad/sessions/{sid_fail}/download-package").status_code == 404
            assert client.post(f"/api/text-to-cad/sessions/{sid_fail}/archive", json={}).status_code == 404
            assert client.get(f"/api/text-to-cad/sessions/{sid_fail}/similar?top_k=3").status_code == 404
        finally:
            client.delete(f"/api/text-to-cad/sessions/{sid_fail}")

    # P0-02: 成功构建法兰后制造连续失败 -> 原代码、网格、STEP 必须与失败前完全一致
    tpl = client.post("/api/text-to-cad/templates/flange")
    assert tpl.status_code == 200
    orig = tpl.json()
    sid = orig["session_id"]
    orig_mesh = orig["mesh"]
    orig_code = orig["code"]
    orig_build_id = orig["build_id"]
    assert orig_mesh and len(orig_mesh["vertices"]) > 0
    try:
        with (
            patch(
                "machining_unified.text_to_cad.service.generate_cad_code",
                return_value=("破坏性修改", two_solids_code, "deepseek-chat", [], {"prompt": 30, "completion": 30}),
            ),
            patch(
                "machining_unified.text_to_cad.service.repair_cad_code",
                side_effect=[("仍分离1", two_solids_code), ("仍分离2", two_solids_code)],
            ),
        ):
            bad = client.post("/api/text-to-cad/generate", json={"session_id": sid, "prompt": "修改为单零件法兰"})
            assert bad.status_code == 200
            bd = bad.json()
            assert bd["error"] and "分离" in bd["error"]
            assert bd["code"] == orig_code
            assert bd["build_id"] == orig_build_id
            assert bd["mesh"] == orig_mesh

        # 重新打开会话并下载 STEP，必须仍为原 120mm 法兰
        reopened = client.get(f"/api/text-to-cad/sessions/{sid}").json()
        assert reopened["mesh"] == orig_mesh
        step_resp = client.get(f"/api/text-to-cad/sessions/{sid}/download/step")
        assert step_resp.status_code == 200
        with tempfile.TemporaryDirectory() as tmp:
            sp = Path(tmp) / "orig.step"
            sp.write_bytes(step_resp.content)
            bb = import_step(str(sp)).bounding_box()
            assert abs((bb.max.X - bb.min.X) - 120.0) < 0.2

        # 兼容有效旧会话：移除 build_key/materialized_build_key/artifact_dir 并将旧 STEP/STL 放回根目录，仍可正常下载
        import shutil
        from machining_unified.text_to_cad.service import _artifact_dir

        legacy = _load_session(sid)
        old_adir = _artifact_dir(sid, legacy)
        sdir_root = _session_dir(sid)
        if old_adir != sdir_root:
            shutil.copy2(old_adir / "model.step", sdir_root / "model.step")
            shutil.copy2(old_adir / "model.stl", sdir_root / "model.stl")
        legacy.pop("build_key", None)
        legacy.pop("materialized_build_key", None)
        legacy.pop("artifact_dir", None)
        _save_session(sid, legacy)
        assert (sdir_root / "model.step").is_file()
        assert client.get(f"/api/text-to-cad/sessions/{sid}/download/step").status_code == 200
    finally:
        client.delete(f"/api/text-to-cad/sessions/{sid}")


def test_review_p1_vlm_reject_without_issues_and_stale_score_reset() -> None:
    """复审 P1-03 & P1-04：VLM 明确拒绝但无明细必须拦截；重建/回退后不沿用旧构建评分，手动审图重新绑定。"""
    client = TestClient(app)
    single_code = "from build123d import *\ndef build(params):\n    return Box(40, 40, 12)\n"

    # P1-03a: 视觉明确拒绝且 issues 为空 -> 必须触发纠错并最终判失败（不可静默放行）
    with (
        patch(
            "machining_unified.text_to_cad.service.get_vlm_status",
            return_value={"configured": True, "model": "mock-vlm"},
        ),
        patch(
            "machining_unified.text_to_cad.service.generate_cad_code",
            return_value=("初版块", single_code, "deepseek-chat", [], {"prompt": 20, "completion": 20}),
        ),
        patch(
            "machining_unified.text_to_cad.service.repair_cad_code",
            side_effect=[("修1", single_code), ("修2", single_code)],
        ),
        patch(
            "machining_unified.text_to_cad.service.critique_four_view_png",
            return_value={"enabled": True, "model": "mock-vlm", "approved": False, "score": 30, "issues": [], "summary": "reject"},
        ),
    ):
        r = client.post("/api/text-to-cad/generate", json={"prompt": "生成一个带孔底座"})
        assert r.status_code == 200
        d = r.json()
        try:
            assert d["error"] and "reject" in d["error"]
            assert d["attempts"] == 3
            assert not d.get("build_id")
        finally:
            client.delete(f"/api/text-to-cad/sessions/{d['session_id']}")

    # P1-03b: 视觉明确拒绝且有明细 -> 同样拦截；未配置视觉服务 -> 正常通过
    with (
        patch(
            "machining_unified.text_to_cad.service.get_vlm_status",
            return_value={"configured": False, "model": None},
        ),
        patch(
            "machining_unified.text_to_cad.service.generate_cad_code",
            return_value=("初版块", single_code, "deepseek-chat", [], {"prompt": 20, "completion": 20}),
        ),
    ):
        r_off = client.post("/api/text-to-cad/generate", json={"prompt": "生成一个简单方块"})
        assert r_off.status_code == 200
        d_off = r_off.json()
        try:
            assert d_off["error"] is None
            assert d_off["build_id"]
        finally:
            client.delete(f"/api/text-to-cad/sessions/{d_off['session_id']}")

    # P1-04: 已有 98 分评分 -> 改参重建/版本回退后旧评分必须清空；手动审图重新绑定当前 build_key
    tpl = client.post("/api/text-to-cad/templates/flange")
    assert tpl.status_code == 200
    sid = tpl.json()["session_id"]
    try:
        with patch(
            "machining_unified.text_to_cad.service.critique_four_view_png",
            return_value={"enabled": True, "model": "mock-vlm", "approved": True, "score": 98, "issues": [], "summary": "ok"},
        ):
            va = client.post(f"/api/text-to-cad/sessions/{sid}/visual-audit")
            assert va.status_code == 200
            assert va.json()["visual_audit"]["score"] == 98
            old_bk = va.json()["build_key"]
            assert va.json()["visual_audit"]["build_key"] == old_bk

        # 外径从 120 改为 150 重建 -> build_key 变化，旧 98 分必须清空
        rb = client.post(f"/api/text-to-cad/sessions/{sid}/rebuild", json={"params": {"outer_diameter": 150.0}})
        assert rb.status_code == 200
        assert rb.json()["build_key"] != old_bk
        assert rb.json()["visual_audit"] is None

        # 手改代码产出 v2 并赋予 91 分，再回退到 v1 -> v1 不得沿用 v2 的 91 分
        v2 = client.post(f"/api/text-to-cad/sessions/{sid}/rebuild", json={"code": single_code})
        assert v2.status_code == 200
        with patch(
            "machining_unified.text_to_cad.service.critique_four_view_png",
            return_value={"enabled": True, "model": "mock-vlm", "approved": True, "score": 91, "issues": [], "summary": "v2 ok"},
        ):
            va2 = client.post(f"/api/text-to-cad/sessions/{sid}/visual-audit")
            assert va2.status_code == 200 and va2.json()["visual_audit"]["score"] == 91
        rev = client.post(f"/api/text-to-cad/sessions/{sid}/revert/1")
        assert rev.status_code == 200
        assert rev.json()["visual_audit"] is None
    finally:
        client.delete(f"/api/text-to-cad/sessions/{sid}")


def test_review_p1_small_positive_hub_and_chamfer_fidelity() -> None:
    """复审 P1-05：零值不生成、正值小凸台（0.5mm）与小倒角（0.05mm）按输入精确反映到实体与 STEP 中。"""
    from build123d import import_step

    flange_tpl = next(t for t in TEMPLATES if t.id == "flange")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        # 1. 凸台高度 0.0 / 0.5 / 1.0 mm 分别构建并回读 STEP 高度
        for hub_h, exp_z in ((0.0, 16.0), (0.5, 16.5), (1.0, 17.0)):
            r = execute_cad_script(
                flange_tpl.code,
                tmp_dir / f"hub_{hub_h}",
                params={"flange_thickness": 16.0, "hub_height": hub_h, "chamfer_size": 0.0},
                use_cache=False,
            )
            assert r.ok, f"hub_height={hub_h} failed: {r.error}"
            assert abs(r.metrics["bbox_mm"]["z"] - exp_z) < 0.05
            bb = import_step(str(tmp_dir / f"hub_{hub_h}" / "model.step")).bounding_box()
            assert abs((bb.max.Z - bb.min.Z) - exp_z) < 0.05

        # 2. gb_flange 同样验证 0.5 mm 凸台 -> 总高 16.5 mm
        fn_code = (
            "from build123d import *\n"
            "from machining_cad import gb_flange\n"
            "def build(params):\n"
            "    return gb_flange(outer_diameter=120, bore_diameter=45, thickness=16, "
            "bolt_circle_diameter=92, bolt_hole_diameter=11, bolt_count=6, hub_diameter=68, hub_height=0.5, chamfer_size=0.0)\n"
        )
        r_fn = execute_cad_script(fn_code, tmp_dir / "fn_hub_05", use_cache=False)
        assert r_fn.ok, r_fn.error
        assert abs(r_fn.metrics["bbox_mm"]["z"] - 16.5) < 0.05

        # 3. 倒角 0.0 vs 0.05 mm：0.05 mm 不应被静默忽略，体积应严格小于无倒角版本
        r_ch0 = execute_cad_script(
            flange_tpl.code,
            tmp_dir / "ch_0",
            params={"flange_thickness": 16.0, "hub_height": 0.0, "chamfer_size": 0.0},
            use_cache=False,
        )
        r_ch005 = execute_cad_script(
            flange_tpl.code,
            tmp_dir / "ch_005",
            params={"flange_thickness": 16.0, "hub_height": 0.0, "chamfer_size": 0.05},
            use_cache=False,
        )
        assert r_ch0.ok and r_ch005.ok
        assert r_ch005.metrics["volume_mm3"] < r_ch0.metrics["volume_mm3"]


def test_concurrent_visual_audit_does_not_overwrite_newer_rebuild() -> None:
    """并发回归：视觉审图进行期间并发执行参数重建，旧审图返回后不得覆盖新模型或挂上旧评分。"""
    import threading
    from machining_unified.text_to_cad.service import rebuild_session, run_visual_audit_for_session

    client = TestClient(app)
    tpl = client.post("/api/text-to-cad/templates/flange")
    assert tpl.status_code == 200
    sid = tpl.json()["session_id"]

    entered_vlm = threading.Event()
    release_vlm = threading.Event()
    audit_result_holder: dict = {}

    def _slow_vlm(*args, **kwargs):
        entered_vlm.set()
        assert release_vlm.wait(timeout=15.0), "等待主线程重建超时"
        return {"enabled": True, "model": "mock-vlm", "approved": True, "score": 98, "issues": [], "summary": "old 120mm"}

    try:
        with patch("machining_unified.text_to_cad.service.critique_four_view_png", side_effect=_slow_vlm):
            t = threading.Thread(target=lambda: audit_result_holder.update(run_visual_audit_for_session(sid)))
            t.start()
            assert entered_vlm.wait(timeout=15.0), "VLM 线程未进入审图"

            # 在 VLM 阻塞期间，并发将外径从 120mm 重建为 150mm
            rebuilt = rebuild_session(sid, params={"outer_diameter": 150.0})
            new_bk = rebuilt["build_key"]
            assert rebuilt["metrics"]["bbox_mm"]["x"] == 150.0

            # 放行旧 VLM 审图完成
            release_vlm.set()
            t.join(timeout=15.0)
            assert not t.is_alive()

        # 验证最终磁盘会话仍为 150mm 新模型，且未挂上旧 98 分
        latest = client.get(f"/api/text-to-cad/sessions/{sid}").json()
        assert latest["build_key"] == new_bk
        assert latest["metrics"]["bbox_mm"]["x"] == 150.0
        assert latest["visual_audit"] is None
    finally:
        client.delete(f"/api/text-to-cad/sessions/{sid}")


def test_interrupted_artifact_commit_never_produces_mixed_version() -> None:
    """原子性回归：候选文件提交中途抛异常中断，原版本 STEP/STL/mesh 必须 100% 一致且不残留临时目录。"""
    import shutil as _shutil
    from machining_unified.text_to_cad.service import _load_session, _session_dir, rebuild_session

    client = TestClient(app)
    tpl = client.post("/api/text-to-cad/templates/flange")
    assert tpl.status_code == 200
    orig = tpl.json()
    sid = orig["session_id"]
    orig_bk = orig["build_key"]
    orig_adir = _load_session(sid).get("artifact_dir")
    orig_mesh = orig["mesh"]
    orig_step = client.get(f"/api/text-to-cad/sessions/{sid}/download/step").content
    orig_stl = client.get(f"/api/text-to-cad/sessions/{sid}/download/stl").content

    real_copy2 = _shutil.copy2
    call_count = {"n": 0}

    def _flaky_copy2(src, dst, *args, **kwargs):
        # 仅拦截往 builds/.tmp_* 写入时的第 2 个文件，模拟提交中途磁盘满/崩溃
        if ".tmp_" in str(dst):
            call_count["n"] += 1
            if call_count["n"] == 2:
                raise OSError("simulated disk full during commit")
        return real_copy2(src, dst, *args, **kwargs)

    try:
        with patch("machining_unified.text_to_cad.service.shutil.copy2", side_effect=_flaky_copy2):
            failed = False
            try:
                rebuild_session(sid, params={"outer_diameter": 150.0}, preview_only=False)
            except OSError as exc:
                failed = "simulated disk full" in str(exc)
            assert failed, "应当触发模拟提交中断异常"

        # 验证 session 指针、STEP、STL、mesh 与中断前 100% 一致，无混合版本
        after = _load_session(sid)
        assert after["build_key"] == orig_bk
        assert after.get("artifact_dir") == orig_adir
        assert client.get(f"/api/text-to-cad/sessions/{sid}").json()["mesh"] == orig_mesh
        assert client.get(f"/api/text-to-cad/sessions/{sid}/download/step").content == orig_step
        assert client.get(f"/api/text-to-cad/sessions/{sid}/download/stl").content == orig_stl

        # 验证 builds/ 下无残留 .tmp_* 目录
        builds_root = _session_dir(sid) / "builds"
        if builds_root.is_dir():
            assert not any(p.name.startswith(".tmp_") for p in builds_root.iterdir())
    finally:
        client.delete(f"/api/text-to-cad/sessions/{sid}")


def test_assembly_interference_detection_dfm_and_auto_repair() -> None:
    """回归验证：OCCT 装配体精确干涉检测能抓出穿模体积、DFM 标红扣分，并在 AI 装配生成闭环触发自动修复。"""
    clashing_asm = (
        "from build123d import *\n"
        "def build(params):\n"
        "    a = Box(40, 40, 20)\n"
        "    b = Pos(10, 0, 0) * Box(30, 20, 20)\n"
        "    a.label = '底座'\n"
        "    b.label = '滑块'\n"
        "    return Compound(children=[a, b])\n"
    )
    clean_asm = (
        "from build123d import *\n"
        "def build(params):\n"
        "    a = Box(40, 40, 20)\n"
        "    b = Pos(45, 0, 0) * Box(30, 20, 20)\n"
        "    a.label = '底座'\n"
        "    b.label = '滑块'\n"
        "    return Compound(children=[a, b])\n"
    )

    with tempfile.TemporaryDirectory() as tmp:
        r_clash = execute_cad_script(clashing_asm, Path(tmp) / "clash", use_cache=False, preview_only=True)
        assert r_clash.ok, r_clash.error
        interferences = r_clash.metrics.get("interferences") or []
        assert len(interferences) == 1
        assert interferences[0]["part_a"] == "底座" and interferences[0]["part_b"] == "滑块"
        assert interferences[0]["volume_mm3"] > 5000.0
        dfm_clash = evaluate_dfm(r_clash.metrics, prompt="双件装配体")
        assert any(c["code"] == "ASSEMBLY_INTERFERENCE" and c["level"] == "fail" for c in dfm_clash["checks"])

        r_clean = execute_cad_script(clean_asm, Path(tmp) / "clean", use_cache=False, preview_only=True)
        assert r_clean.ok, r_clean.error
        assert r_clean.metrics.get("interferences") == []
        dfm_clean = evaluate_dfm(r_clean.metrics, prompt="双件装配体")
        assert any(c["code"] == "ASSEMBLY_INTERFERENCE_OK" and c["level"] == "pass" for c in dfm_clean["checks"])

    # 验证 AI 装配体生成闭环：首版穿模自动触发 repair_cad_code，修复为无干涉装配体后验收通过
    client = TestClient(app)
    with (
        patch(
            "machining_unified.text_to_cad.service.get_vlm_status",
            return_value={"configured": False, "model": None},
        ),
        patch(
            "machining_unified.text_to_cad.service.generate_cad_code",
            return_value=("初版装配体", clashing_asm, "deepseek-chat", [], {"prompt": 40, "completion": 40}),
        ),
        patch(
            "machining_unified.text_to_cad.service.repair_cad_code",
            return_value=("已消除滑块与底座穿模干涉", clean_asm),
        ) as mock_repair,
    ):
        resp = client.post("/api/text-to-cad/generate", json={"prompt": "生成一个底座和滑块装配体"})
        assert resp.status_code == 200
        data = resp.json()
        try:
            assert data["error"] is None
            assert data["attempts"] == 2
            assert mock_repair.call_count == 1
            err_passed = str(mock_repair.call_args.kwargs.get("error") or "")
            assert "穿模干涉" in err_passed and "重叠区 X:" in err_passed
            assert data["metrics"]["interferences"] == []
        finally:
            client.delete(f"/api/text-to-cad/sessions/{data['session_id']}")

    # 验证软门禁兜底：3 次尝试后仍残留装配穿模但 B-Rep 有效 -> 不空手报错，成功交付模型并在 DFM 标红提示
    with (
        patch(
            "machining_unified.text_to_cad.service.get_vlm_status",
            return_value={"configured": False, "model": None},
        ),
        patch(
            "machining_unified.text_to_cad.service.generate_cad_code",
            return_value=("初版装配体", clashing_asm, "deepseek-chat", [], {"prompt": 40, "completion": 40}),
        ),
        patch(
            "machining_unified.text_to_cad.service.repair_cad_code",
            side_effect=[("尝试修复1", clashing_asm), ("尝试修复2", clashing_asm)],
        ),
    ):
        resp2 = client.post("/api/text-to-cad/generate", json={"prompt": "生成一个底座和滑块装配体"})
        assert resp2.status_code == 200
        d2 = resp2.json()
        try:
            assert d2["error"] is None
            assert d2["attempts"] == 3
            assert d2["build_id"]
            assert d2["mesh"] is not None
            assert any(c["code"] == "ASSEMBLY_INTERFERENCE" and c["level"] == "fail" for c in d2["dfm"]["checks"])
            assert any("仍残留" in str(h.get("content") or "") for h in d2["history"] if h.get("role") == "assistant")
        finally:
            client.delete(f"/api/text-to-cad/sessions/{d2['session_id']}")


def test_cut_clearance_eliminates_assembly_clash() -> None:
    """回归验证：cut_clearance 能对 4 根 Ø6 定位销各自原位扣除避让孔，将穿模装配体彻底清零。"""
    code = (
        "from build123d import *\n"
        "from machining_cad import cut_clearance\n"
        "def build(params):\n"
        "    clamp = Box(80, 60, 10, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
        "    clamp.label = '压扣'\n"
        "    with BuildPart() as pin_p:\n"
        "        with Locations((25, 18, -2), (-25, 18, -2), (25, -18, -2), (-25, -18, -2)):\n"
        "            Cylinder(radius=3.0, height=16.0, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
        "    pins = pin_p.part\n"
        "    pins.label = '定位销'\n"
        "    clamp = cut_clearance(clamp, pins, clearance=0.2)\n"
        "    return Compound(children=[clamp, pins])\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        r = execute_cad_script(code, Path(tmp) / "cleared", use_cache=False, preview_only=True)
        assert r.ok, r.error
        assert r.metrics["is_valid"] is True
        assert r.metrics["solids"] == 5
        assert r.metrics.get("interferences") == []
        dfm = evaluate_dfm(r.metrics, prompt="压扣定位销装配体")
        assert any(c["code"] == "ASSEMBLY_INTERFERENCE_OK" and c["level"] == "pass" for c in dfm["checks"])


def test_geometry_audit_facts_detects_holes_z_layers_and_partial_holes() -> None:
    """回归验证：OCCT 几何审图事实准确聚合孔表、Z 分层，并识别被槽壁切残的非完整圆柱孔与 DFM 告警。"""
    from machining_unified.text_to_cad.visual_critic import _format_geometry_audit_for_vlm

    # 构造 100x100x20 板：顶面开一条宽 20 深 10 的槽（Y in [20, 40]），
    # 2 个完整 Ø10 孔在 (0, -25) 和 (25, -25)，以及 1 个压在槽壁 Y=20 边缘的 Ø8 残缺孔
    code = (
        "from build123d import *\n"
        "def build(params):\n"
        "    with BuildPart() as p:\n"
        "        Box(100, 100, 20, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
        "        with BuildSketch(Plane.XY.offset(21.0)):\n"
        "            with Locations((0, 30)):\n"
        "                Rectangle(104, 20)\n"
        "        extrude(amount=-11.0, mode=Mode.SUBTRACT)\n"
        "        with BuildSketch(Plane.XY.offset(21.0)):\n"
        "            with Locations((0, -25), (25, -25)):\n"
        "                Circle(5.0)\n"
        "        extrude(amount=-22.0, mode=Mode.SUBTRACT)\n"
        "        with BuildSketch(Plane.XY.offset(21.0)):\n"
        "            with Locations((0, 21.0)):\n"
        "                Circle(4.0)\n"
        "        extrude(amount=-22.0, mode=Mode.SUBTRACT)\n"
        "    return p.part\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        r = execute_cad_script(code, Path(tmp) / "audit_plate", use_cache=False, preview_only=True)
        assert r.ok, r.error
        audit = r.metrics.get("geometry_audit") or {}
        hole_summary = audit.get("hole_summary") or []
        assert any(h["diameter_mm"] == 10.0 and h["count"] == 2 for h in hole_summary), hole_summary
        z_vals = [z["z_mm"] for z in (audit.get("z_face_layers") or [])]
        assert 0.0 in z_vals and 10.0 in z_vals and 20.0 in z_vals, z_vals
        partial = audit.get("partial_holes") or []
        assert any(abs(p["diameter_mm"] - 8.0) < 0.2 for p in partial), partial

        dfm = evaluate_dfm(r.metrics, prompt="带槽安装板")
        assert any(c["code"] == "PARTIAL_BROKEN_HOLES" for c in dfm["checks"])

        vlm_text = _format_geometry_audit_for_vlm(r.metrics)
        assert "Ø10.0mm × 2个" in vlm_text
        assert "非完整圆柱孔" in vlm_text
        assert "Z=10.0mm" in vlm_text


def test_refine_prompt_endpoint() -> None:
    """回归验证：AI 提示词润色接口正常返回 5 段式工业提示词与国标标签。"""
    client = TestClient(app)
    with patch(
        "machining_unified.text_to_cad.generator._invoke_chat",
        return_value=("【零件类型】单件精密支架\n【总体尺寸与基准】80×50×12mm，底面Z=0", 120, 90),
    ):
        resp = client.post(
            "/api/text-to-cad/refine-prompt",
            json={"prompt": "画个80x50带M6沉头孔的安装板"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert "【零件类型】" in data["refined_prompt"]
        assert "GB/T 5277 螺栓过孔与沉头孔" in data["kb_tags"]


def test_drawing_upload_png_pdf_limits_and_invalid_files() -> None:
    """回归验证：工程图上传支持 PNG/PDF（含矢量标注提取）、合计上限 4 张、非法格式与损坏文件拦截。"""
    import io
    from PIL import Image
    import pymupdf

    client = TestClient(app)

    # 1. PNG 上传（高分辨率保留 + 缩略图生成）
    buf = io.BytesIO()
    Image.new("RGB", (1800, 1200), color=(255, 255, 255)).save(buf, format="PNG")
    png_bytes = buf.getvalue()

    r_png = client.post(
        "/api/text-to-cad/upload-drawings",
        files=[("files", ("holder_top.png", png_bytes, "image/png"))],
    )
    assert r_png.status_code == 200, r_png.text
    d_png = r_png.json()
    assert d_png["count"] == 1
    img0 = d_png["images"][0]
    assert img0["image_id"].startswith("img_")
    assert img0["width"] == 1800 and img0["height"] == 1200
    assert img0["thumbnail_data_url"].startswith("data:image/png;base64,")

    # 2. 多页矢量 PDF 上传（6 页应被上限截断为剩余可用张数，且成功提取原生矢量文本）
    pdf_doc = pymupdf.open()
    for idx in range(6):
        page = pdf_doc.new_page(width=400, height=300)
        page.insert_text((40, 60), f"View {idx + 1}: 85x43x15.5 4xD3.4")
    pdf_bytes = pdf_doc.tobytes()
    pdf_doc.close()

    r_pdf = client.post(
        "/api/text-to-cad/upload-drawings",
        files=[("files", ("holder_views.pdf", pdf_bytes, "application/pdf"))],
        data={"existing_count": "1"},
    )
    assert r_pdf.status_code == 200, r_pdf.text
    d_pdf = r_pdf.json()
    assert d_pdf["count"] == 3  # 已有 1 张，PDF 最多再取 3 页凑齐 4 张
    assert d_pdf["images"][0]["source_type"] == "pdf_page"
    assert d_pdf["images"][0]["vector_text_len"] > 10

    # 3. 超出 4 张上限与非法格式拦截
    r_full = client.post(
        "/api/text-to-cad/upload-drawings",
        files=[("files", ("extra.png", png_bytes, "image/png"))],
        data={"existing_count": "4"},
    )
    assert r_full.status_code == 400

    r_bad = client.post(
        "/api/text-to-cad/upload-drawings",
        files=[("files", ("notes.txt", b"not an image", "text/plain"))],
    )
    assert r_bad.status_code == 400

    r_corrupt = client.post(
        "/api/text-to-cad/upload-drawings",
        files=[("files", ("broken.png", b"corrupt-bytes", "image/png"))],
    )
    assert r_corrupt.status_code == 400


def test_verify_metrics_against_spec_deterministic_checks() -> None:
    """回归验证：OCCT 实测指标与图纸结构化规格的确定性核验（区分高置信度标注与低置信度估算）。"""
    from machining_unified.text_to_cad.drawing_vision import verify_metrics_against_spec

    spec = {
        "unit": "mm",
        "datum": {"origin": "bottom_center", "up_axis": "Z"},
        "bounding_box": {"length": 85.0, "width": 43.0, "height": 15.5, "source": "drawing_annotation"},
        "holes": [
            {
                "type": "counterbore",
                "diameter": 3.4,
                "counterbore_diameter": 6.0,
                "count": 4,
                "source": "drawing_annotation",
            },
            {
                "type": "blind",
                "diameter": 2.5,
                "count": 4,
                "source": "visual_estimation",
                "requires_confirmation": True,
            },
        ],
    }

    ok_metrics = {
        "bbox_mm": {"x": 85.0, "y": 43.0, "z": 15.5},
        "geometry_audit": {
            "hole_summary": [
                {"diameter_mm": 3.4, "count": 4},
                {"diameter_mm": 6.0, "count": 4},
            ]
        },
    }
    assert verify_metrics_against_spec(ok_metrics, spec) == []

    bad_metrics = {
        "bbox_mm": {"x": 85.0, "y": 43.0, "z": 22.0},
        "geometry_audit": {
            "hole_summary": [
                {"diameter_mm": 3.4, "count": 2},
                {"diameter_mm": 6.0, "count": 0},
            ]
        },
    }
    issues = verify_metrics_against_spec(bad_metrics, spec)
    assert any("外包尺寸" in x or "总高度" in x for x in issues), issues
    assert any("Ø3.4mm" in x for x in issues), issues
    assert any("Ø6mm" in x for x in issues), issues
    # 低置信度 visual_estimation 不应误触发硬拦截
    assert not any("Ø2.5mm" in x for x in issues), issues


def test_multimodal_generate_pure_image_reuse_repair_dual_critic_and_revert() -> None:
    """回归验证：纯图生成、预提取规格复用不重复识图、自动修复保留图纸规格、全量4图双图验收、失败保护与版本回退。"""
    import io
    from PIL import Image

    client = TestClient(app)

    # 上传 4 张测试参考图
    img_ids: list[str] = []
    for idx in range(4):
        buf = io.BytesIO()
        Image.new("RGB", (320, 240), color=(240 - idx * 20, 240, 255)).save(buf, format="PNG")
        up = client.post(
            "/api/text-to-cad/upload-drawings",
            files=[("files", (f"view_{idx + 1}.png", buf.getvalue(), "image/png"))],
            data={"existing_count": str(len(img_ids))},
        )
        assert up.status_code == 200, up.text
        img_ids.append(up.json()["images"][0]["image_id"])
    assert len(img_ids) == 4

    wrong_size_code = "from build123d import *\ndef build(params):\n    return Box(40, 20, 10)\n"
    right_size_code = "from build123d import *\ndef build(params):\n    return Box(85, 43, 15.5)\n"
    v2_code = "from build123d import *\ndef build(params):\n    return Box(85, 43, 20.0)\n"

    mock_extracted = {
        "spec_prompt": "【零件类型】U型精密支架\n【总体尺寸与基准】85×43×15.5mm，底面Z=0",
        "extracted_dims": {
            "unit": "mm",
            "datum": {"origin": "bottom_center", "up_axis": "Z"},
            "bounding_box": {"length": 85.0, "width": 43.0, "height": 15.5, "source": "drawing_annotation"},
        },
        "warnings": ["内侧倒角未标注，按 R1 估算"],
        "model": "gemini-3.5-flash-lite",
        "spec_fingerprint": "fp123",
    }

    captured_repair_kwargs: list[dict] = []
    captured_critic_kwargs: list[dict] = []

    def _fake_repair(**kwargs):
        captured_repair_kwargs.append(kwargs)
        return ("已按图纸修正外包尺寸至 85×43×15.5", right_size_code)

    def _fake_critic(png_path, user_prompt, metrics, **kwargs):
        captured_critic_kwargs.append({"prompt": user_prompt, **kwargs})
        return {
            "enabled": True,
            "approved": True,
            "score": 96,
            "summary": "双图对照通过",
            "issues": [],
            "model": "mock-vlm",
            "reference_count": len(kwargs.get("reference_image_paths") or []),
        }

    # 1. 纯图生成（prompt=""）：触发识图 -> 首次尺寸错误触发确定性纠错 -> 修复保留融合规格与 extracted_dims -> 双图验收接收全部 4 张参考图
    with (
        patch("machining_unified.text_to_cad.service.extract_spec_from_drawings", return_value=mock_extracted) as m_extract,
        patch("machining_unified.text_to_cad.service.get_vlm_status", return_value={"configured": True, "model": "mock-vlm"}),
        patch(
            "machining_unified.text_to_cad.service.generate_cad_code",
            return_value=("初版支架", wrong_size_code, "deepseek-chat", [], {"prompt": 50, "completion": 40}),
        ),
        patch("machining_unified.text_to_cad.service.repair_cad_code", side_effect=_fake_repair),
        patch("machining_unified.text_to_cad.service.critique_four_view_png", side_effect=_fake_critic),
    ):
        resp = client.post(
            "/api/text-to-cad/generate",
            json={"prompt": "", "reference_image_ids": img_ids},
        )
        assert resp.status_code == 200, resp.text
        d = resp.json()
        sid = d["session_id"]
        assert m_extract.call_count == 1
        assert d["error"] is None
        assert d["attempts"] == 2
        assert abs(d["metrics"]["bbox_mm"]["x"] - 85.0) < 0.2
        assert len(d["reference_images"]) == 4
        # 自动修复必须继承融合后的 effective_prompt 与 extracted_dims
        assert len(captured_repair_kwargs) == 1
        assert "85×43×15.5mm" in captured_repair_kwargs[0]["original_prompt"]
        assert captured_repair_kwargs[0]["extracted_dims"]["bounding_box"]["length"] == 85.0
        # 双图验收必须收到全部 4 张参考图而非截断为 2 张
        assert len(captured_critic_kwargs) == 1
        assert len(captured_critic_kwargs[0]["reference_image_paths"]) == 4

    try:
        # 2. 已预提取 extracted_dims + 人工编辑文字：不得重复调用 extract_spec_from_drawings
        with (
            patch("machining_unified.text_to_cad.service.extract_spec_from_drawings") as m_extract_2,
            patch("machining_unified.text_to_cad.service.get_vlm_status", return_value={"configured": False, "model": None}),
            patch(
                "machining_unified.text_to_cad.service.generate_cad_code",
                return_value=("改高至20mm", v2_code, "deepseek-chat", [], {"prompt": 40, "completion": 30}),
            ),
        ):
            r2 = client.post(
                "/api/text-to-cad/generate",
                json={
                    "session_id": sid,
                    "prompt": "把总高改为 20mm",
                    "reference_image_ids": img_ids[:2],
                    "extracted_dims": {
                        "unit": "mm",
                        "bounding_box": {"length": 85.0, "width": 43.0, "height": 20.0, "source": "user_override"},
                    },
                },
            )
            assert r2.status_code == 200, r2.text
            assert m_extract_2.call_count == 0
            d2 = r2.json()
            assert d2["error"] is None
            assert len(d2["reference_images"]) == 2
            assert d2["extracted_dims"]["bounding_box"]["height"] == 20.0

        # 3. 回退到 v1：应同步恢复 v1 的 4 张参考图与 15.5mm extracted_dims
        rv = client.post(f"/api/text-to-cad/sessions/{sid}/revert/1")
        assert rv.status_code == 200, rv.text
        dv = rv.json()
        assert len(dv["reference_images"]) == 4
        assert dv["extracted_dims"]["bounding_box"]["height"] == 15.5

        # 4. 纯文字请求（无图）绝不调用识图模型
        with (
            patch("machining_unified.text_to_cad.service.extract_spec_from_drawings") as m_extract_txt,
            patch("machining_unified.text_to_cad.service.get_vlm_status", return_value={"configured": False, "model": None}),
            patch(
                "machining_unified.text_to_cad.service.generate_cad_code",
                return_value=("纯文字方块", right_size_code, "deepseek-chat", [], {"prompt": 20, "completion": 20}),
            ),
        ):
            rt = client.post("/api/text-to-cad/generate", json={"prompt": "生成一个 85x43x15.5 的实心块"})
            assert rt.status_code == 200, rt.text
            assert m_extract_txt.call_count == 0
            client.delete(f"/api/text-to-cad/sessions/{rt.json()['session_id']}")
    finally:
        client.delete(f"/api/text-to-cad/sessions/{sid}")


def test_drawing_vlm_fallback_on_first_model_error() -> None:
    """回归验证：多模态识图主模型 503/超时失败时，自动回退到候选链中的下一个视觉模型。"""
    import io
    from PIL import Image
    from machining_unified.text_to_cad.drawing_vision import extract_spec_from_drawings

    with tempfile.TemporaryDirectory() as tmp:
        img_path = Path(tmp) / "t.png"
        Image.new("RGB", (200, 200), color=(255, 255, 255)).save(img_path, format="PNG")
        records = [{"image_id": "img_testfallback1", "filename": "t.png", "path": img_path, "vector_text": ""}]

        fake_chain = [
            {"model": "vlm-primary", "api_key": "k1", "base_url": "https://example.com/v1", "timeout": 10.0},
            {"model": "vlm-backup", "api_key": "k2", "base_url": "https://example.com/v1", "timeout": 10.0},
        ]
        calls: list[str] = []

        class _FakeMsg:
            content = '{"spec_prompt": "【零件类型】支架", "extracted_dims": {"unit": "mm"}, "warnings": []}'

        class _FakeChoice:
            message = _FakeMsg()

        class _FakeResp:
            choices = [_FakeChoice()]

        class _FakeCompletions:
            def create(self, **kwargs):
                calls.append(kwargs["model"])
                if kwargs["model"] == "vlm-primary":
                    raise RuntimeError("503 UNAVAILABLE")
                return _FakeResp()

        class _FakeChat:
            completions = _FakeCompletions()

        class _FakeClient:
            def __init__(self, **kwargs):
                self.chat = _FakeChat()

        with (
            patch("machining_unified.text_to_cad.drawing_vision.get_drawing_vlm_chain", return_value=fake_chain),
            patch("machining_unified.text_to_cad.drawing_vision.OpenAI", _FakeClient),
        ):
            out = extract_spec_from_drawings(records, user_text="支架")
            assert calls == ["vlm-primary", "vlm-backup"]
            assert out["model"] == "vlm-backup"
            assert "支架" in out["spec_prompt"]


def test_review_p0_final_attempt_gate_and_spec_reconciliation() -> None:
    """专项复审 P0 回归：末轮仍须核验尺寸（防错图下载）、末轮纠正成功、纯文字改高度同步更新、换图失败不继承旧图尺寸。"""
    import io
    from PIL import Image

    client = TestClient(app, headers={"X-Forwarded-For": "10.99.0.1"})

    def _upload_one(name: str) -> str:
        buf = io.BytesIO()
        Image.new("RGB", (240, 180), color=(240, 240, 240)).save(buf, format="PNG")
        r = client.post(
            "/api/text-to-cad/upload-drawings",
            files=[("files", (name, buf.getvalue(), "image/png"))],
        )
        assert r.status_code == 200, r.text
        return r.json()["images"][0]["image_id"]

    img_a = _upload_one("draw_a.png")
    img_b = _upload_one("draw_b.png")

    wrong_code = "from build123d import *\ndef build(params):\n    return Box(24, 15, 4)\n"
    ok_8_code = "from build123d import *\ndef build(params):\n    return Box(60, 30, 8)\n"
    ok_14_code = "from build123d import *\ndef build(params):\n    return Box(60, 30, 14)\n"
    spec_60_30_8 = {
        "unit": "mm",
        "datum": {"origin": "bottom_center", "up_axis": "Z"},
        "bounding_box": {"length": 60.0, "width": 30.0, "height": 8.0, "source": "drawing_annotation"},
    }

    # 1. 首次建模 3 轮全错（24x15x4 vs 60x30x8）：末轮绝不放行，STEP 必须 404
    with (
        patch("machining_unified.text_to_cad.service.get_vlm_status", return_value={"configured": False, "model": None}),
        patch(
            "machining_unified.text_to_cad.service.generate_cad_code",
            return_value=("错尺寸", wrong_code, "deepseek-chat", [], {"prompt": 20, "completion": 20}),
        ),
        patch(
            "machining_unified.text_to_cad.service.repair_cad_code",
            side_effect=[("仍错1", wrong_code), ("仍错2", wrong_code)],
        ),
    ):
        r_fail = client.post(
            "/api/text-to-cad/generate",
            json={"prompt": "60x30x8 块", "reference_image_ids": [img_a], "extracted_dims": spec_60_30_8},
        )
        assert r_fail.status_code == 200
        df = r_fail.json()
        sid_fail = df["session_id"]
        try:
            assert df["error"] and "外包尺寸" in df["error"]
            assert df["attempts"] == 3
            assert df["mesh"] is None
            assert not df.get("build_id")
            assert client.get(f"/api/text-to-cad/sessions/{sid_fail}/download/step").status_code == 404
        finally:
            client.delete(f"/api/text-to-cad/sessions/{sid_fail}")

    # 2. 末轮（第 3 次）修复成功：正常提交 60x30x8 且可下载 STEP
    with (
        patch("machining_unified.text_to_cad.service.get_vlm_status", return_value={"configured": False, "model": None}),
        patch(
            "machining_unified.text_to_cad.service.generate_cad_code",
            return_value=("初版错", wrong_code, "deepseek-chat", [], {"prompt": 20, "completion": 20}),
        ),
        patch(
            "machining_unified.text_to_cad.service.repair_cad_code",
            side_effect=[("修1仍错", wrong_code), ("修2正确", ok_8_code)],
        ),
    ):
        r_ok = client.post(
            "/api/text-to-cad/generate",
            json={"prompt": "60x30x8 块", "reference_image_ids": [img_a], "extracted_dims": spec_60_30_8},
        )
        assert r_ok.status_code == 200
        d_ok = r_ok.json()
        sid = d_ok["session_id"]
        assert d_ok["error"] is None
        assert d_ok["attempts"] == 3
        assert abs(d_ok["metrics"]["bbox_mm"]["z"] - 8.0) < 0.2
        assert client.get(f"/api/text-to-cad/sessions/{sid}/download/step").status_code == 200

    try:
        # 3. 纯文字追改高度 8 -> 14mm：生成器与验收必须共同使用更新后的 14mm，1 次通过零修复
        captured_gen_dims: list = []

        def _fake_gen_14(**kwargs):
            captured_gen_dims.append(kwargs.get("extracted_dims"))
            return ("改高至14", ok_14_code, "deepseek-chat", [], {"prompt": 20, "completion": 20})

        with (
            patch("machining_unified.text_to_cad.service.get_vlm_status", return_value={"configured": False, "model": None}),
            patch("machining_unified.text_to_cad.service.generate_cad_code", side_effect=_fake_gen_14),
            patch("machining_unified.text_to_cad.service.repair_cad_code") as m_repair_14,
        ):
            r_14 = client.post(
                "/api/text-to-cad/generate",
                json={"session_id": sid, "prompt": "把总高度改为 14 mm"},
            )
            assert r_14.status_code == 200
            d_14 = r_14.json()
            assert d_14["error"] is None
            assert d_14["attempts"] == 1
            assert m_repair_14.call_count == 0
            assert captured_gen_dims[0]["bounding_box"]["height"] == 14.0
            assert d_14["extracted_dims"]["bounding_box"]["height"] == 14.0

        # 4. 换图 B 且识图失败（提供文字）：绝不可继承 A 的旧尺寸约束，生成与保存版本均不含旧约束
        captured_swap_dims: list = []

        def _fake_gen_swap(**kwargs):
            captured_swap_dims.append(kwargs.get("extracted_dims"))
            return ("按文字生成", wrong_code, "deepseek-chat", [], {"prompt": 20, "completion": 20})

        with (
            patch("machining_unified.text_to_cad.service.get_vlm_status", return_value={"configured": False, "model": None}),
            patch("machining_unified.text_to_cad.service.extract_spec_from_drawings", side_effect=RuntimeError("VLM down")),
            patch("machining_unified.text_to_cad.service.generate_cad_code", side_effect=_fake_gen_swap),
        ):
            r_swap = client.post(
                "/api/text-to-cad/generate",
                json={"session_id": sid, "prompt": "按新图生成 24x15x4 垫块", "reference_image_ids": [img_b]},
            )
            assert r_swap.status_code == 200
            d_swap = r_swap.json()
            assert d_swap["error"] is None
            assert captured_swap_dims == [None]
            assert d_swap["extracted_dims"] is None
            assert d_swap["reference_images"][0]["image_id"] == img_b
    finally:
        client.delete(f"/api/text-to-cad/sessions/{sid}")


def test_review_p1_delayed_visual_audit_same_build_key_new_drawing() -> None:
    """专项复审 P1 回归：同几何 build_key 下更换参考图，图 A 延迟返回的视觉评分绝不可写入图 B 版本。"""
    import io
    import threading
    from PIL import Image

    client = TestClient(app, headers={"X-Forwarded-For": "10.99.0.2"})
    same_code = "from build123d import *\ndef build(params):\n    return Box(60, 30, 8)\n"

    def _up(name: str, color: tuple[int, int, int]) -> str:
        buf = io.BytesIO()
        Image.new("RGB", (200, 150), color=color).save(buf, format="PNG")
        r = client.post("/api/text-to-cad/upload-drawings", files=[("files", (name, buf.getvalue(), "image/png"))])
        assert r.status_code == 200
        return r.json()["images"][0]["image_id"]

    img_a = _up("a.png", (255, 240, 240))
    img_b = _up("b.png", (240, 240, 255))

    with (
        patch("machining_unified.text_to_cad.service.get_vlm_status", return_value={"configured": False, "model": None}),
        patch(
            "machining_unified.text_to_cad.service.generate_cad_code",
            return_value=("图A建模", same_code, "deepseek-chat", [], {"prompt": 10, "completion": 10}),
        ),
        patch(
            "machining_unified.text_to_cad.service.extract_spec_from_drawings",
            return_value={"spec_prompt": "图A规格", "extracted_dims": {}, "warnings": [], "model": "m", "spec_fingerprint": "a"},
        ),
    ):
        r1 = client.post("/api/text-to-cad/generate", json={"prompt": "", "reference_image_ids": [img_a]})
        assert r1.status_code == 200
        d1 = r1.json()
        sid = d1["session_id"]
        b1_key = d1["build_key"]

    try:
        entered = threading.Event()
        release = threading.Event()

        def _slow_critic(*args, **kwargs):
            entered.set()
            release.wait(timeout=10.0)
            return {"enabled": True, "approved": True, "score": 97, "summary": "from A", "issues": [], "model": "mock-vlm"}

        t_err: list[Exception] = []

        def _run_audit_a():
            try:
                with patch("machining_unified.text_to_cad.service.critique_four_view_png", side_effect=_slow_critic):
                    from machining_unified.text_to_cad.service import run_visual_audit_for_session

                    run_visual_audit_for_session(sid)
            except Exception as exc:
                t_err.append(exc)

        th = threading.Thread(target=_run_audit_a)
        th.start()
        assert entered.wait(timeout=5.0)

        # 图 A 审图挂起期间，同一会话改用图 B 并生成完全相同几何代码（build_key 相同，build_id 与参考图已变）
        with (
            patch("machining_unified.text_to_cad.service.get_vlm_status", return_value={"configured": False, "model": None}),
            patch(
                "machining_unified.text_to_cad.service.generate_cad_code",
                return_value=("图B建模", same_code, "deepseek-chat", [], {"prompt": 10, "completion": 10}),
            ),
            patch(
                "machining_unified.text_to_cad.service.extract_spec_from_drawings",
                return_value={"spec_prompt": "图B规格", "extracted_dims": {}, "warnings": [], "model": "m", "spec_fingerprint": "b"},
            ),
        ):
            r2 = client.post("/api/text-to-cad/generate", json={"session_id": sid, "prompt": "", "reference_image_ids": [img_b]})
            assert r2.status_code == 200
            d2 = r2.json()
            assert d2["build_key"] == b1_key
            assert d2["build_id"] != d1["build_id"]
            assert d2["visual_audit"] is None

        release.set()
        th.join(timeout=5.0)
        assert not t_err

        # 图 B 版本绝不可被图 A 的 97 分 / "from A" 污染
        latest = client.get(f"/api/text-to-cad/sessions/{sid}").json()
        assert latest["build_id"] == d2["build_id"]
        assert latest["visual_audit"] is None
    finally:
        client.delete(f"/api/text-to-cad/sessions/{sid}")


def test_review_p1_p2_geometry_edge_cases_and_pdf_bounds() -> None:
    """专项复审 P1/P2 回归：同径孔防重复计数、盲孔深度、平台高度、局部尺寸、公差、缺失来源、超长图幅与截页提示。"""
    import pymupdf
    from machining_unified.text_to_cad.drawing_vision import (
        HIGHRES_LONG_EDGE,
        verify_metrics_against_spec_detailed,
    )

    metrics = {
        "bbox_mm": {"x": 60.0, "y": 30.0, "z": 8.0},
        "geometry_audit": {
            "hole_summary": [{"diameter_mm": 4.0, "count": 2, "z_range": [0.0, 8.0]}],
            "z_face_layers": [{"z_mm": 8.0, "face_count": 1, "total_area_mm2": 1700.0}],
        },
    }

    # 1. 两组各需 2 个 Ø4 孔（共需 4 个），实测仅 2 个 -> 必须报错（禁止重复计数）
    res_dup = verify_metrics_against_spec_detailed(
        metrics,
        {
            "holes": [
                {"diameter": 4.0, "count": 2, "source": "drawing_annotation"},
                {"diameter": 4.0, "count": 2, "source": "drawing_annotation"},
            ]
        },
    )
    assert any("孔数量不足" in x for x in res_dup["issues"]), res_dup

    # 2. 完整孔表仅要求 1 个 Ø4 孔，实测 2 个 -> 报告多余孔
    res_extra = verify_metrics_against_spec_detailed(
        metrics,
        {
            "complete_hole_table": True,
            "holes": [{"diameter": 4.0, "count": 1, "source": "drawing_annotation"}],
        },
    )
    assert any("多余" in x for x in res_extra["issues"]), res_extra

    # 3. 盲孔深 3mm + 平台 Z=4mm -> 均须报偏差
    res_blind_plat = verify_metrics_against_spec_detailed(
        metrics,
        {
            "holes": [{"type": "blind", "diameter": 4.0, "depth": 3.0, "count": 2, "source": "drawing_annotation"}],
            "platform_heights": [{"z_mm": 4.0, "label": "中间台阶", "source": "drawing_annotation"}],
        },
    )
    assert any("盲孔深度" in x for x in res_blind_plat["issues"]), res_blind_plat
    assert any("平台高度" in x for x in res_blind_plat["issues"]), res_blind_plat

    # 4. 局部尺寸：单独指定高度 14mm -> 独立校验 Z 轴并报错
    res_h = verify_metrics_against_spec_detailed(
        metrics,
        {"datum": {"up_axis": "Z"}, "bounding_box": {"height": 14.0, "source": "user_override"}},
    )
    assert any("Z 向总高度" in x for x in res_h["issues"]), res_h

    # 5. 62mm vs 60mm（偏差 2mm）-> 必须报错
    res_tol = verify_metrics_against_spec_detailed(
        metrics,
        {"bounding_box": {"length": 62.0, "width": 30.0, "height": 8.0, "source": "drawing_annotation"}},
    )
    assert any("外包尺寸" in x for x in res_tol["issues"]), res_tol

    # 6. 缺失 source 的 40x30x8 -> 进入 unverified，不得误报硬偏差
    res_nosrc = verify_metrics_against_spec_detailed(
        metrics,
        {"bounding_box": {"length": 40.0, "width": 30.0, "height": 8.0}},
    )
    assert res_nosrc["issues"] == []
    assert len(res_nosrc["unverified"]) >= 1

    # 7. 超长图幅 5000x100pt PDF 渲染后长边严格 <= HIGHRES_LONG_EDGE，且 5 页 PDF 返回 skipped_pages=[5]
    client = TestClient(app)
    pdf_doc = pymupdf.open()
    for i in range(5):
        p = pdf_doc.new_page(width=5000 if i == 0 else 400, height=100 if i == 0 else 300)
        p.insert_text((20, 50), f"Page {i + 1}")
    pdf_bytes = pdf_doc.tobytes()
    pdf_doc.close()

    r_pdf = client.post(
        "/api/text-to-cad/upload-drawings",
        files=[("files", ("wide_5p.pdf", pdf_bytes, "application/pdf"))],
    )
    assert r_pdf.status_code == 200, r_pdf.text
    d_pdf = r_pdf.json()
    assert d_pdf["count"] == 4
    assert max(d_pdf["images"][0]["width"], d_pdf["images"][0]["height"]) <= HIGHRES_LONG_EDGE
    assert len(d_pdf["skipped_pages"]) == 1
    assert d_pdf["skipped_pages"][0]["included_pages"] == [1, 2, 3, 4]
    assert d_pdf["skipped_pages"][0]["skipped_pages"] == [5]


def test_modeling_strategy_kb_and_new_primitives() -> None:
    """核心优化 1 回归：建模策略知识库自动检索（优先/备用切换）以及 split_sleeve / l_bent_rod 原语几何验证。"""
    import math
    from machining_unified.text_to_cad.standards_kb import retrieve_modeling_strategies

    ctx_pri, names_pri = retrieve_modeling_strategies("带开口卷筒和L形弯杆的弹簧销装配体", prefer_fallback=False)
    assert "开口卷筒 / 开口卡环" in names_pri
    assert "L形弯杆 / 折弯销" in names_pri
    assert "优先建模方法" in ctx_pri

    ctx_fb, names_fb = retrieve_modeling_strategies("带开口卷筒和L形弯杆的弹簧销装配体", prefer_fallback=True)
    assert names_fb == names_pri
    assert "备用建模方法" in ctx_fb

    # 验证 split_sleeve 开口卷筒生成有效单实体且体积严格等于 300/360 环形柱体
    sleeve_code = (
        "from machining_cad import split_sleeve\n"
        "def build(params):\n"
        "    return split_sleeve(outer_diameter=16.0, inner_diameter=12.0, length=18.0, opening_angle_deg=60.0)\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        rs = execute_cad_script(sleeve_code, Path(tmp) / "sleeve", use_cache=False, preview_only=True)
        assert rs.ok, rs.error
        assert rs.metrics["solids"] == 1
        assert rs.metrics["is_valid"] is True
        expected_vol = math.pi * (8.0**2 - 6.0**2) * 18.0 * (300.0 / 360.0)
        assert abs(rs.metrics["volume_mm3"] - expected_vol) / expected_vol < 0.02

    # 验证 l_bent_rod 90° L 形弯杆切点与中心高度精确性（直段 64 + 弯半径 4 = 水平段中心 68mm）
    rod_code = (
        "from machining_cad import l_bent_rod\n"
        "def build(params):\n"
        "    return l_bent_rod(diameter=6.0, straight_length=64.0, bend_radius=4.0, horizontal_length=20.0)\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        rr = execute_cad_script(rod_code, Path(tmp) / "rod", use_cache=False, preview_only=True)
        assert rr.ok, rr.error
        assert rr.metrics["solids"] == 1
        assert rr.metrics["is_valid"] is True
        audit = rr.metrics.get("geometry_audit") or {}
        toruses = audit.get("torus_summary") or []
        assert any(
            abs(float(t.get("major_radius_mm") or 0) - 4.0) < 0.2
            and abs(float((t.get("center") or [0, 0, 0])[2]) - 64.0) < 0.3
            for t in toruses
        ), toruses


def test_error_classification_and_two_stage_strategy_switch() -> None:
    """核心优化 2 回归：错误根因分类准确，第一次局部修复失败后第二次自动切换备用建模策略。"""
    from machining_unified.text_to_cad.service import classify_cad_error

    assert classify_cad_error("Python 语法错误（第 10 行）：'(' was never closed")["category"] == "syntax_error"
    assert classify_cad_error("AttributeError: object has no attribute 'workplane'")["category"] == "api_error"
    assert classify_cad_error("生成的几何体不包含有效封闭实体（solids=0）")["category"] == "zero_volume_error"
    assert classify_cad_error("检测到生成的模型包含 3 个分离的悬空实体")["category"] == "detached_or_missing_part"
    assert classify_cad_error("弯头半径或圆心高度不符")["category"] == "coordinate_error"
    assert classify_cad_error("外包尺寸与图纸标注不符")["category"] == "dimension_error"

    client = TestClient(app, headers={"X-Forwarded-For": "10.99.0.3"})
    detached_code = (
        "from build123d import *\n"
        "def build(params):\n"
        "    return Compound(children=[Box(20, 20, 10), Pos(50, 0, 0) * Box(10, 10, 10)])\n"
    )
    fixed_code = "from build123d import *\ndef build(params):\n    return Box(40, 20, 10)\n"
    repair_calls: list[dict] = []

    def _fake_repair(**kwargs):
        repair_calls.append(kwargs)
        if len(repair_calls) == 1:
            return ("局部修复仍分离", detached_code)
        return ("切换整块切槽策略成功", fixed_code)

    with (
        patch("machining_unified.text_to_cad.service.get_vlm_status", return_value={"configured": False, "model": None}),
        patch(
            "machining_unified.text_to_cad.service.generate_cad_code",
            return_value=("初版U型支架", detached_code, "deepseek-chat", [], {"prompt": 20, "completion": 20}),
        ),
        patch("machining_unified.text_to_cad.service.repair_cad_code", side_effect=_fake_repair),
    ):
        r = client.post("/api/text-to-cad/generate", json={"prompt": "生成一个单件U型支架"})
        assert r.status_code == 200, r.text
        d = r.json()
        try:
            assert d["error"] is None
            assert d["attempts"] == 3
            assert len(repair_calls) == 2
            # 第 1 次修复：局部定向修复
            assert repair_calls[0]["repair_mode"] == "local_fix"
            assert "detached_or_missing_part" in repair_calls[0]["error_category"]
            # 第 2 次修复：同类断体故障持续，自动切换备用建模策略并注入备用策略文本
            assert repair_calls[1]["repair_mode"] == "switch_strategy"
            assert "备用建模方法" in repair_calls[1]["strategy_context"]
        finally:
            client.delete(f"/api/text-to-cad/sessions/{d['session_id']}")


def test_feature_level_bend_relation_and_missing_part_verification() -> None:
    """核心优化 3 回归：L 形弯杆切点/圆心/水平段中心高度独立几何关系验收，以及装配体缺件拦截。"""
    from machining_unified.text_to_cad.drawing_vision import verify_metrics_against_spec_detailed

    spec_bend = {
        "features": [
            {
                "feature_type": "bend",
                "part": "pin",
                "radius": 4.0,
                "angle_deg": 90.0,
                "start_tangent_z": 64.0,
                "center_z": 64.0,
                "end_tangent_z": 68.0,
                "source": "drawing_annotation",
            }
        ]
    }

    ok_rod = (
        "from machining_cad import l_bent_rod\n"
        "def build(params):\n"
        "    return l_bent_rod(diameter=6.0, straight_length=64.0, bend_radius=4.0, horizontal_length=20.0)\n"
    )
    bad_rod = (
        "from machining_cad import l_bent_rod\n"
        "def build(params):\n"
        "    return l_bent_rod(diameter=6.0, straight_length=58.0, bend_radius=4.0, horizontal_length=20.0)\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        r_ok = execute_cad_script(ok_rod, Path(tmp) / "rod_ok", use_cache=False, preview_only=True)
        assert r_ok.ok, r_ok.error
        v_ok = verify_metrics_against_spec_detailed(r_ok.metrics, spec_bend)
        assert v_ok["issues"] == [], v_ok
        assert len(v_ok["passed"]) >= 2

        r_bad = execute_cad_script(bad_rod, Path(tmp) / "rod_bad", use_cache=False, preview_only=True)
        assert r_bad.ok, r_bad.error
        v_bad = verify_metrics_against_spec_detailed(r_bad.metrics, spec_bend)
        assert any("弯头半径或圆心高度" in x for x in v_bad["issues"]), v_bad
        assert any("水平杆中心高度" in x for x in v_bad["issues"]), v_bad

    # 装配体零件数量不足拦截（要求 5 个零件，实测仅 3 个）
    v_parts = verify_metrics_against_spec_detailed(
        {"solids": 3, "bbox_mm": {"x": 50, "y": 30, "z": 70}},
        {"parts": ["销杆", "支架", "卡环", "弹簧", "圆片"]},
    )
    assert any("零件数量不足" in x for x in v_parts["issues"]), v_parts

    # 水平轴贯穿孔（沿 X 轴 2× Ø8.0 气缸主孔）不应被竖直孔表漏判
    horiz_code = (
        "from build123d import *\n"
        "def build(params):\n"
        "    with BuildPart() as p:\n"
        "        Box(50, 40, 14, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
        "        for hy in (-10.0, 10.0):\n"
        "            with Locations((0, hy, 7.0)):\n"
        "                Cylinder(radius=4.0, height=54.0, rotation=(0, 90, 0), mode=Mode.SUBTRACT)\n"
        "    return p.part\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        rh = execute_cad_script(horiz_code, Path(tmp) / "horiz_bores", use_cache=False, preview_only=True)
        assert rh.ok, rh.error
        vh = verify_metrics_against_spec_detailed(
            rh.metrics,
            {"holes": [{"type": "through", "diameter": 8.0, "count": 2, "source": "drawing_annotation"}]},
        )
        assert vh["issues"] == [], vh


def test_audit_p1_null_response_guard_and_side_xy_verification(monkeypatch):
    """回归：
    1) 上游 OpenAI 兼容网关返回 response=None 或 choices=[] 时，generator / drawing_vision / visual_critic
       必须抛出清晰 RuntimeError 或安全降级，绝不触发 AttributeError。
    2) OCCT 实测支持显式孔位 XY 坐标核验（自动兼容中心原点与左下角原点）及正反面沉孔方向核验。
    """
    from types import SimpleNamespace
    import tempfile
    from pathlib import Path
    from PIL import Image
    import io

    from machining_unified.text_to_cad import generator, drawing_vision, visual_critic
    from machining_unified.text_to_cad.sandbox import execute_cad_script

    class _EmptyCompletions:
        def __init__(self, payload):
            self._payload = payload

        def create(self, **kwargs):
            return self._payload

    class _FakeClient:
        def __init__(self, payload):
            self.chat = SimpleNamespace(completions=_EmptyCompletions(payload))

    # 1a. generator._invoke_chat 遇到 None 或空 choices
    fake_cfg = generator.ModelConfig(
        id="mock-model",
        label="Mock 模型",
        provider="mock",
        model="mock-model",
        api_key="sk-test",
        base_url="http://127.0.0.1:9999/v1",
        is_reasoning=False,
        description="mock",
    )
    for bad_resp in (None, SimpleNamespace(choices=[])):
        monkeypatch.setattr(generator, "OpenAI", lambda **kwargs: _FakeClient(bad_resp))
        try:
            generator._invoke_chat(
                fake_cfg,
                messages=[{"role": "user", "content": "hi"}],
                temperature=0.0,
            )
            assert False, "应抛出 RuntimeError"
        except RuntimeError as exc:
            assert "空响应" in str(exc), str(exc)

    # 1b. drawing_vision.extract_spec_from_drawings 遇到 None 响应（应给出清晰错误而非 AttributeError）
    with tempfile.TemporaryDirectory() as tmp:
        p_ref = Path(tmp) / "test.png"
        Image.new("RGB", (64, 64), (255, 255, 255)).save(p_ref, format="PNG")
        monkeypatch.setattr(drawing_vision, "get_drawing_vlm_chain", lambda: [{
            "provider": "mock", "model": "mock-vlm",
            "api_key": "sk-test", "base_url": "http://127.0.0.1:9999/v1", "timeout": 10.0,
        }])
        monkeypatch.setattr(drawing_vision, "OpenAI", lambda **kwargs: _FakeClient(None))
        try:
            drawing_vision.extract_spec_from_drawings(
                [{"image_id": "img-1", "path": str(p_ref), "filename": "test.png"}],
                user_text="测试",
            )
            assert False, "应抛出 RuntimeError"
        except RuntimeError as exc:
            assert "空响应" in str(exc), str(exc)

        # 1c. visual_critic.critique_four_view_png 遇到空 choices（应安全降级放行而非 AttributeError）
        monkeypatch.setattr(visual_critic, "get_vlm_status", lambda: {
            "configured": True, "model": "mock-vlm",
            "api_key": "sk-test", "base_url": "http://127.0.0.1:9999/v1",
        })
        monkeypatch.setattr(visual_critic, "OpenAI", lambda **kwargs: _FakeClient(SimpleNamespace(choices=[])))
        vc = visual_critic.critique_four_view_png(
            p_ref,
            "100x80x10板",
            {"bbox_mm": {"x": 100, "y": 80, "z": 10}, "solids": 1},
        )
        assert vc["approved"] is True and vc["score"] is None
        assert "空响应" in (vc.get("summary") or ""), vc

    # 2. OCCT 实测：正反面沉孔方向 + 显式孔位 XY 坐标核验
    cb_code = (
        "from build123d import *\n"
        "def build(params):\n"
        "    with BuildPart() as p:\n"
        "        Box(100, 80, 10, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
        "        with Locations((-30, -20, 10), (30, -20, 10), (-30, 20, 10), (30, 20, 10)):\n"
        "            CounterBoreHole(radius=2.25, counter_bore_radius=4.25, counter_bore_depth=6.0, depth=12.0)\n"
        "    return p.part\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        res = execute_cad_script(cb_code, Path(tmp) / "cb_top", use_cache=False, preview_only=True)
        assert res.ok, res.error

        # 2a. 要求反面(bottom)沉孔，但实际挖在顶面(top) -> 必须拦截
        v_wrong_side = drawing_vision.verify_metrics_against_spec_detailed(
            res.metrics,
            {"holes": [{
                "type": "counterbore", "diameter": 4.5, "counterbore_diameter": 8.5,
                "count": 4, "side": "bottom", "source": "drawing_annotation",
            }]},
        )
        assert any("反面沉孔方向错误" in x for x in v_wrong_side["issues"]), v_wrong_side

        # 2b. 顶面沉孔 + 中心原点精确坐标 -> 通过
        v_ok_center = drawing_vision.verify_metrics_against_spec_detailed(
            res.metrics,
            {"holes": [{
                "type": "counterbore", "diameter": 4.5, "counterbore_diameter": 8.5,
                "count": 4, "side": "top",
                "positions": [[-30, -20], [30, -20], [-30, 20], [30, 20]],
                "source": "drawing_annotation",
            }]},
        )
        assert v_ok_center["issues"] == [], v_ok_center

        # 2c. 顶面沉孔 + 左下角原点精确坐标 -> 自动平移兼容并通过
        v_ok_corner = drawing_vision.verify_metrics_against_spec_detailed(
            res.metrics,
            {"holes": [{
                "type": "counterbore", "diameter": 4.5, "counterbore_diameter": 8.5,
                "count": 4, "side": "top",
                "positions": [[20, 20], [80, 20], [20, 60], [80, 60]],
                "source": "drawing_annotation",
            }]},
        )
        assert v_ok_corner["issues"] == [], v_ok_corner

        # 2d. 孔位坐标错位 -> 必须拦截
        v_bad_xy = drawing_vision.verify_metrics_against_spec_detailed(
            res.metrics,
            {"holes": [{
                "type": "counterbore", "diameter": 4.5, "counterbore_diameter": 8.5,
                "count": 4, "side": "top",
                "positions": [[-10, -20], [30, -20], [-30, 20], [30, 20]],
                "source": "drawing_annotation",
            }]},
        )
        assert any("孔位坐标偏差" in x for x in v_bad_xy["issues"]), v_bad_xy


def test_stadium_slot_exempt_from_partial_broken_holes():
    """回归：标准腰形槽（无论 SlotOverall、Rectangle+2×Circle 或任意角度旋转）
    两端天然为 180° 半圆柱面 + 两条平行直壁，必须归类到 slot_summary，
    严禁被误判为 partial_holes / PARTIAL_BROKEN_HOLES。
    """
    import tempfile
    from pathlib import Path
    from machining_unified.text_to_cad.sandbox import execute_cad_script
    from machining_unified.text_to_cad.dfm import evaluate_dfm
    from machining_unified.text_to_cad.visual_critic import _format_geometry_audit_for_vlm

    # 1. 复现 6205 轴承座左右 2× 12×22mm 腰形安装槽 + 水平轴 Ø52mm 轴承孔
    pillow_slot_code = (
        "from build123d import *\n"
        "def build(params):\n"
        "    with BuildPart() as p:\n"
        "        Box(140, 44, 16, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
        "        with Locations((0, 0, 16)):\n"
        "            Box(80, 44, 77, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
        "        with BuildSketch(Plane.XZ.offset(-23.0)):\n"
        "            with Locations((0.0, 55.0)):\n"
        "                Circle(26.0)\n"
        "        extrude(amount=46.0, mode=Mode.SUBTRACT)\n"
        "        for cx in (-56.0, 56.0):\n"
        "            with BuildSketch(Plane.XY.offset(-1.0)):\n"
        "                with Locations((cx, 0.0)):\n"
        "                    Rectangle(10.0, 12.0)\n"
        "                with Locations((cx - 5.0, 0.0), (cx + 5.0, 0.0)):\n"
        "                    Circle(6.0)\n"
        "            extrude(amount=18.0, mode=Mode.SUBTRACT)\n"
        "    return p.part\n"
    )
    # 2. SlotOverall + 45° 旋转腰形槽（10×24mm）
    rotated_slot_code = (
        "from build123d import *\n"
        "def build(params):\n"
        "    with BuildPart() as p:\n"
        "        Box(100, 80, 12, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
        "        with BuildSketch(Plane.XY.offset(-1.0)):\n"
        "            with Locations(Pos(15.0, -10.0) * Rot(0, 0, 45)):\n"
        "                SlotOverall(24.0, 10.0)\n"
        "        extrude(amount=14.0, mode=Mode.SUBTRACT)\n"
        "    return p.part\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        r1 = execute_cad_script(pillow_slot_code, Path(tmp) / "pillow_slots", use_cache=False, preview_only=True)
        assert r1.ok, r1.error
        audit1 = r1.metrics.get("geometry_audit") or {}
        assert audit1.get("partial_holes") == [], audit1
        slots1 = audit1.get("slot_summary") or []
        assert len(slots1) == 2, slots1
        for s in slots1:
            assert abs(s["width_mm"] - 12.0) <= 0.2 and abs(s["length_mm"] - 22.0) <= 0.2, s
        dfm1 = evaluate_dfm(r1.metrics)
        assert not any(c["code"] == "PARTIAL_BROKEN_HOLES" for c in dfm1["checks"]), dfm1
        vlm_txt1 = _format_geometry_audit_for_vlm(r1.metrics)
        assert "腰形槽特征（共 2 个）" in vlm_txt1, vlm_txt1
        assert "水平轴(X/Y向)圆柱/轴承孔" in vlm_txt1 and "Ø52.0mm" in vlm_txt1, vlm_txt1
        assert "切残" not in vlm_txt1, vlm_txt1

        r2 = execute_cad_script(rotated_slot_code, Path(tmp) / "rot_slot", use_cache=False, preview_only=True)
        assert r2.ok, r2.error
        audit2 = r2.metrics.get("geometry_audit") or {}
        assert audit2.get("partial_holes") == [], audit2
        slots2 = audit2.get("slot_summary") or []
        assert len(slots2) == 1, slots2
        assert abs(slots2[0]["width_mm"] - 10.0) <= 0.2 and abs(slots2[0]["length_mm"] - 24.0) <= 0.2, slots2


def test_expanded_dual_knowledge_base_retrieval():
    """验证扩充后的双知识库（24 张国标/工艺卡 + 22 项建模策略）ID 唯一且高精准召回。"""
    from machining_unified.text_to_cad import standards_kb as skb

    assert len(skb._SNIPPETS) == 24
    assert len({s.id for s in skb._SNIPPETS}) == 24
    assert len(skb._MODELING_STRATEGIES) == 22
    assert len({s.id for s in skb._MODELING_STRATEGIES}) == 22

    # 国标/工艺卡精准召回
    cases_kb = [
        ("HGR20直线导轨安装底板带定位台肩", "直线导轨与滑块安装规范（MGN/HGR）"),
        ("SMC手指气缸MHF2安装块带G1/8气口", "气缸与气口接口规范（SMC/亚德客）"),
        ("SFU1605丝杆螺母座配BK12支撑座", "滚珠丝杠与支撑座规范（SFU/BK/BF）"),
        ("DN50平焊管法兰盘", "管法兰与圆盘法兰规范（GB/T 9119）"),
        ("铝板开4个M6平头螺丝90度沉孔", "GB/T 70.3 90° 沉头（平头）螺钉锥孔"),
        ("GT2同步轮带D型轴和M4顶丝", "同步带轮（GT2/HTD）与联轴器锁紧规范"),
        ("FDM 3D打印卡扣外壳", "3D 打印（FDM/SLA）间隙与自支撑规范"),
    ]
    for q, expected_tag in cases_kb:
        ctx, tags = skb.retrieve_engineering_context(q)
        assert expected_tag in tags, f"query={q!r} got tags={tags}"
        assert ctx

    # 建模策略精准召回（含优先与切换备用模式）
    s_txt, s_names = skb.retrieve_modeling_strategies("做一个6205立式轴承座，左右开12x22腰形槽，顶部注油孔")
    assert "立式轴承座 / 水平轴承孔座体" in s_names, s_names
    assert "腰形槽 / 调节长圆孔" in s_names, s_names
    assert "严禁用底座 Y 宽 W 替代" in s_txt

    fb_txt, fb_names = skb.retrieve_modeling_strategies(
        "多台阶异形安装板，背面减重槽，最后统一倒角", prefer_fallback=True
    )
    assert "多台阶 / 正反面异形安装板" in fb_names, fb_names
    assert "备用建模方法" in fb_txt


def test_p0_1_internal_hole_vs_external_shaft_distinction() -> None:
    """P0-1：OCCT 几何审图必须严格区分内孔（is_internal=True）与外轴/凸柱/外拱（is_internal=False）。"""
    from machining_unified.text_to_cad import drawing_vision, visual_critic

    # 1. 法兰外圆 Ø100 + 外凸台 Ø30（加料）+ 中心内孔 Ø40 + 4× Ø10 螺栓孔（去料）
    flange_boss_code = (
        "from build123d import *\n"
        "def build(params):\n"
        "    with BuildPart() as p:\n"
        "        Cylinder(50.0, 12.0, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
        "        with Locations((0, 0, 12.0)):\n"
        "            Cylinder(15.0, 10.0, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
        "        with Locations((0, 0, -1.0)):\n"
        "            Cylinder(10.0, 25.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)\n"
        "        with PolarLocations(35.0, 4):\n"
        "            with Locations((0, 0, -1.0)):\n"
        "                Cylinder(5.0, 15.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)\n"
        "    return p.part\n"
    )
    # 2. 立式轴承座：外拱 Ø80（外凸）+ 水平轴承内孔 Ø52（内凹）
    pillow_code = (
        "from machining_cad import pillow_block_housing\n"
        "def build(params):\n"
        "    return pillow_block_housing(bearing_code='6205', mount_bolt='M10')\n"
    )
    # 3. 纯外圆销轴 Ø20（无任何内孔）
    pin_code = (
        "from build123d import *\n"
        "def build(params):\n"
        "    return Cylinder(10.0, 40.0, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        r1 = execute_cad_script(flange_boss_code, Path(tmp) / "flange_boss", use_cache=False, preview_only=True)
        assert r1.ok, r1.error
        audit1 = r1.metrics["geometry_audit"]
        hole_dias = {h["diameter_mm"]: h["count"] for h in audit1["hole_summary"]}
        assert hole_dias == {10.0: 4, 20.0: 1}, hole_dias
        assert 100.0 not in hole_dias and 30.0 not in hole_dias, hole_dias
        cyls1 = audit1["cylinders_summary"]
        assert any(c["diameter_mm"] == 100.0 and c["is_internal"] is False for c in cyls1), cyls1
        assert any(c["diameter_mm"] == 30.0 and c["is_internal"] is False for c in cyls1), cyls1
        assert any(c["diameter_mm"] == 20.0 and c["is_internal"] is True for c in cyls1), cyls1

        r2 = execute_cad_script(pillow_code, Path(tmp) / "pillow", use_cache=False, preview_only=True)
        assert r2.ok, r2.error
        # 图纸要求 Ø80 内孔：外拱 Ø80 是 is_internal=False，绝不能误匹配为内孔
        v_arch_as_hole = drawing_vision.verify_metrics_against_spec_detailed(
            r2.metrics,
            {"holes": [{"type": "through", "diameter": 80.0, "count": 1, "source": "drawing_annotation"}]},
        )
        assert any("孔数量不足" in x for x in v_arch_as_hole["issues"]), v_arch_as_hole
        # 图纸要求 Ø52 水平轴承内孔：is_internal=True，必须通过
        v_bore_ok = drawing_vision.verify_metrics_against_spec_detailed(
            r2.metrics,
            {"holes": [{"type": "through", "diameter": 52.0, "count": 1, "source": "drawing_annotation"}]},
        )
        assert v_bore_ok["issues"] == [], v_bore_ok
        # VLM 文本中不应把外拱 Ø80 报告为水平轴承孔
        vlm_txt = visual_critic._format_geometry_audit_for_vlm(r2.metrics)
        assert "Ø52.0mm" in vlm_txt and "Ø80.0mm" not in vlm_txt, vlm_txt

        r3 = execute_cad_script(pin_code, Path(tmp) / "pin", use_cache=False, preview_only=True)
        assert r3.ok, r3.error
        assert r3.metrics["geometry_audit"]["hole_summary"] == []
        v_pin_as_hole = drawing_vision.verify_metrics_against_spec_detailed(
            r3.metrics,
            {"holes": [{"type": "through", "diameter": 20.0, "count": 1, "source": "drawing_annotation"}]},
        )
        assert any("孔数量不足" in x for x in v_pin_as_hole["issues"]), v_pin_as_hole
        v_pin_ok = drawing_vision.verify_metrics_against_spec_detailed(
            r3.metrics,
            {"features": [{"feature_type": "pin", "diameter": 20.0, "source": "drawing_annotation"}]},
        )
        assert v_pin_ok["issues"] == [], v_pin_ok


def test_p0_2_one_to_one_hole_matching_and_truncation_unverified() -> None:
    """P0-2：逐孔一对一最小偏差分配（禁止两目标复用同一实测孔）+ 审图截断降级为 unverified。"""
    from machining_unified.text_to_cad import drawing_vision

    # 1. 两个相近目标孔 (0,0) 与 (0.8,0)，实测仅 (0.3,0) 与 (30,0)：
    # 旧版 any() 会让两个目标都命中 (0.3,0) 假通过；一对一匹配必须拦截 1/2 未匹配！
    metrics_dup_trap = {
        "bbox_mm": {"x": 100.0, "y": 80.0, "z": 10.0},
        "geometry_audit": {
            "hole_summary": [
                {
                    "diameter_mm": 6.0,
                    "count": 2,
                    "z_range": [0.0, 10.0],
                    "centers_xy": [[0.3, 0.0], [30.0, 0.0]],
                    "is_internal": True,
                }
            ],
            "audit_coverage": {"faces_truncated": False, "hole_centers_truncated": False},
        },
    }
    res_trap = drawing_vision.verify_metrics_against_spec_detailed(
        metrics_dup_trap,
        {
            "holes": [
                {
                    "type": "through",
                    "diameter": 6.0,
                    "count": 2,
                    "positions": [[0.0, 0.0], [0.8, 0.0]],
                    "source": "drawing_annotation",
                }
            ]
        },
    )
    assert any("孔位坐标偏差" in x and "1/2" in x for x in res_trap["issues"]), res_trap

    # 2. 两组同径孔独立消费各自中心点，第二组绝不能复用第一组已消费的孔位
    metrics_two_groups = {
        "bbox_mm": {"x": 100.0, "y": 80.0, "z": 10.0},
        "geometry_audit": {
            "hole_summary": [
                {
                    "diameter_mm": 6.0,
                    "count": 4,
                    "z_range": [0.0, 10.0],
                    "centers_xy": [[-20.0, 0.0], [20.0, 0.0], [0.0, -15.0], [0.0, 15.0]],
                    "is_internal": True,
                }
            ],
        },
    }
    res_g_ok = drawing_vision.verify_metrics_against_spec_detailed(
        metrics_two_groups,
        {
            "holes": [
                {"type": "through", "diameter": 6.0, "count": 2, "positions": [[-20, 0], [20, 0]], "source": "drawing_annotation"},
                {"type": "through", "diameter": 6.0, "count": 2, "positions": [[0, -15], [0, 15]], "source": "drawing_annotation"},
            ]
        },
    )
    assert res_g_ok["issues"] == [], res_g_ok

    res_g_reuse = drawing_vision.verify_metrics_against_spec_detailed(
        metrics_two_groups,
        {
            "holes": [
                {"type": "through", "diameter": 6.0, "count": 2, "positions": [[-20, 0], [20, 0]], "source": "drawing_annotation"},
                {"type": "through", "diameter": 6.0, "count": 2, "positions": [[-20, 0], [20, 0]], "source": "drawing_annotation"},
            ]
        },
    )
    assert any("孔位坐标偏差" in x for x in res_g_reuse["issues"]), res_g_reuse

    # 3. 当 audit_coverage 标记截断时，未命中项必须标记 unverified 而非误报 issues
    metrics_trunc = {
        "bbox_mm": {"x": 100.0, "y": 80.0, "z": 10.0},
        "geometry_audit": {
            "hole_summary": [],
            "z_face_layers": [{"z_mm": 0.0, "face_count": 1, "total_area_mm2": 8000.0}],
            "audit_coverage": {
                "faces_total": 5200,
                "faces_scanned": 4000,
                "faces_truncated": True,
                "z_layers_truncated": True,
            },
        },
    }
    res_trunc = drawing_vision.verify_metrics_against_spec_detailed(
        metrics_trunc,
        {
            "holes": [{"type": "through", "diameter": 6.0, "count": 4, "source": "drawing_annotation"}],
            "platform_heights": [{"z_mm": 5.0, "source": "drawing_annotation"}],
        },
    )
    assert res_trunc["issues"] == [], res_trunc
    assert len(res_trunc["unverified"]) >= 2, res_trunc
    assert all(d["status"] == "unverified" for d in res_trunc["diagnostics"]), res_trunc["diagnostics"]


def test_p1_1_targeted_strategy_retrieval_and_same_feature_repair_tracking() -> None:
    """P1-1：按实际孔型/数量/失败诊断精准检索策略 + 追踪同特征是否改善以决定二修是否切换策略。"""
    from machining_unified.text_to_cad import standards_kb as skb
    from machining_unified.text_to_cad.service import _decide_repair_strategy

    # 1. 单通孔不得盲目召回「沉头孔」「阵列孔」
    _, names_simple = skb.retrieve_modeling_strategies(
        "一块矩形底板，开1个Ø10通孔",
        extracted_dims={"holes": [{"type": "through", "diameter": 10.0, "count": 1}]},
    )
    assert "沉头孔" not in names_simple, names_simple
    assert "阵列孔" not in names_simple, names_simple

    # 2. 4×反面沉头孔精准召回「沉头孔」与「阵列孔」
    _, names_cb = skb.retrieve_modeling_strategies(
        "安装板",
        extracted_dims={
            "holes": [
                {"type": "counterbore", "diameter": 6.6, "counterbore_diameter": 11.0, "side": "bottom", "count": 4}
            ]
        },
    )
    assert "沉头孔" in names_cb and "阵列孔" in names_cb, names_cb

    # 3. 失败诊断定向召回弯杆策略
    _, names_diag = skb.retrieve_modeling_strategies(
        "金属零件",
        prefer_fallback=True,
        failed_diagnostics=[
            {"feature_id": "feature_bend_1", "feature_type": "bend", "status": "fail", "reason": "弯头半径不符"}
        ],
    )
    assert "L形弯杆 / 折弯销" in names_diag, names_diag

    # 4. 同特征改善追踪决策
    # 4a. 同特征偏差显著收敛（10mm -> 2mm）：保持局部修复
    sw_imp, note_imp = _decide_repair_strategy(
        attempt=2,
        err_cat="dimension_error",
        target_feature_id="bbox_main",
        measured_delta=2.0,
        current_failed_feature_ids=["bbox_main"],
        prev_attempt={"error_category": "dimension_error", "target_feature_id": "bbox_main", "measured_delta": 10.0},
    )
    assert sw_imp is False and "显著改善" in note_imp, (sw_imp, note_imp)

    # 4b. 同特征无改善（10mm -> 9.5mm）：切换备用策略
    sw_stall, note_stall = _decide_repair_strategy(
        attempt=2,
        err_cat="dimension_error",
        target_feature_id="bbox_main",
        measured_delta=9.5,
        current_failed_feature_ids=["bbox_main"],
        prev_attempt={"error_category": "dimension_error", "target_feature_id": "bbox_main", "measured_delta": 10.0},
    )
    assert sw_stall is True and "未能有效改善" in note_stall, (sw_stall, note_stall)

    # 4c. 上轮特征 hole_1 已修复，本轮转向新特征 platform_1：保持局部定向修复
    sw_new, note_new = _decide_repair_strategy(
        attempt=2,
        err_cat="dimension_error",
        target_feature_id="platform_1",
        measured_delta=1.5,
        current_failed_feature_ids=["platform_1"],
        prev_attempt={"error_category": "dimension_error", "target_feature_id": "hole_1", "measured_delta": 2.0},
    )
    assert sw_new is False and "已解决特征 hole_1" in note_new, (sw_new, note_new)


def test_p1_2_unified_feature_view_and_structured_diagnostics_legacy_compat() -> None:
    """P1-2：轻量级统一特征视图（feature_id/operation/source）+ 结构化诊断 + 旧版会话 JSON 完全兼容。"""
    from machining_unified.text_to_cad import drawing_vision

    legacy_dims = {
        "bounding_box": {"length": 80.0, "width": 50.0, "height": 12.0, "source": "drawing_annotation"},
        "holes": [
            {"type": "through", "diameter": 6.0, "count": 2, "source": "drawing_annotation"},
        ],
        "platform_heights": [{"z_mm": 6.0, "label": "中间台阶", "source": "drawing_annotation"}],
        "features": [{"feature_type": "cone", "source": "drawing_annotation"}],
    }
    legacy_snapshot = json.dumps(legacy_dims, sort_keys=True)
    view = drawing_vision.build_unified_feature_view(legacy_dims)
    # 不修改原字典
    assert json.dumps(legacy_dims, sort_keys=True) == legacy_snapshot
    by_id = {f["feature_id"]: f for f in view}
    assert by_id["bbox_main"]["operation"] == "add"
    assert by_id["hole_1"]["operation"] == "cut"
    assert by_id["platform_1"]["operation"] == "add"
    assert by_id["feature_cone_1"]["operation"] == "add"

    # 旧版 metrics（无 is_internal 与 audit_coverage 字段）仍正常核验并输出完整 diagnostics
    legacy_metrics = {
        "bbox_mm": {"x": 80.0, "y": 50.0, "z": 12.0},
        "geometry_audit": {
            "hole_summary": [{"diameter_mm": 6.0, "count": 1, "z_range": [0.0, 12.0]}],
            "z_face_layers": [{"z_mm": 0.0}, {"z_mm": 6.0}, {"z_mm": 12.0}],
            "cones_summary": [{"center": [0, 0, 12], "z_range": [10, 12], "area_mm2": 20.0}],
        },
    }
    report = drawing_vision.verify_metrics_against_spec_detailed(legacy_metrics, legacy_dims)
    assert "features" in report and "diagnostics" in report
    assert len(report["issues"]) == 1 and "孔数量不足" in report["issues"][0]
    diag_by_id = {d["feature_id"]: d for d in report["diagnostics"]}
    assert diag_by_id["bbox_main"]["status"] == "pass"
    assert diag_by_id["hole_1"]["status"] == "fail" and diag_by_id["hole_1"]["delta"] == 1.0
    assert diag_by_id["platform_1"]["status"] == "pass"
    assert diag_by_id["feature_cone_1"]["status"] == "pass"


def test_p0_p1_edge_cases_polarity_unmatched_dist_truncation_and_strategy() -> None:
    """回归边界用例：内外极性严防反向回退、未匹配孔距排除已消费实测孔、弯头截断降级、新特征坐标修复及字符串0沉孔防误触发。"""
    from machining_unified.text_to_cad import drawing_vision, standards_kb as skb
    from machining_unified.text_to_cad.service import _decide_repair_strategy

    # 1. 仅含内孔 Ø20（is_internal=True）绝不能回退通过外轴 pin Ø20 校验
    metrics_only_hole = {
        "bbox_mm": {"x": 50.0, "y": 50.0, "z": 20.0},
        "geometry_audit": {
            "cylinders_summary": [
                {"diameter_mm": 20.0, "axis": [0, 0, 1], "center": [0, 0, 10], "span_mm": 20.0, "area_mm2": 1256.6, "is_internal": True}
            ],
        },
    }
    res_pin = drawing_vision.verify_metrics_against_spec_detailed(
        metrics_only_hole,
        {"features": [{"feature_type": "pin", "diameter": 20.0, "source": "drawing_annotation"}]},
    )
    assert any("圆柱特征直径不符" in x for x in res_pin["issues"]), res_pin

    # 反之仅含外轴 Ø20（is_internal=False）绝不能回退通过 operation=cut 内圆柱校验
    metrics_only_shaft = {
        "bbox_mm": {"x": 50.0, "y": 50.0, "z": 20.0},
        "geometry_audit": {
            "cylinders_summary": [
                {"diameter_mm": 20.0, "axis": [0, 0, 1], "center": [0, 0, 10], "span_mm": 20.0, "area_mm2": 1256.6, "is_internal": False}
            ],
        },
    }
    res_cut = drawing_vision.verify_metrics_against_spec_detailed(
        metrics_only_shaft,
        {"features": [{"feature_type": "cylinder", "operation": "cut", "diameter": 20.0, "source": "drawing_annotation"}]},
    )
    assert any("圆柱特征直径不符" in x for x in res_cut["issues"]), res_cut

    # 2. _match_points_one_to_one 的 unmatched_min_dist_mm 必须针对未消费的实测孔计算，确保收敛追踪真实有效
    m_a1 = drawing_vision._match_points_one_to_one([(10.0, 0.0), (10.5, 0.0)], [(10.0, 0.0), (50.0, 0.0)], tol=1.2)
    m_a2 = drawing_vision._match_points_one_to_one([(10.0, 0.0), (10.5, 0.0)], [(10.0, 0.0), (20.0, 0.0)], tol=1.2)
    assert abs(m_a1["unmatched_min_dist_mm"] - 39.5) < 1e-3, m_a1
    assert abs(m_a2["unmatched_min_dist_mm"] - 9.5) < 1e-3, m_a2

    # 3. 弯头圆环/水平圆柱截断时应降级为 unverified 而非硬拦截
    metrics_trunc_bend = {
        "bbox_mm": {"x": 50.0, "y": 50.0, "z": 50.0},
        "geometry_audit": {
            "torus_summary": [{"major_radius_mm": 5.0, "center": [0, 0, 10]}],
            "cylinders_summary": [{"diameter_mm": 10.0, "axis": [1, 0, 0], "center": [10, 0, 12], "span_mm": 20.0, "area_mm2": 628.0}],
            "audit_coverage": {"torus_truncated": True, "cylinders_truncated": True},
        },
    }
    res_bend = drawing_vision.verify_metrics_against_spec_detailed(
        metrics_trunc_bend,
        {"features": [{"feature_type": "bend", "radius": 20.0, "center_z": 30.0, "end_tangent_z": 50.0, "source": "drawing_annotation"}]},
    )
    assert res_bend["issues"] == [], res_bend
    assert len(res_bend["unverified"]) == 2, res_bend

    # 4. 上轮 bbox_main 已解决，本轮转向新故障特征 hole_1_xy（coordinate_error）时应保持局部定向修复
    sw_coord, note_coord = _decide_repair_strategy(
        attempt=2,
        err_cat="coordinate_error",
        target_feature_id="hole_1_xy",
        measured_delta=5.0,
        current_failed_feature_ids=["hole_1_xy"],
        prev_attempt={"error_category": "dimension_error", "target_feature_id": "bbox_main", "measured_delta": 10.0},
    )
    assert sw_coord is False and "已解决特征 bbox_main" in note_coord, (sw_coord, note_coord)

    # 5. counterbore_diameter="0" / "0.0" 不应误触发沉头孔策略
    _, names_zero_cb = skb.retrieve_modeling_strategies(
        "简单垫块",
        extracted_dims={"holes": [{"type": "through", "diameter": 8.0, "counterbore_diameter": "0.0", "count": 1}]},
    )
    assert "沉头孔" not in names_zero_cb, names_zero_cb


def test_p1_1_repair_loop_end_to_end_convergence_and_switch(monkeypatch) -> None:
    """端到端集成验证 _run_generate_repair_loop：Attempt 1->2 精准传递 target_feature_id/failed_diagnostics/improvement_note 并按收敛决定策略切换。"""
    from machining_unified.text_to_cad import service
    from machining_unified.text_to_cad.sandbox import SandboxResult

    def _fake_run(metrics: dict) -> SandboxResult:
        return SandboxResult(
            ok=True,
            elapsed_ms=10,
            metrics={"solids": 1, "volume_mm3": 1000.0, "is_valid": True, **metrics},
            resolved_params={},
        )

    # Case A: 同特征 bbox_main 显著收敛（10mm -> 2mm -> 0mm），Attempt 2 保持 local_fix
    runs_a = [
        _fake_run({"bbox_mm": {"x": 90.0, "y": 50.0, "z": 12.0}}),
        _fake_run({"bbox_mm": {"x": 82.0, "y": 50.0, "z": 12.0}}),
        _fake_run({"bbox_mm": {"x": 80.0, "y": 50.0, "z": 12.0}}),
    ]
    calls_a: list[dict] = []

    def _mock_exec_a(*args, **kwargs):
        return runs_a.pop(0)

    def _mock_repair_a(**kwargs):
        calls_a.append(kwargs)
        return ("fix", "def build(params): pass")

    monkeypatch.setattr(service, "execute_cad_script", _mock_exec_a)
    monkeypatch.setattr(service, "repair_cad_code", _mock_repair_a)

    with tempfile.TemporaryDirectory() as tmp:
        _, final_run_a, attempts_a, _, _, defect_a = service._run_generate_repair_loop(
            session_id="s-a",
            part_title="t-a",
            clean_prompt="80x50x12 垫块",
            used_model_id="deepseek",
            initial_code="def build(params): pass",
            sdir=Path(tmp),
            vlm_enabled=False,
            vlm_model_name="",
            assembly_expected=False,
            notify=lambda *a, **kw: None,
            extracted_dims={"bounding_box": {"length": 80.0, "width": 50.0, "height": 12.0, "source": "drawing_annotation"}},
        )
    assert final_run_a.ok and defect_a is None and attempts_a == 3
    assert len(calls_a) == 2
    assert calls_a[0]["repair_mode"] == "local_fix" and calls_a[0]["target_feature_id"] == "bbox_main"
    assert calls_a[1]["repair_mode"] == "local_fix" and calls_a[1]["target_feature_id"] == "bbox_main"
    assert "显著改善" in calls_a[1]["improvement_note"]
    assert calls_a[1]["failed_diagnostics"] and calls_a[1]["failed_diagnostics"][0]["feature_id"] == "bbox_main"

    # Case B: 同特征 feature_bend_1 无改善（delta 10 -> 9.5），Attempt 2 切换 switch_strategy 并定向召回弯杆备用策略
    runs_b = [
        _fake_run({"bbox_mm": {"x": 50.0, "y": 50.0, "z": 50.0}, "geometry_audit": {"torus_summary": [{"major_radius_mm": 10.0, "center": [0, 0, 20.0]}]}}),
        _fake_run({"bbox_mm": {"x": 50.0, "y": 50.0, "z": 50.0}, "geometry_audit": {"torus_summary": [{"major_radius_mm": 10.5, "center": [0, 0, 20.5]}]}}),
        _fake_run({"bbox_mm": {"x": 50.0, "y": 50.0, "z": 50.0}, "geometry_audit": {"torus_summary": [{"major_radius_mm": 20.0, "center": [0, 0, 30.0]}]}}),
    ]
    calls_b: list[dict] = []

    def _mock_exec_b(*args, **kwargs):
        return runs_b.pop(0)

    def _mock_repair_b(**kwargs):
        calls_b.append(kwargs)
        return ("fix", "def build(params): pass")

    monkeypatch.setattr(service, "execute_cad_script", _mock_exec_b)
    monkeypatch.setattr(service, "repair_cad_code", _mock_repair_b)

    with tempfile.TemporaryDirectory() as tmp:
        _, final_run_b, attempts_b, _, _, defect_b = service._run_generate_repair_loop(
            session_id="s-b",
            part_title="t-b",
            clean_prompt="金属零件",
            used_model_id="deepseek",
            initial_code="def build(params): pass",
            sdir=Path(tmp),
            vlm_enabled=False,
            vlm_model_name="",
            assembly_expected=False,
            notify=lambda *a, **kw: None,
            extracted_dims={"features": [{"feature_type": "bend", "radius": 20.0, "center_z": 30.0, "source": "drawing_annotation"}]},
        )
    assert final_run_b.ok and defect_b is None and attempts_b == 3
    assert len(calls_b) == 2
    assert calls_b[0]["repair_mode"] == "local_fix" and calls_b[0]["target_feature_id"] == "feature_bend_1"
    assert calls_b[1]["repair_mode"] == "switch_strategy" and calls_b[1]["target_feature_id"] == "feature_bend_1"
    assert "未能有效改善" in calls_b[1]["improvement_note"]
    assert "备用建模方法" in calls_b[1]["strategy_context"] and "弯杆" in calls_b[1]["strategy_context"]
