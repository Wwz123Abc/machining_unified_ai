"""PLM/ERP 连接器回归（工业化计划 M2）。

分两层：
1. 纯逻辑层，直接调用 ``services/plm_connector.py``，用真实 508 条生产目录
   验证精确匹配、归一化匹配、BOM 批量校验（含去重、含命中与不命中混合）；
2. HTTP 层，用 FastAPI ``TestClient``（不需要真的起 uvicorn 子进程——这两个
   接口没有 O5 那种并发/多 worker 状态一致性问题，TestClient 足够真实）
   验证 `/parts/{part_id}` 与 `/bom/validate` 两个新端点。

如实说明：这里验证的是"连接器暴露的能力本身正确"，不是"接了一个真实
PLM/ERP 系统能跑通"——这台环境没有可对接的真实 PLM/ERP。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_plm_connector.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from machining_unified.cad.retrieval import load_cad_catalog  # noqa: E402
from machining_unified.services.plm_connector import find_part_by_id, validate_bom  # noqa: E402

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def test_find_part_by_id_real_catalog() -> None:
    print("\n== 图号反查（真实目录） ==")
    check("空字符串返回 None，不误命中任何记录", find_part_by_id("") is None)
    check("不存在的图号返回 None", find_part_by_id("这个图号绝对不存在-XYZ-999") is None)

    found = find_part_by_id("TEACH-CAD-001")
    check("已知图号精确命中", found is not None and found["part_id"] == "TEACH-CAD-001", str(found))
    if found:
        check("反查结果带材料信息（来自 design_metadata）", found["design_metadata"].get("material") == "45钢")
        check("反查结果带来源文件", bool(found.get("source_file")))
        check("反查结果不泄漏内部检索字段（search_text 不应出现）", "search_text" not in found)

    # 归一化匹配：给一个带三位产品前缀的变体图号，应该仍能命中同一条记录
    # （与 BOM 导入 read_bom() 用的是同一套 normalized_part_id 规则）。
    prefixed = find_part_by_id("001TEACH-CAD-001")
    check(
        "归一化匹配：加三位前缀仍能命中同一条记录",
        prefixed is not None and prefixed["part_id"] == "TEACH-CAD-001",
        str(prefixed),
    )


def test_validate_bom_real_catalog() -> None:
    print("\n== BOM 校验（真实目录，命中/不命中混合，含重复图号） ==")
    result = validate_bom(["TEACH-CAD-001", "TEACH-CAD-001", "TEACH-CAD-002", "不存在的图号-ABC"])
    check("重复图号去重后只统计一次（3 个唯一图号）", result["requested_count"] == 3, str(result["requested_count"]))
    check("命中 2 条", result["matched_count"] == 2, str(result["matched_count"]))
    check("未命中 1 条", result["unmatched_count"] == 1, str(result["unmatched_count"]))
    check("未命中列表包含正确的图号", result["unmatched"] == ["不存在的图号-ABC"], str(result["unmatched"]))
    matched_ids = {item["part_id"] for item in result["matched"]}
    check("命中列表包含正确的图号", matched_ids == {"TEACH-CAD-001", "TEACH-CAD-002"}, str(matched_ids))

    empty_and_blank = validate_bom(["", "   ", "TEACH-CAD-003"])
    check("空白图号被过滤，不当作一条待查记录", empty_and_blank["requested_count"] == 1, str(empty_and_blank))


def test_http_endpoints() -> None:
    print("\n== HTTP 层：/parts/{part_id} 与 /bom/validate（FastAPI TestClient） ==")
    from fastapi.testclient import TestClient
    from machining_unified.api.service import app

    with TestClient(app) as client:
        ok = client.get("/parts/TEACH-CAD-001")
        check("已知图号反查返回 200", ok.status_code == 200, str(ok.status_code))
        check("响应体包含正确 part_id", ok.json().get("part_id") == "TEACH-CAD-001", str(ok.json()))

        missing = client.get("/parts/绝对不存在的图号-XYZ")
        check("未知图号反查返回 404（不是 200 空结果，也不是 500）", missing.status_code == 404, str(missing.status_code))

        bom_response = client.post(
            "/bom/validate",
            json={"part_ids": ["TEACH-CAD-001", "TEACH-CAD-002", "不存在的图号"]},
        )
        check("BOM 校验返回 200", bom_response.status_code == 200, str(bom_response.status_code))
        body = bom_response.json()
        check("BOM 校验命中数正确", body["matched_count"] == 2, str(body))
        check("BOM 校验未命中数正确", body["unmatched_count"] == 1, str(body))

        empty_bom = client.post("/bom/validate", json={"part_ids": []})
        check("空 BOM 列表返回 400（用户输入错误，不是服务器错误）", empty_bom.status_code == 400, str(empty_bom.status_code))


def main() -> int:
    catalog = load_cad_catalog()
    if not check("CAD 目录非空（前置条件）", len(catalog) > 0):
        return 1

    test_find_part_by_id_real_catalog()
    test_validate_bom_real_catalog()
    test_http_endpoints()

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("PLM/ERP 连接器回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
