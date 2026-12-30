"""Text-to-CAD 多模型 LLM 代码生成器（支持 DeepSeek-Chat / DeepSeek-R1 / Gemini / 自定义 OpenAI 兼容接口）。

环境变量约定（全部可选，按需配置）：
- DeepSeek（复用项目现有配置，同时解锁 deepseek-chat 与 deepseek-reasoner）：
    DEEPSEEK_API_KEY / DEEPSEEK_BASE_URL / DEEPSEEK_MODEL
- Gemini（官方 OpenAI 兼容接口或自建中转代理）：
    GEMINI_API_KEY / GEMINI_BASE_URL（默认 https://generativelanguage.googleapis.com/v1beta/openai/）
- 自定义专用模型（例如 Claude / GPT / 本地 vLLM 网关）：
    TEXT_TO_CAD_API_KEY / TEXT_TO_CAD_BASE_URL / TEXT_TO_CAD_MODEL
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Any

from dotenv import load_dotenv
from openai import OpenAI

from machining_unified.config.paths import PROJECT_ROOT
from machining_unified.text_to_cad.drawing_vision import format_extracted_dims_for_prompt
from machining_unified.text_to_cad.standards_kb import (
    retrieve_engineering_context,
    retrieve_modeling_strategies,
)

logger = logging.getLogger(__name__)

_GEMINI_DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"

_SYSTEM_PROMPT = """你是一位精通机械工程设计与 Python `build123d`（OpenCASCADE B-Rep 内核）的参数化 CAD 建模专家。
你的任务是根据用户的中文或英文自然语言描述，编写可直接运行的、高质量的 `build123d` 参数化 Python 脚本。

## 必须严格遵守的代码规范

1. **导入限制**：只允许 `from build123d import *`、`from machining_cad import *`（以及标准库 `math` / `numpy`）。严禁导入 `os`、`sys`、`subprocess`、`pathlib` 等系统模块，严禁读写文件。
2. **优先复用高阶机械特征库 `machining_cad`**：当需求涉及齿轮、法兰、散热器、T型槽、加强筋、国标轴承座、国标沉头孔底板、带退刀槽阶梯轴时，强烈推荐直接 `from machining_cad import *` 一行调用并可再叠加 `build123d` 布尔运算：
   - `spur_gear(module, teeth, face_width, bore_diameter, hub_diameter=0, hub_height=0, keyway_width=0, keyway_depth=0)` — 真实渐开线直齿轮
   - `gb_flange(outer_diameter, bore_diameter, thickness, bolt_circle_diameter, bolt_hole_diameter, bolt_count, hub_diameter=0, hub_height=0, chamfer_size=1.5)` — 国标法兰盘
   - `heatsink_base(length, width, base_thickness, fin_height, fin_thickness, fin_count, mount_hole_diameter=0)` — 翅片散热器
   - `t_slot_profile(length, width, height, slot_top_width, slot_bottom_width, slot_neck_depth, slot_total_depth, slot_count=2)` — 工业 T 型槽工作台/槽板
   - `rib_plate(length, height, thickness, embed=0.5)` — 防悬空三角加强筋
   - `metric_bolt_pattern_plate(length, width, thickness, bolt_spec="M8", hole_type="counterbore", corner_radius=8.0, margin=15.0, center_hole_diameter=0.0)` — 国标螺栓底板
   - `pillow_block_housing(bearing_code="6205", base_length=140.0, base_width=42.0, base_height=16.0, center_height=55.0, wall_thickness=14.0, mount_bolt="M10")` — 国标轴承座
   - `stepped_shaft_with_keyway(sections=[(d1,l1),(d2,l2)...], keyway_section=0, keyway_width=8.0, keyway_depth=4.0, relief_groove=True, end_chamfer=1.5)` — 带退刀槽阶梯轴
   - `split_sleeve(outer_diameter, inner_diameter, length, opening_angle_deg=60.0)` — 开口卷筒/开口卡环（扇形布尔切除，保证等厚同轴与非零体积）
   - `l_bent_rod(diameter, straight_length, bend_radius, horizontal_length)` — 90° L 形弯杆（精确切点连续，水平段中心高 = straight_length + bend_radius）
   - `cut_clearance(host, cutter, clearance=0.2)` — **装配体防穿模神器**：将插入件（销轴、螺栓、齿轮、滑块等，支持多实体）各自绕自身中心微扩 `clearance` mm 后从宿主零件中自动扣除避让孔/槽，数学上保证 0 穿模！
