"""O5 FastAPI 服务壳端到端回归。

启动一个真实的多 worker 服务子进程，覆盖：健康检查、指标、文字/STEP 同步
检索、图片检索的异步任务（提交 -> 轮询）、以及验收标准本身——
10 并发文字查询 p95<3s。

**为什么必须多 worker，且这是测试的一部分，不是可选项**：单 worker 下
检索链路（BM25/知识图谱遍历）大量是纯 Python 计算，受 GIL 限制，10 个
并发请求基本互相排队——实测单 worker p95 4.76s，直接不达标。第一次测
4 worker 也失败过（p95 18.7s）：那次是因为只发了一次预热请求，只碰巧
warm 了 4 个 worker 进程里的 1 个，其余 3 个在真正的并发流量里现场冷启动
BGE 模型；这个 bug 已经在 ``machining_unified/api/service.py`` 的
``_on_startup`` 钩子里修掉（每个 worker 进程启动时都跑一次真实哑查询）。
这条测试如果哪天又变慢，先怀疑是不是这个预热钩子被改坏了，而不是并发数不够。

**验收阈值 p95<3s 只在机器空闲时成立，不是任何负载下的硬保证**：4 worker 争抢
的是同一台机器的 CPU 核数；复验时曾观测到与其它回归任务并行跑时 p95=4.15s
不达标，隔离环境下稳定复现 2.25~2.60s 通过——这不是产品回归，是并发验收本身
对同机负载敏感。在 CI 或和其它任务共享机器时跑这条测试，偶发超过 3s 不代表
服务变慢了，先看当时机器上还有没有别的重负载在跑。

运行：

    .\\.venv\\Scripts\\python.exe tests\\test_api_service.py

退出码 0 表示通过。会拉起一个子进程服务并在结束时清理，不需要提前手动启动服务。
"""

from __future__ import annotations

import io
import platform
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from machining_unified.cad.retrieval import load_cad_catalog  # noqa: E402
from machining_unified.cad.visual import model_preview  # noqa: E402

PORT = 8123
BASE = f"http://127.0.0.1:{PORT}"
WORKERS = 4
STARTUP_TIMEOUT = 90.0
LOAD_TEST_QUERIES = [
    "带键槽的轴类零件", "薄壁套筒", "带轴承孔的箱体", "法兰盘", "联轴器",
    "传动轴", "轴承座", "端盖", "支架", "螺栓连接件",
]

_failures: list[str] = []

try:
    import pytest as _pytest  # noqa: E402
except ImportError:
    _pytest = None

if _pytest is not None:
    @_pytest.fixture(scope="module", autouse=True)
    def _skip_if_standalone_server_not_running():
        """pytest 直接收集本文件时不会自动拉起 4-worker 子进程；若 8123 端口未运行则优雅跳过。
        独立端到端压测请运行：python tests/test_api_service.py
        """
        try:
            resp = httpx.get(f"{BASE}/healthz", timeout=1.5)
            if resp.status_code not in (200, 503):
                _pytest.skip(f"O5 独立服务未就绪（HTTP {resp.status_code}），跳过；请运行 python tests/test_api_service.py")
        except httpx.TransportError:
            _pytest.skip("O5 独立服务（127.0.0.1:8123）未启动，跳过；完整压测请运行 python tests/test_api_service.py")