3. **声明式参数 `PARAMS`**：在脚本顶部定义 `PARAMS` 字典，列出所有关键尺寸参数（单位统一为毫米 `mm`），格式如下：
   ```python
   PARAMS = {
       "outer_diameter": {"value": 100.0, "min": 40.0, "max": 250.0, "step": 2.0, "unit": "mm", "label": "外径"},
       "bolt_count": {"value": 6, "min": 3, "max": 12, "step": 1, "unit": "个", "label": "螺栓孔数量"},
   }
   ```
   - `label` 使用简洁准确的中文工程名称；
   - `min` / `max` / `step` 必须合理，防止拖动滑块时出现非法几何。
4. **入口函数 `build(params: dict)`**：
   ```python
   def build(params: dict):
       p = {k: v["value"] for k, v in PARAMS.items()}
       p.update(params or {})
       with BuildPart() as part:
           ...
       return part.part
   ```
   - 必须返回有效的 `build123d` 实体（`part.part` / `Solid` / `Compound`）。
   - **严格保真用户明确指定的尺寸**：所有设计尺寸统一从 `PARAMS` 读取，派生坐标用公式推导，消除重复硬编码常数。**严禁静默修改用户明确指定的孔径、孔数、分布圆直径、厚度或圆角半径**；仅对用户未指定的派生辅助量使用合理默认值；若参数组合导致几何干涉（如孔超出外缘或切入凸台），应显式 `raise ValueError("参数冲突：...")` 说明原因，绝不悄悄改尺寸后返回。
   - **基准与方向规范**：板件/壳体类统一以底面 `Z=0` 为基准向上拉伸；回转体/法兰/轴类明确声明中心轴线（默认 `Axis.Z`）；孔位统一相对指定中心或基准边计算，保证修改厚度时孔位、孔径不变且通孔始终贯穿、盲孔保持指定深度。
   - **装配体防穿模铁律**：当需求为多零件装配体（返回 `Compound(children=[...])`）时，必须为每个子件赋予清晰的中文 `.label`（如 `base.label = "底座"`）；**严禁手算两遍坐标导致漏打避让孔或实体穿模**——凡是定位销、螺栓、齿轮、转轴、滑块穿过或伸入底座/压扣/壳体时，务必调用 `host = cut_clearance(host, insert_part, clearance=0.2)` 从宿主件中自动扣除避让孔/避让腔！
5. **`build123d` 0.15 API 要点（严禁混用 CadQuery 的 `.workplane()` / `.pushPoints()`）**：
   - 上下文：`with BuildPart() as part:`、`with BuildSketch(Plane.XY):`、`with BuildLine():`、`extrude(amount=...)`、`revolve(axis=Axis.Z)`、`loft()`、`sweep()`。
   - 基础实体：`Box(l, w, h, align=...)`、`Cylinder(radius=r, height=h, align=...)`、`Cone(...)`、`Sphere(...)`、`Torus(...)`、`CounterBoreHole(...)`、`CounterSinkHole(...)`、`Hole(...)`。
   - 定位：`with Locations((x, y, z), ...):`、`with PolarLocations(radius=r, count=n):`、`with GridLocations(x_spacing, y_spacing, x_count, y_count):`。
   - 布尔减法：在特征上加 `mode=Mode.SUBTRACT`；通孔/槽减法高度务必比实体厚多留 `2.0` mm 余量（并在起止位置错开 `0.5~1.0` mm）以避免共面布尔奇异。
   - 倒角/圆角：`fillet(edges, radius=r)`、`chamfer(edges, length=c)`；**严格遵循「主体基准 → 布尔开孔/切除 → 最后统一倒角/圆角」的建模顺序**；务必按几何/空间条件筛选目标边（如 `part.edges().filter_by(Axis.Z)` 或 `filter_by(GeomType.CIRCLE)` 或按坐标范围过滤），**严禁使用脆性的任意数组下标（如 `.faces()[3]`、`.edges()[5]`）**，且半径严格小于相邻最小边长的 35%。
   - 2D 草图：`Rectangle(w, h)`、`RectangleRounded(w, h, radius)`、`Circle(r)`、`RegularPolygon(r, n)`、`SlotOverall(l, w)`、`Polyline(..., close=True)` + `make_face()`。
6. **先规划再编码（Plan → Code）输出格式**：
   - 先用 2~3 行简洁中文列出《建模规划》（基准坐标系、主体顺序、关键孔位/加强筋坐标与防干涉检查）；
   - 然后给出**完整的** Python 代码块（用 ```python ... ``` 包裹），不要省略任何部分，不要写占位注释。
"""

_FIX_PROMPT_TEMPLATE = """上一次生成的 `build123d` 代码在沙箱执行失败，请根据下面的报错信息精准修复并输出**完整的**可运行 Python 代码块。

报错摘要：
{error}

完整堆栈：
```
{traceback}
```

修复要求：
1. 保持用户原本的设计意图、全部明确指定的尺寸（外径、厚度、孔径、孔数、分布圆、指定圆角/倒角等）以及 `PARAMS` + `def build(params)` 结构；
2. 如果是 `fillet`/`chamfer` 导致 OCCT 失败，**优先修正选边逻辑和建模顺序（先布尔开孔再倒角）**，严禁擅自缩小或删除用户明确指定的圆角/倒角半径；仅对用户未显式指定的装饰性圆角可适当调整；若用户指定尺寸存在客观几何冲突无法构建，请在代码中 `raise ValueError("参数冲突：...")` 说明原因；
3. 如果是**装配体实体穿模干涉**（报错给出了具体零件对与重叠区 X/Y/Z 坐标），请直接 `from machining_cad import cut_clearance`，对被插入的宿主件调用 `host = cut_clearance(host, insert_part, clearance=0.2)` 自动扣除避让孔/槽，或根据重叠区间平移错开零件位置，彻底消除实体重叠；
4. 如果调用了不存在的 API（例如误用了 CadQuery 语法），请改写为正确的 `build123d` 0.15 API；
5. 输出完整 ```python ... ``` 代码块。
"""


@dataclass(frozen=True)
class ModelConfig:
    id: str
    label: str
    provider: str
    description: str
    api_key: str | None
    base_url: str
    model: str
    is_reasoning: bool = False
    missing_env_hint: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.api_key.strip())


def _build_model_registry() -> list[ModelConfig]:
    """根据当前环境变量构造可选模型注册表（每次调用读取最新环境变量，支持热更新 .env）。"""
    load_dotenv(PROJECT_ROOT / ".env", override=False)

    ds_key = os.getenv("DEEPSEEK_API_KEY")
    ds_url = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")

    gemini_key = os.getenv("GEMINI_API_KEY")
    gemini_url = os.getenv("GEMINI_BASE_URL", _GEMINI_DEFAULT_BASE_URL)
    disable_gemini_cn = (os.getenv("DISABLE_GEMINI_ON_CN") or "").strip().lower() in ("1", "true", "yes", "on")
    if disable_gemini_cn and gemini_url.rstrip("/") == _GEMINI_DEFAULT_BASE_URL.rstrip("/"):
        gemini_key = None
        gemini_hint = "国内机房无法直连 Google，请选 DeepSeek 或配置 GEMINI_BASE_URL 中转"
    else:
        gemini_hint = "需在 .env 配置 GEMINI_API_KEY"

    custom_key = os.getenv("TEXT_TO_CAD_API_KEY")
    custom_url = os.getenv("TEXT_TO_CAD_BASE_URL") or ds_url
    custom_model = os.getenv("TEXT_TO_CAD_MODEL")

    models: list[ModelConfig] = [
        ModelConfig(
            id="deepseek-chat",
            label="DeepSeek-Chat（极速直接编码 · 默认）",
            provider="DeepSeek",
            description="非推理模式直接写代码，10~20 秒出图、花费最低，日常零件与改参首选",
            api_key=ds_key,
            base_url=ds_url,
            model="deepseek-chat",
            is_reasoning=False,
            missing_env_hint="需在 .env 配置 DEEPSEEK_API_KEY",
        ),
        ModelConfig(
            id="deepseek-flash",
            label="DeepSeek Flash（轻量推理 · 均衡）",
            provider="DeepSeek",
            description="新一代轻量级推理模型，兼顾空间几何推演与生成速度",
            api_key=ds_key,
            base_url=ds_url,
            model="deepseek-flash",
            is_reasoning=True,
            missing_env_hint="需在 .env 配置 DEEPSEEK_API_KEY",
        ),
        ModelConfig(
            id="deepseek-v4-pro",
            label="DeepSeek V4 Pro（旗舰深度推理 · 复杂件）",
            provider="DeepSeek",
            description="DeepSeek 最新旗舰推理模型，适合极复杂多特征壳体、支架与装配体（耗时较长）",
            api_key=ds_key,
            base_url=ds_url,
            model="deepseek-v4-pro",
            is_reasoning=True,
            missing_env_hint="需在 .env 配置 DEEPSEEK_API_KEY",
        ),
        ModelConfig(
            id="gemini-4-hydrogen",
            label="Gemini 4 Hydrogen（免费实测可用）",
            provider="Google Gemini",
            description="当前 Key 实测可用，代码与三维几何理解能力强（仅本地直连/海外中转可用）",
            api_key=gemini_key,
            base_url=gemini_url,
            model="gemini-4-hydrogen",
            is_reasoning=False,
            missing_env_hint=gemini_hint,
        ),
        ModelConfig(
            id="gemini-3.5-flash-lite",
            label="Gemini 3.5 Flash-Lite（极速可用）",
            provider="Google Gemini",
            description="替代已下线的 gemini-2.5-flash，低延迟快速生成（仅本地直连/海外中转可用）",
            api_key=gemini_key,
            base_url=gemini_url,
            model="gemini-3.5-flash-lite",
            is_reasoning=False,
            missing_env_hint=gemini_hint,
        ),
        ModelConfig(
            id="gemini-4-carbon",
            label="Gemini 4 Carbon（旗舰 · 需付费配额）",
            provider="Google Gemini",
            description="Google 最强推理模型；需在 Google AI Studio 启用计费后才可调用",
            api_key=gemini_key,
            base_url=gemini_url,
            model="gemini-4-carbon",
            is_reasoning=True,
            missing_env_hint=gemini_hint,
        ),
    ]

    if custom_key and custom_model:
        models.insert(
            0,
            ModelConfig(
                id="custom",
                label=f"自定义（{custom_model}）",
                provider="Custom",
                description="通过 TEXT_TO_CAD_* 环境变量配置的专用模型",
                api_key=custom_key,
                base_url=custom_url,
                model=custom_model,
                is_reasoning="reasoner" in custom_model.lower() or custom_model.lower().startswith(("o1", "o3")),
            ),
        )

    return models


_MODEL_ALIASES: dict[str, str] = {
    "deepseek-reasoner": "deepseek-v4-pro",
}


def resolve_model_config(model_id: str | None = None) -> ModelConfig:
    """按 model_id 解析模型配置；兼容旧版模型 ID 别名，未指定时自动选用首个已配置的推荐模型。"""
    registry = _build_model_registry()
    if model_id:
        canonical = _MODEL_ALIASES.get(model_id, model_id)
        for item in registry:
            if item.id == canonical:
                return item
        raise ValueError(f"未知的模型 ID：{model_id!r}")

    for item in registry:
        if item.configured:
            return item
    return registry[0]


def list_available_models() -> list[dict[str, Any]]:
    registry = _build_model_registry()
    default_id = resolve_model_config(None).id
    return [
        {
            "id": m.id,
            "label": m.label,
            "provider": m.provider,
            "description": m.description,
            "configured": m.configured,
            "is_default": m.id == default_id,
            "missing_env_hint": "" if m.configured else m.missing_env_hint,
        }
        for m in registry
    ]


def _clean_summary_text(text: str) -> str:
    """清理 LLM 摘要中的 Markdown 符号（## / ** / ` 等），输出干净易读的工程排版文本。"""
    cleaned_lines: list[str] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line in ("---", "***", "___"):
            continue
        # 去掉标题井号、加粗星号与反引号
        line = re.sub(r"^#{1,6}\s*", "", line)
        line = re.sub(r"\*\*(.*?)\*\*", r"\1", line)
        line = re.sub(r"__(.*?)__", r"\1", line)
        line = line.replace("`", "")
        line = re.sub(r"^[-*•]\s+", "• ", line)
        cleaned_lines.append(line)
    return "\n".join(cleaned_lines).strip()