def check(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not condition:
        _failures.append(label)
    return condition


def _wait_for_startup(process: subprocess.Popen) -> bool:
    deadline = time.perf_counter() + STARTUP_TIMEOUT
    while time.perf_counter() < deadline:
        if process.poll() is not None:
            return False  # 进程提前退出，启动失败
        try:
            response = httpx.get(f"{BASE}/healthz", timeout=3)
            if response.status_code in (200, 503):
                return True
        except httpx.TransportError:
            pass
        time.sleep(1)
    return False


def test_healthz_and_metrics() -> None:
    print("\n== 1. /healthz 与 /metrics ==")
    response = httpx.get(f"{BASE}/healthz", timeout=10)
    check("healthz 状态码 200", response.status_code == 200, str(response.status_code))
    body = response.json()
    check("healthy 为 True", body["healthy"] is True, str(body))

    response = httpx.get(f"{BASE}/metrics", timeout=10)
    check("metrics 状态码 200", response.status_code == 200)
    metrics = response.json()
    check("metrics 含 latency/failure_rate/cache_hit_rate/alerts", set(metrics.keys()) >= {"latency", "failure_rate", "cache_hit_rate", "alerts"}, str(sorted(metrics.keys())))


def test_search_text() -> None:
    print("\n== 2. POST /search/text ==")
    response = httpx.post(f"{BASE}/search/text", json={"query": "带键槽的轴类零件", "top_k": 3}, timeout=30)
    check("状态码 200", response.status_code == 200, str(response.status_code))
    body = response.json()
    # W5 起 /search/text 不再回传 semantic 字段——语义分支 2026-08-17 起
    # 就不再单独展示给用户（CLAUDE.md 第 12 节），W5 把这条原则一并
    # 落到 API 契约里，不是遗漏。
    check("不含 semantic 字段（W5 起已移除）", "semantic" not in body, str(list(body.keys())))
    check("needs_clarification 为 False", body["needs_clarification"] is False)
    check("hybrid 结果非空", len(body["hybrid"]) > 0, str(len(body.get("hybrid", []))))

    # N1：自然语言理解开启时应返回结构化识别结果
    response = httpx.post(
        f"{BASE}/search/text",
        json={"query": "带法兰的轴承座，材质是45钢", "top_k": 3, "nl_enabled": True},
        timeout=30,
    )
    check("NL 状态码 200", response.status_code == 200, str(response.status_code))
    nl_body = response.json()
    check(
        "NL 识别出材料=45钢",
        nl_body.get("nl_structured", {}).get("attributes", {}).get("material") == "45钢",
        str(nl_body.get("nl_structured")),
    )
    check("NL 命中 TEACH-CAD-001", any(hit["part_id"] == "TEACH-CAD-001" for hit in nl_body["hybrid"]), str(nl_body["hybrid"]))

    response = httpx.post(f"{BASE}/search/text", json={"query": "  ", "top_k": 3}, timeout=10)
    check("空查询返回 400", response.status_code == 400, str(response.status_code))


def test_search_step() -> None:
    print("\n== 3. POST /search/step ==")
    step_file = ROOT / "data/enterprise/cad_samples/TEACH-CAD-001_shaft_keyway.step"
    if not check("查询用 STEP 文件存在", step_file.is_file(), str(step_file)):
        return
    with step_file.open("rb") as handle:
        response = httpx.post(
            f"{BASE}/search/step",
            files={"file": ("query.step", handle, "application/octet-stream")},
            params={"top_k": 3},
            timeout=60,
        )
    check("状态码 200", response.status_code == 200, str(response.status_code))
    body = response.json()
    # 上传的是 TEACH-CAD-001 自身的源文件，指纹全等 + 网格验证通过，
    # 应当落在 identical 区（分数恒 1.0），并因此被 geometry 区的
    # exclude_part_ids 排除——这不是缺陷，是 I1/I2 身份检索的设计本身
    # （见 services/model_search.py 的 search_by_step）。此前这里错误地
    # 断言 geometry[0] 是自己，实际上 geometry[0] 本就该是另一个不同但
    # 相似的零件；已改为断言 identical 区命中自身。
    check("身份区非空", len(body["identical"]) > 0, str(body["identical"]))
    check("自检索命中身份区且分数为 1.0", body["identical"][0]["part_id"] == "TEACH-CAD-001" and body["identical"][0]["score"] == 1.0, str(body["identical"][0]))
    check("携带真实体积（非占位符）", body["identical"][0]["volume_mm3"] is not None and body["identical"][0]["volume_mm3"] > 0)
    check("几何结果非空", len(body["geometry"]) > 0)
    check("几何区不与身份区重复自身", all(hit["part_id"] != "TEACH-CAD-001" for hit in body["geometry"]), str(body["geometry"]))


def test_search_image_async_job() -> None:
    print("\n== 4. POST /search/image 异步任务（提交 -> 轮询）==")
    catalog = load_cad_catalog()
    buffer = io.BytesIO()
    model_preview(catalog[0]).save(buffer, format="PNG")
    buffer.seek(0)

    response = httpx.post(
        f"{BASE}/search/image",
        files={"file": ("query.png", buffer, "image/png")},
        params={"top_k": 3},
        timeout=15,
    )
    check("提交状态码 202", response.status_code == 202, str(response.status_code))
    job_id = response.json().get("job_id")
    check("返回 job_id", bool(job_id), str(response.json()))
    if not job_id:
        return

    deadline = time.perf_counter() + 90
    final_body = None
    while time.perf_counter() < deadline:
        poll = httpx.get(f"{BASE}/jobs/{job_id}", timeout=10)
        body = poll.json()
        if body["status"] != "pending":
            final_body = body
            break
        time.sleep(1)
    check("任务在 90s 内完成", final_body is not None, f"最终状态: {final_body['status']}" if final_body else "超时仍为 pending")
    if final_body is not None:
        check("任务状态为 done", final_body["status"] == "done", str(final_body))
        if final_body["status"] == "done":
            check("视觉结果非空", len(final_body["result"]) > 0)
            check("自检索命中排第一", final_body["result"][0]["part_id"] == str(catalog[0]["part_id"]), str(final_body["result"][0]))

    check("不存在的 job_id 返回 404", httpx.get(f"{BASE}/jobs/does-not-exist", timeout=10).status_code == 404)


def test_concurrency_p95() -> None:
    """验收标准本身：10 并发文字查询 p95<3s。"""
    print("\n== 5. 验收：10 并发文字查询 p95<3s ==")
    # 预热：确保这次测量不是撞上首次冷启动（虽然 _on_startup 已经在每个
    # worker 里预热过一次，这里再发一轮双重保险，避免测试本身引入误判）。
    httpx.post(f"{BASE}/search/text", json={"query": LOAD_TEST_QUERIES[0], "top_k": 3}, timeout=60)

    def one_request(query: str) -> tuple[float, int]:
        started = time.perf_counter()
        response = httpx.post(f"{BASE}/search/text", json={"query": query, "top_k": 3}, timeout=30)
        return time.perf_counter() - started, response.status_code

    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = [pool.submit(one_request, query) for query in LOAD_TEST_QUERIES]
        results = [future.result() for future in as_completed(futures)]

    elapsed_list = sorted(elapsed for elapsed, _ in results)
    statuses = [status for _, status in results]
    p95_index = min(len(elapsed_list) - 1, int(0.95 * len(elapsed_list)))
    p95 = elapsed_list[p95_index]

    check("全部请求状态码 200", all(status == 200 for status in statuses), str(statuses))
    check(f"p95 < 3.0s（workers={WORKERS}）", p95 < 3.0, f"p95={p95:.3f}s，全部耗时={[round(e, 2) for e in elapsed_list]}")


def main() -> int:
    process = subprocess.Popen(
        [
            sys.executable, str(ROOT / "scripts" / "run_api.py"),
            "--port", str(PORT), "--workers", str(WORKERS),
        ],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        print(f"启动 O5 服务子进程（{WORKERS} workers），等待就绪（预热 BGE 模型，可能需要一分钟）...")
        if not check("服务在超时内就绪", _wait_for_startup(process)):
            return 1

        test_healthz_and_metrics()
        test_search_text()
        test_search_step()
        test_search_image_async_job()
        test_concurrency_p95()
    finally:
        # uvicorn 多 worker 会 fork/spawn 出子进程；Windows 下
        # Popen.terminate() 只杀父进程 PID，worker 子进程会变成孤儿继续跑，
        # 下次测试再起服务会撞端口占用。必须用 taskkill /T 杀整棵进程树。
        if platform.system() == "Windows":
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True, timeout=15,
            )
        else:
            process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=15)

    print("\n" + "=" * 60)
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("O5 服务壳端到端回归全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