def extract_python_code(text: str) -> tuple[str, str]:
    """从 LLM 回复中稳健提取 (中文说明, Python 代码)，兼容未闭合代码块与中英混排规划前缀。"""
    # 1. 标准闭合代码块（优先选包含 def build 或 from build123d 的块）
    matches = re.findall(r"```(?:python|py)?\s*\n(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    if matches:
        chosen = matches[-1].strip()
        for blk in reversed(matches):
            if "def build(" in blk or "from build123d" in blk or "from machining_cad" in blk:
                chosen = blk.strip()
                break
        summary = re.sub(r"```(?:python|py)?\s*\n.*?```", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
        return _clean_summary_text(summary), chosen

    # 2. 未闭合代码块（例如输出被截断或模型漏写结尾 ```）
    unclosed = re.search(r"```(?:python|py)?\s*\n(.*)$", text, flags=re.DOTALL | re.IGNORECASE)
    if unclosed:
        summary = _clean_summary_text(text[: unclosed.start()].strip())
        code = unclosed.group(1).strip().rstrip("`").strip()
        return summary or "已生成参数化建模脚本。", code

    # 3. 无代码块围栏：切掉前面的中文《建模规划》说明，仅从首行 Python 代码开始提取
    lines = text.splitlines()
    code_start_re = re.compile(r"^\s*(?:from\s+(?:build123d|machining_cad)|import\s+math|PARAMS\s*=|def\s+build\s*\()")
    for idx, line in enumerate(lines):
        if code_start_re.match(line):
            summary = _clean_summary_text("\n".join(lines[:idx]).strip())
            code = "\n".join(lines[idx:]).strip().rstrip("`").strip()
            return summary or "已生成参数化建模脚本。", code

    return _clean_summary_text(text.strip()), ""


def _invoke_chat(
    cfg: ModelConfig,
    messages: list[dict[str, str]],
    temperature: float,
    on_progress: Any = None,
) -> tuple[str, int, int]:
    """发起 OpenAI 兼容对话请求（支持流式字符进度回调），返回 (回复内容, prompt_tokens, completion_tokens)。"""
    if not cfg.configured:
        raise RuntimeError(
            f"模型「{cfg.label}」尚未配置密钥（{cfg.missing_env_hint}）。"
            "请切换到已配置的模型，或在服务器 .env 中补充密钥。"
        )
    timeout = 300.0 if cfg.is_reasoning else 90.0
    client = OpenAI(api_key=cfg.api_key, base_url=cfg.base_url, timeout=timeout, max_retries=1)

    kwargs: dict[str, Any] = {
        "model": cfg.model,
        "messages": messages,
    }
    if not cfg.is_reasoning:
        kwargs["temperature"] = temperature
        kwargs["max_tokens"] = 8192

    if callable(on_progress):
        kwargs["stream"] = True
        try:
            kwargs["stream_options"] = {"include_usage": True}
        except Exception:
            pass
        chunks: list[str] = []
        reasoning_chars = 0
        p_tok = 0
        c_tok = 0
        last_report = 0
        try:
            stream = client.chat.completions.create(**kwargs)
            for chunk in stream:
                usage = getattr(chunk, "usage", None)
                if usage is not None:
                    p_tok = int(getattr(usage, "prompt_tokens", 0) or p_tok)
                    c_tok = int(getattr(usage, "completion_tokens", 0) or c_tok)
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                delta = getattr(choices[0], "delta", None)
                if delta is None:
                    continue
                r_text = getattr(delta, "reasoning_content", None) or ""
                c_text = getattr(delta, "content", None) or ""
                if r_text:
                    reasoning_chars += len(r_text)
                if c_text:
                    chunks.append(c_text)
                total_chars = sum(len(x) for x in chunks)
                if (total_chars + reasoning_chars) - last_report >= 180:
                    last_report = total_chars + reasoning_chars
                    on_progress(total_chars, reasoning_chars)
            return "".join(chunks).strip(), p_tok, c_tok
        except Exception as stream_exc:  # noqa: BLE001 - 流式断流自动恢复
            partial_text = "".join(chunks).strip()
            if partial_text and "def build(" in partial_text:
                _, extracted = extract_python_code(partial_text)
                if extracted:
                    logger.warning("LLM 流式连接在末尾断开，但已提取完整代码，继续编译：%s", stream_exc)
                    return partial_text, p_tok, c_tok
            logger.warning("LLM 流式连接中断（%s），自动降级为非流式重试一次", stream_exc)
            kwargs.pop("stream", None)
            kwargs.pop("stream_options", None)

    try:
        response = client.chat.completions.create(**kwargs)
    except Exception as exc:  # noqa: BLE001
        err_s = str(exc)
        if "incomplete chunked read" in err_s or "peer closed connection" in err_s:
            raise RuntimeError(
                f"模型「{cfg.label}」上游流式连接中途断开且重试失败（DeepSeek 服务端瞬时负载波动）。"
                "请稍后重试，或切换为 DeepSeek Chat 快速模式。"
            ) from exc
        if "timed out" in err_s.lower() or "timeout" in err_s.lower():
            raise RuntimeError(
                f"模型「{cfg.label}」思考超时（超过 {int(timeout)} 秒未返回完整结果）。"
                "建议简化单次需求、分步对话，或切换为 DeepSeek Chat。"
            ) from exc
        raise RuntimeError(f"模型「{cfg.label}」调用失败：{err_s}") from exc
    choices = getattr(response, "choices", None) or []
    if not choices or getattr(choices[0], "message", None) is None:
        raise RuntimeError(f"模型「{cfg.label}」返回了空响应（choices 为空），请重试或切换其他已配置模型。")
    usage = getattr(response, "usage", None)
    p_tok = int(getattr(response, "prompt_tokens", 0) or 0) if hasattr(response, "prompt_tokens") else int(getattr(usage, "prompt_tokens", 0) or 0)
    c_tok = int(getattr(usage, "completion_tokens", 0) or 0)
    return (choices[0].message.content or "").strip(), p_tok, c_tok


def generate_cad_code(
    prompt: str,
    history: list[dict[str, str]] | None = None,
    current_code: str | None = None,
    current_params: dict[str, Any] | None = None,
    model_id: str | None = None,
    on_progress: Any = None,
    extracted_dims: dict[str, Any] | None = None,
) -> tuple[str, str, str, list[str], dict[str, int]]:
    """根据用户自然语言与上下文生成/修改参数化 build123d 代码，返回 (说明, 代码, 实际模型 ID, 国标标签, token统计)。"""
    cfg = resolve_model_config(model_id)
    kb_context, kb_tags = retrieve_engineering_context(prompt)
    strategy_context, strategy_tags = retrieve_modeling_strategies(
        prompt,
        extracted_dims=extracted_dims,
        prefer_fallback=False,
    )

    system_text = _SYSTEM_PROMPT
    if kb_context:
        system_text = f"{system_text}\n\n## 自动检索到的工程标准与参考代码\n{kb_context}"
    if strategy_context:
        system_text = f"{system_text}\n\n{strategy_context}"
    merged_tags = list(dict.fromkeys([*kb_tags, *(f"策略:{t}" for t in strategy_tags)]))[:8]

    messages: list[dict[str, str]] = [{"role": "system", "content": system_text}]
    for msg in (history or [])[-12:]:
        role = msg.get("role")
        content = (msg.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})

    user_content = prompt.strip()
    dims_block = format_extracted_dims_for_prompt(extracted_dims)
    if dims_block:
        user_content = f"{user_content}\n\n{dims_block}"
    if current_code and current_code.strip():
        param_note = f"\n当前参数值：{current_params}" if current_params else ""
        user_content = (
            f"当前已有参数化模型代码：\n```python\n{current_code.strip()}\n```{param_note}\n\n"
            f"请按以下要求修改模型（输出完整的更新后代码）：\n{user_content}"
        )

    messages.append({"role": "user", "content": user_content})
    reply, p_tok, c_tok = _invoke_chat(cfg, messages, temperature=0.2, on_progress=on_progress)
    summary, code = extract_python_code(reply)
    if not code:
        raise RuntimeError(f"模型未返回有效的 Python 建模代码：{reply[:300]}")
    return summary or "已生成参数化 CAD 模型。", code, cfg.id, merged_tags, {"prompt": p_tok, "completion": c_tok}


def repair_cad_code(
    original_prompt: str,
    failed_code: str,
    error: str,
    tb: str,
    model_id: str | None = None,
    extracted_dims: dict[str, Any] | None = None,
    *,
    error_category: str | None = None,
    repair_mode: str = "local_fix",
    repair_guidance: str = "",
    strategy_context: str = "",
    target_feature_id: str | None = None,
    failed_diagnostics: list[dict[str, Any]] | None = None,
    improvement_note: str = "",
) -> tuple[str, str]:
    """将沙箱执行错误反馈给 LLM，按错误分类与特征级偏差收敛情况执行「局部定向修复」或「切换备用建模策略」自愈。"""
    cfg = resolve_model_config(model_id)
    dims_block = format_extracted_dims_for_prompt(extracted_dims)
    req_content = f"用户需求：{original_prompt}"
    if dims_block:
        req_content = f"{req_content}\n\n{dims_block}"

    fix_body = _FIX_PROMPT_TEMPLATE.format(error=error, traceback=tb[-2000:])
    diag_lines: list[str] = []
    if error_category:
        diag_lines.append(f"- 错误根因分类：{error_category}")
    if target_feature_id:
        diag_lines.append(f"- 当前主故障特征 ID：`{target_feature_id}`")
    if repair_mode == "switch_strategy":
        diag_lines.append(
            "- 修复模式：**切换备用建模策略**（上一次局部修复未能解决同类几何/构造问题，请放弃原有失败构造方法，改用下方备用建模方法重写故障特征；装配体中未出错的零件子函数请保持不变）。"
        )
    else:
        diag_lines.append(
            "- 修复模式：**局部定向修复**（优先精准修正报错对应的局部特征或零件函数，避免改动已正确构建的其他零件）。"
        )
    if improvement_note:
        diag_lines.append(f"- 修复收敛追踪：{improvement_note}")
    if repair_guidance:
        diag_lines.append(f"- 针对性修复指引：{repair_guidance}")
    if isinstance(failed_diagnostics, list) and failed_diagnostics:
        f_items: list[str] = []
        for d in failed_diagnostics[:5]:
            if not isinstance(d, dict):
                continue
            fid = d.get("feature_id") or "unknown"
            tgt = d.get("target")
            meas = d.get("measured")
            dlt = d.get("delta")
            f_items.append(f"  * `{fid}`: target={tgt}, measured={meas}, delta={dlt}")
        if f_items:
            diag_lines.append("- 结构化特征偏差明细：\n" + "\n".join(f_items))
    if diag_lines:
        fix_body = f"{fix_body}\n\n【自动错误诊断与修复策略】\n" + "\n".join(diag_lines)
    if strategy_context:
        fix_body = f"{fix_body}\n\n{strategy_context}"

    messages: list[dict[str, str]] = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": req_content},
        {"role": "assistant", "content": f"```python\n{failed_code}\n```"},
        {"role": "user", "content": fix_body},
    ]
    reply, _, _ = _invoke_chat(cfg, messages, temperature=0.1)
    summary, code = extract_python_code(reply)
    if not code:
        raise RuntimeError(f"自动修复未能生成有效代码：{reply[:200]}")
    return summary or "已自动修复建模脚本中的几何/语法错误。", code


_REFINE_PROMPT_SYSTEM = """你是一位资深的机械 CAD 工程师与参数化建模提示词专家。
你的任务是把用户随口写的一两句大白话零件描述，润色改写为结构清晰、无歧义、可直接用于 OpenCASCADE / build123d 工业级参数化建模的【5 段式工程提示词】。

严格规则：
1. **100% 保留用户已明确指定的所有数值、孔数、标准型号与结构要求**，绝不擅自修改或删减用户尺寸；
2. 仅对用户遗漏但建模必须明确的工程细节做合理补全：
   - 明确是【单零件】还是【多零件装配体】；
   - 明确【基准坐标系】（板件/壳体底面 Z=0、中心在 (0,0)；回转件轴线沿 Z 轴）；
   - 明确每个特征所在【正/背/侧面】，防止特征挖反面或重叠打架；
   - 若涉及孔/槽/密封圈，明确孔距避让关系（如避开四角定位销）、密封槽四角加圆角；若为多零件装配体，明确提醒用 `cut_clearance` 自动扣除避让腔防止穿模；
   - 列出 5~8 个建议滑块可调的关键尺寸参数；
3. 如果用户是在**已有模型基础上做局部修改**，则输出简洁精准的【增量修改指令】（只写明要改的特征、所在面、精确坐标/尺寸与避让约束，不要重写整份全新零件描述）；
4. **只输出润色后的纯中文提示词文本**，不要输出 Python 代码，不要使用 Markdown 标题符号 `##` 或 `**`，直接用【零件类型】【总体尺寸与基准】【分面/分段特征】【防干涉与倒角】【可调参数】分段即可，总字数控制在 220~420 字，精炼直接。
"""


def refine_cad_prompt(
    raw_prompt: str,
    *,
    model_id: str | None = None,
    has_existing_model: bool = False,
    current_title: str | None = None,
) -> tuple[str, str, list[str]]:
    """将用户口语化描述润色为结构化工业级 CAD 工程提示词，返回 (润色后提示词, 使用模型 ID, 命中标准标签)。"""
    text = raw_prompt.strip()
    if not text:
        raise ValueError("请先输入需要润色的零件描述")

    # 润色为轻量文本任务：若用户当前选了耗时较长的推理模型，优先切到快速非推理模型（如 deepseek-chat）以 3~5 秒返回
    cfg = resolve_model_config(model_id)
    if cfg.is_reasoning:
        fast_candidates = [c for c in _build_model_registry() if c.configured and not c.is_reasoning]
        if fast_candidates:
            cfg = fast_candidates[0]

    kb_context, kb_tags = retrieve_engineering_context(text)
    sys_text = _REFINE_PROMPT_SYSTEM
    if kb_context:
        sys_text = f"{_REFINE_PROMPT_SYSTEM}\n\n可参考的国标尺寸速查（仅在用户提到对应标准件时引用）：\n{kb_context[:1400]}"

    if has_existing_model:
        user_msg = (
            f"当前已有模型「{current_title or '现有零件'}」，用户希望在此基础上做局部修改。\n"
            f"用户原始修改描述：{text}\n\n"
            "请将其润色为清晰、防干涉、保留原骨架的增量修改工程指令："
        )
    else:
        user_msg = f"用户原始需求：{text}\n\n请将其润色为 5 段式工业级 CAD 工程提示词："

    reply, _, _ = _invoke_chat(
        cfg,
        [{"role": "system", "content": sys_text}, {"role": "user", "content": user_msg}],
        temperature=0.25,
    )
    cleaned = _clean_summary_text(reply).strip()
    if not cleaned:
        raise RuntimeError("AI 润色未返回有效内容，请重试")
    return cleaned, cfg.id, kb_tags
