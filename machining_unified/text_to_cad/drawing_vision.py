"""多模态工程图 / 三视图识图与结构化几何校验引擎（Text-to-CAD 多模态输入）。

职责：
1. 标准化上传的 2D 工程图 / 三视图 / 剖视图（PNG/JPG/WebP/PDF）：
   - 保留高分辨率原图（长边 <= 2400px PNG）避免小字标注失真，同时生成轻量缩略图（<= 360px）；
   - PDF 通过可选依赖 ``pymupdf`` 光栅化（上限 4 页）并同步提取矢量原生标注文本；
   - 落盘至 ``TEXT_TO_CAD_DIR/_uploads/{image_id}/``，支持 TTL 自动清理。
2. 调用多模态视觉大模型（支持多模型自动回退链）执行 8 步工程图精读与 6 级文字/图纸冲突消解，
   输出双轨结果：人类可编辑 5 段式 ``spec_prompt`` + 机器可读结构化 ``extracted_dims``。
3. 基于 OCCT 实测几何事实（外包尺寸、孔特征表、Z 分层）对高置信度图纸目标做确定性几何核验。
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import math
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from openai import OpenAI
from PIL import Image, ImageOps

from machining_unified.config.paths import PROJECT_ROOT, TEXT_TO_CAD_DIR

logger = logging.getLogger(__name__)

_GEMINI_DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
_DASHSCOPE_DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"

MAX_DRAWING_IMAGES = 4
MAX_UPLOAD_FILE_BYTES = 15 * 1024 * 1024  # 15 MB per file
MAX_PDF_PAGES = 4
HIGHRES_LONG_EDGE = 2400
THUMBNAIL_LONG_EDGE = 360
VLM_IMAGE_LONG_EDGE = 2048
MAX_PDF_RENDER_PIXELS = 2400 * 2400

_UPLOAD_ID_RE = re.compile(r"^img_[a-zA-Z0-9_-]{6,48}$")
_ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_HIGH_CONFIDENCE_SOURCES = frozenset({"user_override", "user_confirmed", "drawing_annotation", "derived"})

_DRAWING_EXTRACTION_SYSTEM_PROMPT = """你是一位资深的机械设计工程师与 2D 工程图审图专家。
你的任务是精读用户上传的 2D 机械工程图 / 三视图 / 剖视图 / 零件照片，并融合用户的文字说明，输出【完全忠实于图纸标注、无歧义、可直接用于 OpenCASCADE / build123d 参数化建模】的双轨规格（人类可编辑 5 段式提示词 + 机器可读结构化几何 JSON）。

## 8 步工程图精读流程
1. 判断图纸类型（标准三视图 / 剖视图 / 局部放大图 / 轴测渲染图 / 实物照片）；
2. 判断投影法（第一角法 / 第三角法）；
3. 识别主视图、俯视图、左/右视图的投影对应关系；
4. 识别剖视图（A-A、B-B）与局部放大图中的盲孔深度、沉孔底面高度、内部台阶与薄壁；
5. 统一各视图坐标系基准（板件/支架类默认底面 Z=0、中心在 X=0, Y=0；回转体轴线沿 Z 轴）；
6. 跨视图关联同一特征（例如俯视图的圆孔 + 主/剖视图的孔深或沉孔底面高度）；
7. 逐项提取明确标注尺寸（外包长宽高、各平台 Z 高度、孔径、沉孔径与孔底 Z 或深度、孔中心坐标/孔距、圆角/倒角）；
   - **特别注意工程图孔深符号 `⤓` / `↧` 与沉孔符号 `⌴` 的区分**：例如 `3 × Ø3.30 ⤓ 10.10` / `M4-6H ⤓ 8` 中的 `10.10` 和 `8` 是**孔深（`depth`）**，**绝不是沉孔直径（`counterbore_diameter`）**！只有明确出现沉孔符号 `⌴` 或“沉孔 ØX”时才填写 `counterbore_diameter`，否则必须填 `null`。
8. 生成 5 段式工程提示词 + 结构化 JSON，对模糊或未标注尺寸明确标记来源与待确认警告。

## 文字与图纸冲突 6 级优先级（必须严格遵守）
1. `user_override`（最高）：用户明确下达的修改指令（如“总高改成 20mm”、“把 M4 孔改成 M6”），以用户修改值为准；
2. `user_confirmed`：用户已人工编辑确认的规格；
3. `drawing_annotation`：工程图上清晰标注的数值（含 PDF 矢量标注文本）；
4. `derived`：由已知明确尺寸精确推算出的值（如由总长和边距推算孔坐标）；
5. `user_vague`：用户的模糊口语描述（如“大概 85mm 长”），不得覆盖图纸明确标注的精确值（如 85.5mm）；
6. `visual_estimation`（最低）：图纸未标注、仅靠视觉比例估算的值，必须标记 `"source": "visual_estimation", "requires_confirmation": true` 并在 `warnings` 中提示用户确认。

## 严格输出格式
仅返回一个合法 JSON 对象（不要输出 JSON 以外的多余说明），结构如下：
{
  "spec_prompt": "5 段式中文工程建模提示词，依次包含【零件类型】【总体尺寸与基准】【分面/分段特征】【防干涉与倒角】【可调参数】，禁止使用 ## 或 ** 等 Markdown 符号，控制在 260~900 字，完整保留所有精确尺寸与坐标",
  "extracted_dims": {
    "unit": "mm",
    "projection": "first_angle | third_angle | unknown",
    "bounding_box": {
      "length": 85.0,
      "width": 43.0,
      "height": 15.5,
      "source": "drawing_annotation",
      "requires_confirmation": false
    },
    "datum": {
      "origin": "bottom_center",
      "up_axis": "Z"
    },
    "platform_heights": [
      {"z_mm": 5.0, "label": "中间连接平台", "source": "drawing_annotation"}
    ],
    "holes": [
      {
        "type": "counterbore | through | blind | countersink",
        "diameter": 3.4,
        "counterbore_diameter": 6.0,
        "depth": null,
        "bottom_z": 2.0,
        "count": 4,
        "positions": [[-36.5, 15.0], [36.5, 15.0], [-36.5, -7.5], [36.5, -7.5]],
        "source": "drawing_annotation",
        "requires_confirmation": false
      }
    ],
    "features": [
      {
        "feature_type": "bend | cylinder | cone | split_sleeve | ring_groove | spring",
        "part": "零件名",
        "radius": 4.0,
        "angle_deg": 90.0,
        "start_tangent_z": 64.0,
        "center_z": 64.0,
        "end_tangent_z": 68.0,
        "source": "drawing_annotation",
        "requires_confirmation": false
      }
    ],
    "uncertain_features": ["未明确标注的特征或视角遮挡区域"],
    "missing_dimensions": ["图纸缺失的关键尺寸名称"]
  },
  "warnings": ["对模糊标注、缺失尺寸或视觉估算值的中文提醒（若无则为空数组 []）"]
}
"""


def uploads_root() -> Path:
    root = TEXT_TO_CAD_DIR / "_uploads"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _image_to_rgb(img: Image.Image) -> Image.Image:
    """将任意模式图片安全转为白底 RGB，确保透明工程图线条清晰可读。"""
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        bg.alpha_composite(rgba)
        return bg.convert("RGB")
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def _resize_long_edge(img: Image.Image, max_edge: int) -> Image.Image:
    w, h = img.size
    longest = max(w, h)
    if longest <= max_edge or longest <= 0:
        return img
    scale = max_edge / float(longest)
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    return img.resize((new_w, new_h), Image.Resampling.LANCZOS)


def _save_normalized_image(
    img: Image.Image,
    *,
    filename: str,
    source_type: str,
    page_number: int | None = None,
    vector_text: str = "",
) -> dict[str, Any]:
    rgb = _image_to_rgb(img)
    hi = _resize_long_edge(rgb, HIGHRES_LONG_EDGE)
    thumb = _resize_long_edge(hi, THUMBNAIL_LONG_EDGE)

    image_id = f"img_{uuid.uuid4().hex[:16]}"
    item_dir = uploads_root() / image_id
    item_dir.mkdir(parents=True, exist_ok=True)

    hi_path = item_dir / "image.png"
    thumb_path = item_dir / "thumb.png"
    hi.save(hi_path, format="PNG", optimize=True)
    thumb_buf = io.BytesIO()
    thumb.save(thumb_buf, format="PNG", optimize=True)
    thumb_bytes = thumb_buf.getvalue()
    thumb_path.write_bytes(thumb_bytes)

    clean_vec = (vector_text or "").strip()[:3000]
    meta = {
        "image_id": image_id,
        "filename": filename,
        "width": hi.width,
        "height": hi.height,
        "size_bytes": hi_path.stat().st_size,
        "source_type": source_type,
        "page_number": page_number,
        "vector_text": clean_vec,
        "created_at": time.time(),
    }
    (item_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    b64_thumb = base64.b64encode(thumb_bytes).decode("ascii")
    return {
        "image_id": image_id,
        "filename": filename,
        "width": hi.width,
        "height": hi.height,
        "size_bytes": meta["size_bytes"],
        "source_type": source_type,
        "page_number": page_number,
        "vector_text_len": len(clean_vec),
        "thumbnail_data_url": f"data:image/png;base64,{b64_thumb}",
    }


def _import_pymupdf() -> Any:
    try:
        import pymupdf  # type: ignore[import-untyped]

        return pymupdf
    except ImportError:
        try:
            import fitz  # type: ignore[import-untyped]

            return fitz
        except ImportError as exc:
            raise ValueError("当前环境未安装 PDF 解析依赖 pymupdf，请改传 PNG/JPG/WebP 工程图图片") from exc


def normalize_uploaded_drawings_with_report(
    files: list[tuple[str, bytes]],
    *,
    existing_count: int = 0,
) -> dict[str, Any]:
    """校验并标准化上传的图片/PDF 文件（合计最多 4 张参考图），返回落盘列表与被截断/跳过的页码报告。"""
    if not files:
        raise ValueError("请至少选择一张工程图或一份 PDF 文件")
    remaining = MAX_DRAWING_IMAGES - max(0, int(existing_count))
    if remaining <= 0:
        raise ValueError(f"单次最多上传 {MAX_DRAWING_IMAGES} 张工程图，请先移除部分参考图")

    items: list[dict[str, Any]] = []
    skipped_pages: list[dict[str, Any]] = []
    skipped_files: list[str] = []

    for raw_name, data in files:
        filename = Path(raw_name or "drawing.png").name[:120] or "drawing.png"
        if len(items) >= remaining:
            skipped_files.append(filename)
            continue
        if not data:
            raise ValueError(f"文件「{filename}」内容为空")
        if len(data) > MAX_UPLOAD_FILE_BYTES:
            raise ValueError(f"文件「{filename}」超过 15 MB 上限，请压缩或裁剪后重试")

        ext = Path(filename).suffix.lower()
        is_pdf = ext == ".pdf" or data[:5] == b"%PDF-"
        if is_pdf:
            pymupdf = _import_pymupdf()
            try:
                doc = pymupdf.open(stream=data, filetype="pdf")
            except Exception as exc:
                raise ValueError(f"PDF 文件「{filename}」解析失败或已损坏：{exc}") from exc
            try:
                total_pages = len(doc)
                if total_pages == 0:
                    raise ValueError(f"PDF 文件「{filename}」不包含有效页面")
                max_pages = min(total_pages, remaining - len(items), MAX_PDF_PAGES)
                included_pages: list[int] = []
                for page_idx in range(max_pages):
                    page = doc.load_page(page_idx)
                    vec_text = ""
                    try:
                        vec_text = str(page.get_text("text") or "").strip()
                    except Exception:
                        vec_text = ""
                    rect = page.rect
                    base_w = max(1.0, float(rect.width))
                    base_h = max(1.0, float(rect.height))
                    target_zoom = 200.0 / 72.0
                    # 严格按长边和总像素峰值双重限幅（无 0.5 下限），并在渲染前校核取整后的像素尺寸
                    max_edge_zoom = HIGHRES_LONG_EDGE / max(base_w, base_h)
                    max_area_zoom = (MAX_PDF_RENDER_PIXELS / (base_w * base_h)) ** 0.5
                    zoom = min(target_zoom, max_edge_zoom, max_area_zoom)
                    zoom = max(1.0 / max(base_w, base_h), zoom)
                    if int(round(base_w * zoom)) > HIGHRES_LONG_EDGE or int(round(base_h * zoom)) > HIGHRES_LONG_EDGE:
                        zoom = (HIGHRES_LONG_EDGE - 1) / max(base_w, base_h)
                    mat = pymupdf.Matrix(zoom, zoom)
                    pix = page.get_pixmap(matrix=mat, alpha=False)
                    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                    page_num = page_idx + 1
                    included_pages.append(page_num)
                    page_label = f"{Path(filename).stem}_p{page_num}.png"
                    items.append(
                        _save_normalized_image(
                            img,
                            filename=page_label,
                            source_type="pdf_page",
                            page_number=page_num,
                            vector_text=vec_text,
                        )
                    )
                if total_pages > max_pages:
                    skipped_pages.append(
                        {
                            "filename": filename,
                            "total_pages": total_pages,
                            "included_pages": included_pages,
                            "skipped_pages": list(range(max_pages + 1, total_pages + 1)),
                            "reason": f"超出单次最多 {MAX_DRAWING_IMAGES} 张工程图上限，已截取前 {max_pages} 页",
                        }
                    )
            finally:
                doc.close()
        else:
            if ext and ext not in _ALLOWED_IMAGE_EXTS:
                raise ValueError(f"不支持的文件格式「{filename}」（仅支持 PNG / JPG / WebP / PDF）")
            try:
                with Image.open(io.BytesIO(data)) as img:
                    img.load()
                    items.append(
                        _save_normalized_image(
                            img,
                            filename=filename,
                            source_type="image",
                        )
                    )
            except Exception as exc:
                raise ValueError(f"图片文件「{filename}」无法读取或已损坏：{exc}") from exc

    if not items:
        raise ValueError("未能解析出任何有效工程图，请检查文件格式")
    return {
        "images": items,
        "count": len(items),
        "skipped_pages": skipped_pages,
        "skipped_files": skipped_files,
    }


def normalize_uploaded_drawings(
    files: list[tuple[str, bytes]],
    *,
    existing_count: int = 0,
) -> list[dict[str, Any]]:
    """兼容接口：返回标准化落盘后的参考图元数据列表。"""
    return normalize_uploaded_drawings_with_report(files, existing_count=existing_count)["images"]


def load_uploaded_drawings(image_ids: list[str]) -> list[dict[str, Any]]:
    """根据 image_id 列表安全加载已落盘的参考图路径与元数据。"""
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    root = uploads_root()
    for raw_id in image_ids:
        iid = str(raw_id or "").strip()
        if not iid or iid in seen:
            continue
        if not _UPLOAD_ID_RE.match(iid):
            raise ValueError(f"非法的参考图 ID：{iid!r}")
        item_dir = root / iid
        img_path = item_dir / "image.png"
        meta_path = item_dir / "meta.json"
        if not img_path.is_file():
            raise FileNotFoundError(f"参考图不存在或已过期：{iid}")
        meta: dict[str, Any] = {}
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        meta["image_id"] = iid
        meta["path"] = img_path
        meta["thumb_path"] = item_dir / "thumb.png"
        records.append(meta)
        seen.add(iid)
        if len(records) >= MAX_DRAWING_IMAGES:
            break
    return records


def cleanup_expired_uploads(max_age_hours: int = 24) -> int:
    """清理超过 TTL 的临时上传图纸目录。"""
    root = TEXT_TO_CAD_DIR / "_uploads"
    if not root.is_dir():
        return 0
    cutoff = time.time() - max(1, int(max_age_hours)) * 3600
    removed = 0
    for child in root.iterdir():
        if not child.is_dir():
            continue
        try:
            mtime = (child / "meta.json").stat().st_mtime if (child / "meta.json").is_file() else child.stat().st_mtime
            if mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed


def get_drawing_vlm_chain() -> list[dict[str, Any]]:
    """返回多模态识图模型的优先回退链（复用项目现有 VLM / DashScope / Gemini 配置）。"""
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    toggle = (os.getenv("T2C_DRAWING_VISION") or "").strip().lower()
    if toggle in ("0", "false", "off", "no"):
        return []

    explicit_model = (os.getenv("DRAWING_VLM_MODEL") or "").strip()
    candidates: list[dict[str, Any]] = []

    def _add(model: str, api_key: str | None, base_url: str, timeout: float = 45.0) -> None:
        m = (model or "").strip()
        if not m or not (api_key and api_key.strip()):
            return
        if any(c["model"] == m and c["base_url"] == base_url for c in candidates):
            return
        candidates.append(
            {
                "model": m,
                "api_key": api_key.strip(),
                "base_url": base_url.strip(),
                "timeout": timeout,
            }
        )

    vlm_key = os.getenv("VLM_API_KEY")
    dash_key = os.getenv("DASHSCOPE_API_KEY")
    gem_key = os.getenv("GEMINI_API_KEY")
    gem_url = os.getenv("GEMINI_BASE_URL") or _GEMINI_DEFAULT_BASE_URL
    disable_gemini_cn = (os.getenv("DISABLE_GEMINI_ON_CN") or "").strip().lower() in ("1", "true", "yes", "on")
    if disable_gemini_cn and gem_url.rstrip("/") == _GEMINI_DEFAULT_BASE_URL.rstrip("/"):
        gem_key = None

    if vlm_key and vlm_key.strip():
        vlm_url = os.getenv("VLM_BASE_URL") or _DASHSCOPE_DEFAULT_BASE_URL
        if explicit_model:
            _add(explicit_model, vlm_key, vlm_url, timeout=55.0)
        _add(os.getenv("VLM_MODEL") or "qwen-vl-max", vlm_key, vlm_url, timeout=55.0)

    if dash_key and dash_key.strip():
        dash_url = os.getenv("DASHSCOPE_BASE_URL") or _DASHSCOPE_DEFAULT_BASE_URL
        if explicit_model:
            _add(explicit_model, dash_key, dash_url, timeout=55.0)
        _add(os.getenv("VLM_MODEL") or "qwen-vl-max", dash_key, dash_url, timeout=55.0)
        _add("qwen2.5-vl-72b-instruct", dash_key, dash_url, timeout=55.0)

    if gem_key and gem_key.strip():
        if explicit_model:
            _add(explicit_model, gem_key, gem_url, timeout=55.0)
        # 实测 gemini-3.5-flash-lite 多模态响应快且稳，优先使用，失败自动回退 gemini-4-hydrogen
        _add("gemini-3.5-flash-lite", gem_key, gem_url, timeout=45.0)
        _add("gemini-4-hydrogen", gem_key, gem_url, timeout=60.0)

    return candidates


def _encode_image_for_vlm(path: Path, max_edge: int = VLM_IMAGE_LONG_EDGE) -> str:
    with Image.open(path) as img:
        rgb = _image_to_rgb(img)
        resized = _resize_long_edge(rgb, max_edge)
        buf = io.BytesIO()
        resized.save(buf, format="PNG", optimize=True)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def compute_spec_fingerprint(image_ids: list[str], user_text: str = "") -> str:
    payload = "|".join(sorted(str(x).strip() for x in image_ids if str(x).strip())) + "||" + (user_text or "").strip()
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _clean_spec_prompt(text: str) -> str:
    lines: list[str] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line in ("---", "***", "___"):
            continue
        line = re.sub(r"^#{1,6}\s*", "", line)
        line = re.sub(r"\*\*(.*?)\*\*", r"\1", line)
        line = re.sub(r"__(.*?)__", r"\1", line)
        line = line.replace("`", "")
        lines.append(line)
    return "\n".join(lines).strip()


def extract_spec_from_drawings(
    image_records: list[dict[str, Any]],
    *,
    user_text: str = "",
    has_existing_model: bool = False,
    current_title: str | None = None,
) -> dict[str, Any]:
    """调用多模态 VLM 精读上传的工程图并融合用户文字，返回 {spec_prompt, extracted_dims, warnings, model, spec_fingerprint}。"""
    if not image_records:
        raise ValueError("未提供有效的工程图参考文件")

    chain = get_drawing_vlm_chain()
    if not chain:
        raise RuntimeError(
            "未配置多模态视觉模型（需配置 VLM_API_KEY / DASHSCOPE_API_KEY / GEMINI_API_KEY），无法识别工程图"
        )

    clean_user = (user_text or "").strip()
    text_parts: list[str] = []
    if has_existing_model:
        text_parts.append(f"当前已有模型「{current_title or '现有零件'}」，用户上传工程图用于局部修改或重绘。")
    if clean_user:
        text_parts.append(f"用户补充文字说明：\n{clean_user}")
    else:
        text_parts.append("用户未输入文字，请完全依据工程图生成精确建模规格。")

    vector_notes: list[str] = []
    for idx, rec in enumerate(image_records, start=1):
        vt = str(rec.get("vector_text") or "").strip()
        if vt:
            vector_notes.append(f"【图 {idx}（{rec.get('filename', '')}）PDF 矢量原文标注】\n{vt[:1800]}")
    if vector_notes:
        text_parts.append("\n\n".join(vector_notes))

    text_parts.append(f"共上传 {len(image_records)} 张工程图，请严格按 JSON 结构输出完整建模规格。")

    content_blocks: list[dict[str, Any]] = [{"type": "text", "text": "\n\n".join(text_parts)}]
    for rec in image_records[:MAX_DRAWING_IMAGES]:
        img_path = Path(rec["path"])
        b64 = _encode_image_for_vlm(img_path, max_edge=VLM_IMAGE_LONG_EDGE)
        content_blocks.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})

    last_err: Exception | None = None
    for cfg in chain:
        try:
            client = OpenAI(
                api_key=cfg["api_key"],
                base_url=cfg["base_url"],
                timeout=float(cfg.get("timeout") or 45.0),
                max_retries=0,
            )
            resp = client.chat.completions.create(
                model=cfg["model"],
                temperature=0.1,
                messages=[
                    {"role": "system", "content": _DRAWING_EXTRACTION_SYSTEM_PROMPT},
                    {"role": "user", "content": content_blocks},
                ],
            )
            choices = getattr(resp, "choices", None) or []
            if not choices or getattr(choices[0], "message", None) is None:
                raise RuntimeError(f"识图模型 {cfg['model']} 返回了空响应（choices 为空）")
            raw = (choices[0].message.content or "").strip()
            match = re.search(r"\{.*\}", raw, flags=re.DOTALL)
            parsed = json.loads(match.group(0) if match else raw)
            spec_prompt = _clean_spec_prompt(str(parsed.get("spec_prompt") or ""))
            extracted_dims = parsed.get("extracted_dims") if isinstance(parsed.get("extracted_dims"), dict) else {}
            warnings = [str(w).strip() for w in (parsed.get("warnings") or []) if str(w).strip()]
            if not spec_prompt:
                raise RuntimeError("识图模型返回了空的工程规格文本")
            image_ids = [str(r.get("image_id") or "") for r in image_records]
            return {
                "spec_prompt": spec_prompt,
                "extracted_dims": extracted_dims,
                "warnings": warnings[:10],
                "model": cfg["model"],
                "spec_fingerprint": compute_spec_fingerprint(image_ids, clean_user),
            }
        except Exception as exc:  # noqa: BLE001 - 自动回退下一候选视觉模型
            last_err = exc
            logger.warning("工程图识图模型 %s 调用失败，尝试回退下一模型：%s", cfg["model"], exc)
            continue

    raise RuntimeError(f"工程图多模态识别失败（已尝试 {len(chain)} 个视觉模型）：{last_err}")


def _is_high_confidence(entry: Any) -> bool:
    """仅当明确标注了高置信度来源且非待确认项时才启用硬性核验；缺失 source 默认视为待确认。"""
    if not isinstance(entry, dict):
        return False
    if entry.get("requires_confirmation") is True:
        return False
    src = str(entry.get("source") or "").strip().lower()
    return src in _HIGH_CONFIDENCE_SOURCES


def reconcile_extracted_dims_with_text(
    base_dims: dict[str, Any] | None,
    followup_text: str,
) -> dict[str, Any] | None:
    """将用户后续文字修改指令同步到已有结构化规格中，防止旧尺寸与新需求冲突。

    规则：
    - 识别明确的长/宽/高/厚/外包三元组修改（如“总高改为 14mm”、“改为 60×30×14mm”），直接更新对应字段并标记 `user_override`；
    - 若文本包含非数值式大幅改动（如“删除孔”、“改大”、“重画”、“去掉沉孔”），将受影响字段降级为待确认，避免过期约束误拦截正确模型。
    """
    if not isinstance(base_dims, dict) or not base_dims:
        return None
    text = (followup_text or "").strip()
    if not text:
        return json.loads(json.dumps(base_dims))

    dims: dict[str, Any] = json.loads(json.dumps(base_dims))
    bbox = dims.get("bounding_box") if isinstance(dims.get("bounding_box"), dict) else {}
    bbox_updated = False

    # 1. 匹配外包三元组覆盖（如 “外包改为 60×30×14mm” / “尺寸改成 60x30x14”）
    triplet = re.search(
        r"(?:改为|改成|调整为|变为|设为|尺寸[为是:]?)\s*(\d+(?:\.\d+)?)\s*[×xX*]\s*(\d+(?:\.\d+)?)\s*[×xX*]\s*(\d+(?:\.\d+)?)",
        text,
    )
    if triplet:
        bbox["length"] = float(triplet.group(1))
        bbox["width"] = float(triplet.group(2))
        bbox["height"] = float(triplet.group(3))
        bbox["source"] = "user_override"
        bbox["requires_confirmation"] = False
        bbox_updated = True
    else:
        axis_patterns = (
            ("height", r"(?:总高|高度|总厚|厚度|Z向高|Z高度)[^0-9\n]{0,8}?(?:改为|改成|调整为|变成|变为|设为|增加到|增大到|加高到|减小到|降到|到|为)\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?"),
            ("length", r"(?:总长|长度|X向长|X长度)[^0-9\n]{0,8}?(?:改为|改成|调整为|变成|变为|设为|增加到|增大到|拉长到|减小到|缩短到|到|为)\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?"),
            ("width", r"(?:总宽|宽度|Y向宽|Y宽度)[^0-9\n]{0,8}?(?:改为|改成|调整为|变成|变为|设为|增加到|增大到|加宽到|减小到|窄到|到|为)\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?"),
        )
        for field, pat in axis_patterns:
            m = re.search(pat, text, flags=re.IGNORECASE)
            if m:
                bbox[field] = float(m.group(1))
                bbox["source"] = "user_override"
                bbox["requires_confirmation"] = False
                bbox_updated = True

    if bbox_updated:
        dims["bounding_box"] = bbox
    elif re.search(r"(?:重画|重新设计|缩放|放大|缩小|加厚|减薄|加高|降低|拉长|缩短|加宽)", text):
        if isinstance(dims.get("bounding_box"), dict):
            dims["bounding_box"]["requires_confirmation"] = True

    # 2. 若用户对孔/沉孔/平台发出修改指令，降级旧的孔/平台约束避免用旧图硬拦新修改
    if re.search(r"(?:孔|沉孔|盲孔|通孔|螺纹)[^。\n]{0,12}(?:改|增|加|减|删|去掉|取消|调整|移动|挪)", text) or re.search(
        r"(?:删|去掉|取消|改|调整|增加|减少)[^。\n]{0,10}(?:孔|沉孔|盲孔|通孔)", text
    ):
        for h in dims.get("holes") or []:
            if isinstance(h, dict):
                h["requires_confirmation"] = True

    if re.search(r"(?:平台|台阶|凹槽|槽深)[^。\n]{0,12}(?:改|增|加|减|删|去掉|调整)", text) or re.search(
        r"(?:改|调整|加高|降低)[^。\n]{0,10}(?:平台|台阶)", text
    ):
        for p in dims.get("platform_heights") or []:
            if isinstance(p, dict):
                p["requires_confirmation"] = True

    return dims


def format_extracted_dims_for_prompt(extracted_dims: dict[str, Any] | None) -> str:
    """将结构化图纸规格压缩为简洁硬约束清单，供代码生成与自动修复阶段共享，防止关键数值在改写中丢失。"""
    if not isinstance(extracted_dims, dict) or not extracted_dims:
        return ""
    lines: list[str] = ["## 工程图结构化几何硬约束（不可静默更改高置信度数值）"]
    bbox = extracted_dims.get("bounding_box")
    if isinstance(bbox, dict):
        l_val = bbox.get("length")
        w_val = bbox.get("width")
        h_val = bbox.get("height")
        if any(v is not None for v in (l_val, w_val, h_val)):
            tag = "明确标注" if _is_high_confidence(bbox) else "视觉估算"
            lines.append(f"- 外包尺寸 ({tag})：长 {l_val} × 宽 {w_val} × 高 {h_val} mm")

    datum = extracted_dims.get("datum")
    if isinstance(datum, dict) and datum:
        lines.append(f"- 基准坐标系：原点={datum.get('origin', 'bottom_center')}，高度轴={datum.get('up_axis', 'Z')}")

    platforms = extracted_dims.get("platform_heights") or []
    if isinstance(platforms, list) and platforms:
        p_desc: list[str] = []
        for item in platforms[:10]:
            if isinstance(item, dict) and item.get("z_mm") is not None:
                lbl = str(item.get("label") or "").strip()
                p_desc.append(f"Z={item['z_mm']}mm({lbl})" if lbl else f"Z={item['z_mm']}mm")
            elif isinstance(item, (int, float)):
                p_desc.append(f"Z={item}mm")
        if p_desc:
            lines.append(f"- 关键平台高度：{'；'.join(p_desc)}")

    holes = extracted_dims.get("holes") or []
    if isinstance(holes, list) and holes:
        for h in holes[:10]:
            if not isinstance(h, dict):
                continue
            dia = h.get("diameter")
            if dia is None:
                continue
            cnt = h.get("count") or (len(h.get("positions") or []) or 1)
            htype = h.get("type") or "hole"
            parts = [f"{cnt}× Ø{dia}mm ({htype})"]
            if h.get("counterbore_diameter"):
                parts.append(f"沉孔 Ø{h['counterbore_diameter']}mm")
            if h.get("bottom_z") is not None:
                parts.append(f"沉孔/孔底 Z={h['bottom_z']}mm")
            elif h.get("depth") is not None:
                parts.append(f"深 {h['depth']}mm")
            if h.get("positions"):
                parts.append(f"坐标 {h['positions'][:8]}")
            tag = "明确标注" if _is_high_confidence(h) else "估算"
            lines.append(f"- 孔特征 [{tag}]：{'，'.join(parts)}")

    missing = [str(x).strip() for x in (extracted_dims.get("missing_dimensions") or []) if str(x).strip()]
    if missing:
        lines.append(f"- 图纸未标注（可按比例合理参数化）：{'、'.join(missing[:6])}")

    return "\n".join(lines) if len(lines) > 1 else ""


def build_unified_feature_view(extracted_dims: dict[str, Any] | None) -> list[dict[str, Any]]:
    """在现有 extracted_dims 上生成轻量级统一特征视图（向后兼容旧版会话 JSON，不修改原字典）。

    为外包体、孔组、平台台阶、零件级几何特征及装配体分配稳定的 ``feature_id``、``operation``（add/cut）与 ``source``。
    """
    if not isinstance(extracted_dims, dict) or not extracted_dims:
        return []

    view: list[dict[str, Any]] = []
    bbox = extracted_dims.get("bounding_box")
    if isinstance(bbox, dict):
        view.append(
            {
                "feature_id": str(bbox.get("feature_id") or "bbox_main"),
                "feature_type": "bounding_box",
                "operation": str(bbox.get("operation") or "add"),
                "source": str(bbox.get("source") or "unknown"),
                "high_confidence": _is_high_confidence(bbox),
                "spec": bbox,
            }
        )

    for idx, h in enumerate(extracted_dims.get("holes") or [], start=1):
        if not isinstance(h, dict):
            continue
        htype = str(h.get("type") or "hole").strip().lower() or "hole"
        view.append(
            {
                "feature_id": str(h.get("feature_id") or f"hole_{idx}"),
                "feature_type": htype,
                "operation": str(h.get("operation") or "cut"),
                "source": str(h.get("source") or "unknown"),
                "high_confidence": _is_high_confidence(h),
                "spec": h,
            }
        )

    for idx, item in enumerate(extracted_dims.get("platform_heights") or [], start=1):
        if not isinstance(item, dict) or item.get("z_mm") is None:
            continue
        view.append(
            {
                "feature_id": str(item.get("feature_id") or f"platform_{idx}"),
                "feature_type": "platform",
                "operation": str(item.get("operation") or "add"),
                "source": str(item.get("source") or "unknown"),
                "high_confidence": _is_high_confidence(item),
                "spec": item,
            }
        )

    _cut_feature_types = {"ring_groove", "groove", "slot", "pocket", "hole", "keyway", "cutout"}
    for idx, feat in enumerate(extracted_dims.get("features") or [], start=1):
        if not isinstance(feat, dict):
            continue
        ftype = str(feat.get("feature_type") or "").strip().lower()
        if not ftype:
            continue
        default_op = "cut" if ftype in _cut_feature_types else "add"
        view.append(
            {
                "feature_id": str(feat.get("feature_id") or f"feature_{ftype}_{idx}"),
                "feature_type": ftype,
                "operation": str(feat.get("operation") or default_op),
                "source": str(feat.get("source") or "unknown"),
                "high_confidence": _is_high_confidence(feat),
                "spec": feat,
            }
        )

    target_parts = extracted_dims.get("parts")
    if isinstance(target_parts, list) and len(target_parts) >= 2:
        view.append(
            {
                "feature_id": "assembly_parts",
                "feature_type": "assembly",
                "operation": "add",
                "source": "drawing_annotation",
                "high_confidence": True,
                "spec": {"count": len(target_parts)},
            }
        )

    return view


def _match_points_one_to_one(
    target_pts: list[tuple[float, float]],
    measured_pts: list[tuple[float, float]],
    *,
    tol: float = 1.2,
) -> dict[str, Any]:
    """基于匈牙利算法（最小权二分匹配）对目标孔位与实测孔位执行严格一对一最小偏差分配。

    特性：
    - 每个实测孔至多被一个目标孔消费（彻底杜绝两个不同目标孔同时命中同一个实测孔的假通过）；
    - 在最大化 tol 容差内匹配数量的前提下，最小化总欧氏位置偏差。
    """
    n = len(target_pts)
    m = len(measured_pts)
    if n == 0:
        return {
            "matched_pairs": [],
            "unmatched_targets": [],
            "total_deviation_mm": 0.0,
            "max_deviation_mm": 0.0,
            "unmatched_min_dist_mm": 0.0,
        }

    unmatched_cost = 1e6
    cols = m + n
    cost: list[list[float]] = []
    for tx, ty in target_pts:
        row: list[float] = []
        for mx, my in measured_pts:
            dist = math.hypot(mx - tx, my - ty)
            row.append(dist if dist <= tol else unmatched_cost * 2.0 + dist)
        row.extend([unmatched_cost] * n)
        cost.append(row)

    u = [0.0] * (n + 1)
    v = [0.0] * (cols + 1)
    p = [0] * (cols + 1)
    way = [0] * (cols + 1)

    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [float("inf")] * (cols + 1)
        used = [False] * (cols + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = float("inf")
            j1 = 0
            row_cost = cost[i0 - 1]
            for j in range(1, cols + 1):
                if not used[j]:
                    cur = row_cost[j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(cols + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break

    assignment: dict[int, int] = {}
    for j in range(1, cols + 1):
        if p[j] > 0:
            assignment[p[j] - 1] = j - 1

    matched_pairs: list[tuple[int, int, float]] = []
    unmatched_targets: list[int] = []
    for i in range(n):
        col = assignment.get(i, m)
        if col < m and cost[i][col] <= tol + 1e-9:
            matched_pairs.append((i, col, round(cost[i][col], 4)))
        else:
            unmatched_targets.append(i)

    total_dev = sum(d for _, _, d in matched_pairs)
    max_dev = max((d for _, _, d in matched_pairs), default=0.0)
    matched_measured_indices = {m_idx for _, m_idx, _ in matched_pairs}
    unmatched_measured_pts = [
        pt for j, pt in enumerate(measured_pts) if j not in matched_measured_indices
    ]
    dist_ref_pts = unmatched_measured_pts if unmatched_measured_pts else measured_pts
    unmatched_dists: list[float] = []
    if unmatched_targets and dist_ref_pts:
        for ti in unmatched_targets:
            tx, ty = target_pts[ti]
            unmatched_dists.append(min(math.hypot(mx - tx, my - ty) for mx, my in dist_ref_pts))
    unmatched_max = max(unmatched_dists) if unmatched_dists else 0.0

    return {
        "matched_pairs": matched_pairs,
        "unmatched_targets": unmatched_targets,
        "total_deviation_mm": round(total_dev, 4),
        "max_deviation_mm": round(max_dev, 4),
        "unmatched_min_dist_mm": round(unmatched_max, 4),
    }


def verify_metrics_against_spec_detailed(
    metrics: dict[str, Any],
    extracted_dims: dict[str, Any] | None,
) -> dict[str, Any]:
    """用 OCCT 实测几何指标对图纸高置信度目标做确定性核验，返回 passed/issues/unverified 及统一特征视图与结构化诊断。"""
    passed: list[str] = []
    issues: list[str] = []
    unverified: list[str] = []
    unified_features = build_unified_feature_view(extracted_dims)
    diagnostics: list[dict[str, Any]] = []

    def _add_diag(
        *,
        feature_id: str,
        feature_type: str,
        operation: str,
        status: str,
        target: Any,
        measured: Any,
        delta: float | None,
        reason: str,
    ) -> None:
        diagnostics.append(
            {
                "feature_id": feature_id,
                "feature_type": feature_type,
                "operation": operation,
                "status": status,
                "target": target,
                "measured": measured,
                "delta": round(float(delta), 4) if delta is not None else None,
                "reason": reason,
            }
        )

    if not isinstance(extracted_dims, dict) or not extracted_dims:
        return {
            "passed": passed,
            "issues": issues,
            "unverified": unverified,
            "features": unified_features,
            "diagnostics": diagnostics,
        }

    measured_bbox = metrics.get("bbox_mm") or {}
    datum = extracted_dims.get("datum") or {}
    up_axis = str(datum.get("up_axis") or "Z").upper()
    audit = metrics.get("geometry_audit") or {}
    coverage = audit.get("audit_coverage") if isinstance(audit.get("audit_coverage"), dict) else {}
    faces_truncated = bool(coverage.get("faces_truncated"))
    hole_centers_truncated = bool(coverage.get("hole_centers_truncated"))
    cylinders_truncated = bool(coverage.get("cylinders_truncated"))
    z_layers_truncated = bool(coverage.get("z_layers_truncated"))
    torus_truncated = bool(coverage.get("torus_truncated"))
    cones_truncated = bool(coverage.get("cones_truncated"))

    # 1. 外包尺寸（支持三向完整核验、单轴高度独立核验、以及显式 tolerance_mm）
    target_bbox = extracted_dims.get("bounding_box")
    if isinstance(target_bbox, dict):
        bbox_fid = str(target_bbox.get("feature_id") or "bbox_main")
        if not _is_high_confidence(target_bbox):
            msg = "外包尺寸未标记高置信度来源（待确认），未执行硬性拦截"
            unverified.append(msg)
            _add_diag(
                feature_id=bbox_fid,
                feature_type="bounding_box",
                operation="add",
                status="unverified",
                target=target_bbox,
                measured=measured_bbox,
                delta=None,
                reason=msg,
            )
        else:
            explicit_tol: float | None = None
            if target_bbox.get("tolerance_mm") is not None:
                try:
                    explicit_tol = max(0.05, float(target_bbox["tolerance_mm"]))
                except (TypeError, ValueError):
                    explicit_tol = None

            def _tol_for(val: float) -> float:
                if explicit_tol is not None:
                    return explicit_tol
                return max(0.8, 0.02 * abs(val))

            try:
                t_l = float(target_bbox["length"]) if target_bbox.get("length") is not None else None
                t_w = float(target_bbox["width"]) if target_bbox.get("width") is not None else None
                t_h = float(target_bbox["height"]) if target_bbox.get("height") is not None else None
                m_x = float(measured_bbox["x"]) if measured_bbox.get("x") is not None else None
                m_y = float(measured_bbox["y"]) if measured_bbox.get("y") is not None else None
                m_z = float(measured_bbox["z"]) if measured_bbox.get("z") is not None else None

                if None not in (t_l, t_w, t_h, m_x, m_y, m_z) and t_l > 0 and t_w > 0 and t_h > 0:
                    t_sorted = sorted([t_l, t_w, t_h])
                    m_sorted = sorted([m_x, m_y, m_z])
                    diffs = [abs(a - b) for a, b in zip(t_sorted, m_sorted)]
                    tols = [_tol_for(t) for t in t_sorted]
                    max_diff = max(diffs)
                    if any(d > tol for d, tol in zip(diffs, tols)):
                        msg = (
                            f"外包尺寸与图纸标注不符：要求 {t_l:g}×{t_w:g}×{t_h:g} mm，"
                            f"OCCT 实测为 {m_x:g}×{m_y:g}×{m_z:g} mm，请按目标外包尺寸修正。"
                        )
                        issues.append(msg)
                        _add_diag(
                            feature_id=bbox_fid,
                            feature_type="bounding_box",
                            operation="add",
                            status="fail",
                            target={"length": t_l, "width": t_w, "height": t_h},
                            measured={"x": m_x, "y": m_y, "z": m_z},
                            delta=max_diff,
                            reason=msg,
                        )
                    elif up_axis == "Z" and abs(m_z - t_h) > _tol_for(t_h):
                        z_diff = abs(m_z - t_h)
                        msg = (
                            f"零件 Z 向总高度与要求不符：目标高度 {t_h:g} mm，实测 Z={m_z:g} mm，请核对摆放方向或拉伸高度。"
                        )
                        issues.append(msg)
                        _add_diag(
                            feature_id=f"{bbox_fid}_z",
                            feature_type="bounding_box",
                            operation="add",
                            status="fail",
                            target=t_h,
                            measured=m_z,
                            delta=z_diff,
                            reason=msg,
                        )
                    else:
                        msg = f"外包尺寸符合（实测 {m_x:g}×{m_y:g}×{m_z:g} mm）"
                        passed.append(msg)
                        _add_diag(
                            feature_id=bbox_fid,
                            feature_type="bounding_box",
                            operation="add",
                            status="pass",
                            target={"length": t_l, "width": t_w, "height": t_h},
                            measured={"x": m_x, "y": m_y, "z": m_z},
                            delta=max_diff,
                            reason=msg,
                        )
                elif t_h is not None and t_h > 0 and up_axis == "Z" and m_z is not None:
                    z_diff = abs(m_z - t_h)
                    if z_diff > _tol_for(t_h):
                        msg = f"零件 Z 向总高度与要求不符：目标高度 {t_h:g} mm，实测 Z={m_z:g} mm，请修正高度。"
                        issues.append(msg)
                        _add_diag(
                            feature_id=f"{bbox_fid}_z",
                            feature_type="bounding_box",
                            operation="add",
                            status="fail",
                            target=t_h,
                            measured=m_z,
                            delta=z_diff,
                            reason=msg,
                        )
                    else:
                        msg = f"Z 向高度符合（实测 {m_z:g} mm）"
                        passed.append(msg)
                        _add_diag(
                            feature_id=f"{bbox_fid}_z",
                            feature_type="bounding_box",
                            operation="add",
                            status="pass",
                            target=t_h,
                            measured=m_z,
                            delta=z_diff,
                            reason=msg,
                        )
                else:
                    msg = "外包尺寸缺少完整三向目标或实测数据，未核验"
                    unverified.append(msg)
                    _add_diag(
                        feature_id=bbox_fid,
                        feature_type="bounding_box",
                        operation="add",
                        status="unverified",
                        target=target_bbox,
                        measured=measured_bbox,
                        delta=None,
                        reason=msg,
                    )
            except (TypeError, ValueError):
                msg = "外包尺寸数值格式异常，未核验"
                unverified.append(msg)
                _add_diag(
                    feature_id=bbox_fid,
                    feature_type="bounding_box",
                    operation="add",
                    status="unverified",
                    target=target_bbox,
                    measured=measured_bbox,
                    delta=None,
                    reason=msg,
                )

    # 2. 孔特征核验（严格过滤外轴/凸柱 + 逐孔一对一最小偏差匹配 + 覆盖率截断降级为 unverified）
    hole_summary = audit.get("hole_summary") or []
    target_holes = extracted_dims.get("holes") or []
    if isinstance(target_holes, list) and target_holes:
        if not isinstance(hole_summary, list):
            unverified.append("缺少 OCCT 孔特征实测表，未核验孔数量与孔深")
        else:
            # 构造可消费的实测内孔池（过滤外轴/凸柱 is_internal==False；每个实测孔与中心点至多被匹配一次）
            pool: list[dict[str, Any]] = []
            for m in hole_summary:
                if not isinstance(m, dict):
                    continue
                if m.get("is_internal") is False:
                    continue
                try:
                    d_mm = float(m.get("diameter_mm") or 0.0)
                    cnt = int(m.get("count") or 0)
                except (TypeError, ValueError):
                    continue
                if d_mm > 0 and cnt > 0:
                    z_rng = m.get("z_range")
                    z_span: float | None = None
                    z_bounds: tuple[float, float] | None = None
                    if isinstance(z_rng, (list, tuple)) and len(z_rng) == 2:
                        try:
                            zb0, zb1 = float(z_rng[0]), float(z_rng[1])
                            z_bounds = (zb0, zb1)
                            z_span = abs(zb1 - zb0)
                        except (TypeError, ValueError):
                            z_span = None
                    raw_centers = m.get("centers_xy") if isinstance(m.get("centers_xy"), list) else []
                    avail_centers: list[tuple[float, float]] = []
                    for cxy in raw_centers:
                        if isinstance(cxy, (list, tuple)) and len(cxy) == 2:
                            try:
                                avail_centers.append((float(cxy[0]), float(cxy[1])))
                            except (TypeError, ValueError):
                                continue
                    pool.append(
                        {
                            "diameter_mm": d_mm,
                            "remaining": cnt,
                            "z_span": z_span,
                            "z_bounds": z_bounds,
                            "available_centers": avail_centers,
                            "centers_truncated": bool(m.get("centers_truncated")),
                        }
                    )

            # 补充水平轴内孔（如沿 X/Y 贯穿的气缸主孔、侧面气口孔），严格排除外轴/外拱（is_internal==False）
            cyls_all_for_holes = audit.get("cylinders_summary") or []
            horiz_dedup: list[dict[str, Any]] = []
            for c in cyls_all_for_holes:
                if not isinstance(c, dict):
                    continue
                if c.get("is_internal") is False:
                    continue
                ax = c.get("axis")
                ctr = c.get("center")
                if not (isinstance(ax, list) and len(ax) == 3 and isinstance(ctr, list) and len(ctr) == 3):
                    continue
                if abs(float(ax[2])) >= 0.2:
                    continue
                try:
                    d_mm = float(c.get("diameter_mm") or 0.0)
                    span_mm = float(c.get("span_mm") or 0.0)
                    area_mm2 = float(c.get("area_mm2") or 0.0)
                except (TypeError, ValueError):
                    continue
                if d_mm <= 0.5 or span_mm < 1.0:
                    continue
                # 过滤掉 90° 倒角圆角面（面积远小于完整圆柱），仅保留半圆以上有效水平孔
                full_area = 3.14159265 * d_mm * span_mm
                if area_mm2 < 0.35 * full_area:
                    continue
                # 按 (直径, 垂直于轴线的二维中心) 去重，防止一个完整水平孔被拆成上下两半重复计数
                is_x = abs(float(ax[0])) >= abs(float(ax[1]))
                p_u = float(ctr[1]) if is_x else float(ctr[0])
                p_v = float(ctr[2])
                dup = False
                for ex in horiz_dedup:
                    if (
                        ex["is_x"] == is_x
                        and abs(ex["diameter_mm"] - d_mm) <= 0.2
                        and abs(ex["u"] - p_u) <= 0.5
                        and abs(ex["v"] - p_v) <= 0.5
                    ):
                        dup = True
                        break
                if not dup:
                    horiz_dedup.append({"is_x": is_x, "diameter_mm": d_mm, "u": p_u, "v": p_v, "span_mm": span_mm})
            for hc in horiz_dedup:
                pool.append(
                    {
                        "diameter_mm": hc["diameter_mm"],
                        "remaining": 1,
                        "z_span": hc["span_mm"],
                        "z_bounds": None,
                        "available_centers": [],
                        "centers_truncated": False,
                    }
                )

            cb_pool: list[dict[str, Any]] = [
                {
                    **x,
                    "available_centers": list(x.get("available_centers") or []),
                }
                for x in pool
            ]
            total_expected_holes = 0
            m_z_full = float(measured_bbox.get("z") or 0.0) if measured_bbox.get("z") is not None else 0.0

            def _consume(
                buckets: list[dict[str, Any]],
                dia: float,
                need: int,
            ) -> tuple[int, list[float], list[tuple[float, float]]]:
                got = 0
                spans: list[float] = []
                bounds_list: list[tuple[float, float]] = []
                for b in sorted(buckets, key=lambda x: abs(x["diameter_mm"] - dia)):
                    if abs(b["diameter_mm"] - dia) <= 0.4 and b["remaining"] > 0:
                        take = min(need - got, b["remaining"])
                        b["remaining"] -= take
                        if b.get("available_centers"):
                            del b["available_centers"][:take]
                        got += take
                        if b.get("z_span") is not None:
                            spans.append(b["z_span"])
                        if b.get("z_bounds") is not None:
                            bounds_list.append(b["z_bounds"])
                        if got >= need:
                            break
                return got, spans, bounds_list

            def _consume_with_positions(
                buckets: list[dict[str, Any]],
                dia: float,
                exp_pts: list[tuple[float, float]],
            ) -> tuple[int, list[float], list[tuple[float, float]], dict[str, Any] | None, bool]:
                """对含显式坐标的孔组先执行全局一对一最小偏差分配并按孔消费，再对剩余数量按直径补齐计数。"""
                need = len(exp_pts)
                compat_indices = [
                    bi
                    for bi, b in enumerate(buckets)
                    if abs(b["diameter_mm"] - dia) <= 0.4 and b["remaining"] > 0
                ]
                cand_entries: list[tuple[int, int, float, float]] = []
                any_c_trunc = False
                for bi in compat_indices:
                    b = buckets[bi]
                    if b.get("centers_truncated"):
                        any_c_trunc = True
                    for ci, (mx, my) in enumerate(b.get("available_centers") or []):
                        cand_entries.append((bi, ci, mx, my))

                if not cand_entries:
                    got, spans, bounds_list = _consume(buckets, dia, need)
                    return got, spans, bounds_list, None, any_c_trunc

                m_x_full = float(measured_bbox.get("x") or 0.0)
                m_y_full = float(measured_bbox.get("y") or 0.0)
                candidate_shifts = [(0.0, 0.0)]
                if m_x_full > 0 and m_y_full > 0:
                    candidate_shifts.extend(
                        [
                            (-m_x_full / 2.0, -m_y_full / 2.0),
                            (m_x_full / 2.0, m_y_full / 2.0),
                        ]
                    )
                measured_xy = [(mx, my) for _, _, mx, my in cand_entries]
                best_match: dict[str, Any] | None = None
                for sx, sy in candidate_shifts:
                    shifted = [(ex + sx, ey + sy) for ex, ey in exp_pts]
                    res_m = _match_points_one_to_one(shifted, measured_xy, tol=1.2)
                    if best_match is None:
                        best_match = res_m
                    else:
                        cur_key = (len(res_m["unmatched_targets"]), res_m["total_deviation_mm"])
                        best_key = (len(best_match["unmatched_targets"]), best_match["total_deviation_mm"])
                        if cur_key < best_key:
                            best_match = res_m
                    if len(best_match["unmatched_targets"]) == 0 and best_match["total_deviation_mm"] <= 1e-4:
                        break

                assert best_match is not None
                spans: list[float] = []
                bounds_list: list[tuple[float, float]] = []
                by_bucket_remove: dict[int, list[int]] = {}
                for _, m_idx, _ in best_match["matched_pairs"]:
                    bi, ci, _, _ = cand_entries[m_idx]
                    by_bucket_remove.setdefault(bi, []).append(ci)

                got = 0
                for bi, c_indices in by_bucket_remove.items():
                    b = buckets[bi]
                    take = min(len(c_indices), b["remaining"])
                    b["remaining"] -= take
                    got += take
                    for ci in sorted(c_indices[:take], reverse=True):
                        if 0 <= ci < len(b["available_centers"]):
                            del b["available_centers"][ci]
                    if b.get("z_span") is not None:
                        spans.append(b["z_span"])
                    if b.get("z_bounds") is not None:
                        bounds_list.append(b["z_bounds"])

                if got < need:
                    extra_got, extra_spans, extra_bounds = _consume(buckets, dia, need - got)
                    got += extra_got
                    spans.extend(extra_spans)
                    bounds_list.extend(extra_bounds)

                return got, spans, bounds_list, best_match, any_c_trunc

            for idx, h in enumerate(target_holes, start=1):
                if not isinstance(h, dict):
                    continue
                fid = str(h.get("feature_id") or f"hole_{idx}")
                htype = str(h.get("type") or "hole").strip().lower() or "hole"
                if not _is_high_confidence(h):
                    msg = f"孔组 #{idx} 未标记高置信度来源（待确认），未执行硬性拦截"
                    unverified.append(msg)
                    _add_diag(
                        feature_id=fid,
                        feature_type=htype,
                        operation="cut",
                        status="unverified",
                        target=h,
                        measured=None,
                        delta=None,
                        reason=msg,
                    )
                    continue
                try:
                    t_dia = float(h.get("diameter"))
                    t_cnt = int(h.get("count") or len(h.get("positions") or []) or 0)
                except (TypeError, ValueError):
                    continue
                if t_dia <= 0 or t_cnt <= 0:
                    continue
                total_expected_holes += t_cnt

                exp_pos = h.get("positions")
                exp_pts: list[tuple[float, float]] = []
                if isinstance(exp_pos, list) and len(exp_pos) == t_cnt and 1 <= len(exp_pos) <= 64:
                    try:
                        exp_pts = [
                            (float(pt[0]), float(pt[1]))
                            for pt in exp_pos
                            if isinstance(pt, (list, tuple)) and len(pt) == 2
                        ]
                    except (TypeError, ValueError):
                        exp_pts = []

                xy_match_res: dict[str, Any] | None = None
                bucket_centers_trunc = False
                if len(exp_pts) == t_cnt:
                    matched_cnt, spans, _, xy_match_res, bucket_centers_trunc = _consume_with_positions(
                        pool, t_dia, exp_pts
                    )
                else:
                    matched_cnt, spans, _ = _consume(pool, t_dia, t_cnt)

                if matched_cnt < t_cnt:
                    if faces_truncated or cylinders_truncated:
                        msg = (
                            f"孔组 #{idx}（{t_cnt}× Ø{t_dia:g}mm）仅测得 {matched_cnt} 个，"
                            "但几何审图面/圆柱存在截断，降级为待确认（unverified）"
                        )
                        unverified.append(msg)
                        _add_diag(
                            feature_id=fid,
                            feature_type=htype,
                            operation="cut",
                            status="unverified",
                            target=t_cnt,
                            measured=matched_cnt,
                            delta=float(t_cnt - matched_cnt),
                            reason=msg,
                        )
                    else:
                        msg = (
                            f"孔数量不足（第 {idx} 组）：要求 {t_cnt} 个 Ø{t_dia:g}mm 孔，"
                            f"但剩余可用 OCCT 实测匹配孔仅 {matched_cnt} 个，请补全对应孔位与孔径。"
                        )
                        issues.append(msg)
                        _add_diag(
                            feature_id=fid,
                            feature_type=htype,
                            operation="cut",
                            status="fail",
                            target=t_cnt,
                            measured=matched_cnt,
                            delta=float(t_cnt - matched_cnt),
                            reason=msg,
                        )
                else:
                    msg_ok = f"孔组 #{idx}（{t_cnt}× Ø{t_dia:g}mm）数量符合"
                    passed.append(msg_ok)
                    _add_diag(
                        feature_id=fid,
                        feature_type=htype,
                        operation="cut",
                        status="pass",
                        target=t_cnt,
                        measured=matched_cnt,
                        delta=0.0,
                        reason=msg_ok,
                    )
                    # 显式孔位 XY 坐标一对一核验（防多目标复用同一实测孔）
                    if len(exp_pts) == t_cnt and xy_match_res is not None:
                        unmatched_cnt = len(xy_match_res["unmatched_targets"])
                        if unmatched_cnt > 0:
                            if faces_truncated or hole_centers_truncated or bucket_centers_trunc:
                                msg_u = (
                                    f"孔组 #{idx}（Ø{t_dia:g}mm）坐标中心存在截断，{unmatched_cnt}/{t_cnt} 个未匹配孔降级为待确认"
                                )
                                unverified.append(msg_u)
                                _add_diag(
                                    feature_id=f"{fid}_xy",
                                    feature_type="hole_position",
                                    operation="cut",
                                    status="unverified",
                                    target=exp_pts,
                                    measured=None,
                                    delta=xy_match_res["unmatched_min_dist_mm"] or float(unmatched_cnt),
                                    reason=msg_u,
                                )
                            else:
                                xy_delta = (
                                    xy_match_res["unmatched_min_dist_mm"]
                                    if xy_match_res["unmatched_min_dist_mm"] > 0
                                    else float(unmatched_cnt)
                                )
                                msg_xy = (
                                    f"孔位坐标偏差（第 {idx} 组 Ø{t_dia:g}mm）：一对一匹配有 {unmatched_cnt}/{t_cnt} 个孔未命中图纸指定 XY 坐标，"
                                    "请按精确坐标表修正孔位（切勿擅自对称镜像或重叠打孔）。"
                                )
                                issues.append(msg_xy)
                                _add_diag(
                                    feature_id=f"{fid}_xy",
                                    feature_type="hole_position",
                                    operation="cut",
                                    status="fail",
                                    target=t_cnt,
                                    measured=t_cnt - unmatched_cnt,
                                    delta=xy_delta,
                                    reason=msg_xy,
                                )
                        else:
                            _add_diag(
                                feature_id=f"{fid}_xy",
                                feature_type="hole_position",
                                operation="cut",
                                status="pass",
                                target=t_cnt,
                                measured=t_cnt,
                                delta=xy_match_res["max_deviation_mm"],
                                reason=f"孔组 #{idx} XY 坐标一对一匹配通过（最大偏差 {xy_match_res['max_deviation_mm']:.2f}mm）",
                            )
                    # 盲孔深度核验
                    t_depth_raw = h.get("depth")
                    if htype == "blind" and t_depth_raw is not None:
                        try:
                            t_depth = float(t_depth_raw)
                        except (TypeError, ValueError):
                            t_depth = 0.0
                        if t_depth > 0:
                            if not spans:
                                msg_u = f"孔组 #{idx}（盲孔深 {t_depth:g}mm）缺少实测孔深数据，未核验"
                                unverified.append(msg_u)
                                _add_diag(
                                    feature_id=f"{fid}_depth",
                                    feature_type="blind_hole_depth",
                                    operation="cut",
                                    status="unverified",
                                    target=t_depth,
                                    measured=None,
                                    delta=None,
                                    reason=msg_u,
                                )
                            else:
                                best_span = min(spans, key=lambda sp: abs(sp - t_depth))
                                depth_delta = abs(best_span - t_depth)
                                if depth_delta > max(0.8, 0.12 * t_depth):
                                    span_desc = "/".join(f"{s:g}mm" for s in spans[:3])
                                    through_note = "（已打穿）" if (m_z_full > 0 and any(s >= m_z_full - 0.5 for s in spans)) else ""
                                    msg_d = (
                                        f"盲孔深度与要求不符（第 {idx} 组 Ø{t_dia:g}mm）：要求盲孔深 {t_depth:g}mm，"
                                        f"OCCT 实测孔深为 {span_desc}{through_note}，请修正盲孔深度。"
                                    )
                                    issues.append(msg_d)
                                    _add_diag(
                                        feature_id=f"{fid}_depth",
                                        feature_type="blind_hole_depth",
                                        operation="cut",
                                        status="fail",
                                        target=t_depth,
                                        measured=best_span,
                                        delta=depth_delta,
                                        reason=msg_d,
                                    )
                                else:
                                    _add_diag(
                                        feature_id=f"{fid}_depth",
                                        feature_type="blind_hole_depth",
                                        operation="cut",
                                        status="pass",
                                        target=t_depth,
                                        measured=best_span,
                                        delta=depth_delta,
                                        reason=f"孔组 #{idx} 盲孔深度符合（实测 {best_span:g}mm）",
                                    )

                cb_dia_raw = h.get("counterbore_diameter")
                if cb_dia_raw is not None:
                    try:
                        cb_dia = float(cb_dia_raw)
                    except (TypeError, ValueError):
                        cb_dia = 0.0
                    # 物理合理性防呆：若识别出的沉孔直径 > 2.6×通孔径（如把 Ø3.3 孔深 10.1 误认成 Ø10.1 沉孔），
                    # 降级为待确认而非死磕硬拦截，避免陷入物理上不可能满足的修复死循环
                    if cb_dia > t_dia and cb_dia > 2.6 * t_dia:
                        msg_u = (
                            f"孔组 #{idx} 识别到异常偏大沉孔 Ø{cb_dia:g}mm（远超通孔 Ø{t_dia:g}mm 的 2.6 倍，疑似将孔深符号 ⤓ 误识别为沉孔），已跳过硬拦截"
                        )
                        unverified.append(msg_u)
                        _add_diag(
                            feature_id=f"{fid}_cb",
                            feature_type="counterbore",
                            operation="cut",
                            status="unverified",
                            target=cb_dia,
                            measured=None,
                            delta=None,
                            reason=msg_u,
                        )
                    elif cb_dia > t_dia:
                        cb_cnt, _, cb_bounds = _consume(cb_pool, cb_dia, t_cnt)
                        if cb_cnt < t_cnt:
                            if faces_truncated or cylinders_truncated:
                                msg_u = (
                                    f"沉孔组 #{idx}（{t_cnt}× Ø{cb_dia:g}mm）仅测得 {cb_cnt} 个，"
                                    "但几何审图存在截断，降级为待确认（unverified）"
                                )
                                unverified.append(msg_u)
                                _add_diag(
                                    feature_id=f"{fid}_cb",
                                    feature_type="counterbore",
                                    operation="cut",
                                    status="unverified",
                                    target=t_cnt,
                                    measured=cb_cnt,
                                    delta=float(t_cnt - cb_cnt),
                                    reason=msg_u,
                                )
                            else:
                                msg_cb = (
                                    f"沉孔数量不足（第 {idx} 组）：要求 {t_cnt} 个 Ø{cb_dia:g}mm 沉孔，"
                                    f"但剩余可用 OCCT 实测匹配沉孔仅 {cb_cnt} 个，请补齐沉孔特征。"
                                )
                                issues.append(msg_cb)
                                _add_diag(
                                    feature_id=f"{fid}_cb",
                                    feature_type="counterbore",
                                    operation="cut",
                                    status="fail",
                                    target=t_cnt,
                                    measured=cb_cnt,
                                    delta=float(t_cnt - cb_cnt),
                                    reason=msg_cb,
                                )
                        else:
                            # 正反面沉孔方向核验（防止图纸“反面沉孔”被挖到顶面 Z=T）
                            side_raw = str(h.get("side") or "").strip().lower()
                            side_wrong = False
                            if side_raw in ("bottom", "back", "反面", "底面") and cb_bounds and m_z_full > 0:
                                if all(b0 > 0.8 and b1 >= m_z_full - 0.8 for b0, b1 in cb_bounds):
                                    side_wrong = True
                                    msg_s = (
                                        f"反面沉孔方向错误（第 {idx} 组 Ø{cb_dia:g}mm）：图纸要求从底面(Z=0)向上加工反面沉孔，"
                                        f"但 OCCT 实测沉孔位于顶面(Z={m_z_full:g}mm)，请改用 Cylinder 从 Z=-1 向上切除。"
                                    )
                                    issues.append(msg_s)
                                    _add_diag(
                                        feature_id=f"{fid}_cb_side",
                                        feature_type="counterbore",
                                        operation="cut",
                                        status="fail",
                                        target="bottom",
                                        measured="top",
                                        delta=m_z_full,
                                        reason=msg_s,
                                    )
                            elif side_raw in ("top", "front", "正面", "顶面") and cb_bounds and m_z_full > 0:
                                if all(b0 <= 0.8 and b1 < m_z_full - 0.8 for b0, b1 in cb_bounds):
                                    side_wrong = True
                                    msg_s = (
                                        f"正面沉孔方向错误（第 {idx} 组 Ø{cb_dia:g}mm）：图纸要求从顶面(Z={m_z_full:g}mm)向下加工正面沉孔，"
                                        "但 OCCT 实测沉孔位于底面(Z=0)，请修正加工面。"
                                    )
                                    issues.append(msg_s)
                                    _add_diag(
                                        feature_id=f"{fid}_cb_side",
                                        feature_type="counterbore",
                                        operation="cut",
                                        status="fail",
                                        target="top",
                                        measured="bottom",
                                        delta=m_z_full,
                                        reason=msg_s,
                                    )
                            if not side_wrong:
                                _add_diag(
                                    feature_id=f"{fid}_cb",
                                    feature_type="counterbore",
                                    operation="cut",
                                    status="pass",
                                    target=t_cnt,
                                    measured=cb_cnt,
                                    delta=0.0,
                                    reason=f"沉孔组 #{idx}（{t_cnt}× Ø{cb_dia:g}mm）符合",
                                )

            if extracted_dims.get("complete_hole_table") is True:
                leftover = sum(b["remaining"] for b in pool)
                if leftover > 0:
                    msg_ex = (
                        f"存在多余未定义孔特征：图纸完整孔表要求 {total_expected_holes} 个孔，"
                        f"但 OCCT 额外测得 {leftover} 个未声明孔，请核对移除多余开孔。"
                    )
                    issues.append(msg_ex)
                    _add_diag(
                        feature_id="holes_extra",
                        feature_type="hole",
                        operation="cut",
                        status="fail",
                        target=total_expected_holes,
                        measured=total_expected_holes + leftover,
                        delta=float(leftover),
                        reason=msg_ex,
                    )

    # 3. 平台/台阶 Z 高度分层核验
    z_layers = audit.get("z_face_layers") or []
    target_platforms = extracted_dims.get("platform_heights") or []
    if isinstance(target_platforms, list) and target_platforms:
        measured_zs: list[float] = []
        if isinstance(z_layers, list):
            for zl in z_layers:
                if isinstance(zl, dict) and zl.get("z_mm") is not None:
                    try:
                        measured_zs.append(float(zl["z_mm"]))
                    except (TypeError, ValueError):
                        pass
        for idx, item in enumerate(target_platforms, start=1):
            if not isinstance(item, dict) or item.get("z_mm") is None:
                continue
            pfid = str(item.get("feature_id") or f"platform_{idx}")
            if not _is_high_confidence(item):
                msg = f"平台 Z={item.get('z_mm')}mm 未标记高置信度来源（待确认），未执行硬性拦截"
                unverified.append(msg)
                _add_diag(
                    feature_id=pfid,
                    feature_type="platform",
                    operation="add",
                    status="unverified",
                    target=item.get("z_mm"),
                    measured=None,
                    delta=None,
                    reason=msg,
                )
                continue
            try:
                t_z = float(item["z_mm"])
            except (TypeError, ValueError):
                continue
            if not measured_zs:
                msg = f"平台 Z={t_z:g}mm 缺少 OCCT 水平面分层实测数据，未核验"
                unverified.append(msg)
                _add_diag(
                    feature_id=pfid,
                    feature_type="platform",
                    operation="add",
                    status="unverified",
                    target=t_z,
                    measured=None,
                    delta=None,
                    reason=msg,
                )
                continue
            closest_z = min(measured_zs, key=lambda mz: abs(mz - t_z))
            z_delta = abs(closest_z - t_z)
            if z_delta > 0.6:
                if faces_truncated or z_layers_truncated:
                    msg = f"平台 Z={t_z:g}mm 未在已采样 Z 分层中命中，但水平面存在截断，降级为待确认（unverified）"
                    unverified.append(msg)
                    _add_diag(
                        feature_id=pfid,
                        feature_type="platform",
                        operation="add",
                        status="unverified",
                        target=t_z,
                        measured=closest_z,
                        delta=z_delta,
                        reason=msg,
                    )
                else:
                    lbl = str(item.get("label") or "").strip()
                    lbl_str = f"（{lbl}）" if lbl else ""
                    msg = (
                        f"平台高度与图纸不符：要求 Z={t_z:g}mm{lbl_str}，"
                        f"但 OCCT 实测水平面分层为 {[round(z, 2) for z in measured_zs[:8]]}，请修正台阶高度。"
                    )
                    issues.append(msg)
                    _add_diag(
                        feature_id=pfid,
                        feature_type="platform",
                        operation="add",
                        status="fail",
                        target=t_z,
                        measured=closest_z,
                        delta=z_delta,
                        reason=msg,
                    )
            else:
                msg = f"平台高度 Z={t_z:g}mm 符合"
                passed.append(msg)
                _add_diag(
                    feature_id=pfid,
                    feature_type="platform",
                    operation="add",
                    status="pass",
                    target=t_z,
                    measured=closest_z,
                    delta=z_delta,
                    reason=msg,
                )

    # 4. 零件级几何特征与空间关系核验（弯头切点/中心高度、圆柱特征、圆锥特征、装配体零件数）
    cyls_summary = audit.get("cylinders_summary") or []
    torus_summary = audit.get("torus_summary") or []
    cones_summary = audit.get("cones_summary") or []
    target_features = extracted_dims.get("features") or []
    if isinstance(target_features, list) and target_features:
        for idx, feat in enumerate(target_features, start=1):
            if not isinstance(feat, dict):
                continue
            ftype = str(feat.get("feature_type") or "").strip().lower()
            if not ftype:
                continue
            ffid = str(feat.get("feature_id") or f"feature_{ftype}_{idx}")
            fop = str(feat.get("operation") or ("cut" if ftype in ("ring_groove", "groove", "slot", "pocket") else "add"))
            if not _is_high_confidence(feat):
                msg = f"特征 #{idx}（{ftype}）未标记高置信度来源（待确认），未执行硬性拦截"
                unverified.append(msg)
                _add_diag(
                    feature_id=ffid,
                    feature_type=ftype,
                    operation=fop,
                    status="unverified",
                    target=feat,
                    measured=None,
                    delta=None,
                    reason=msg,
                )
                continue

            if ftype == "bend":
                t_r = float(feat["radius"]) if feat.get("radius") is not None else None
                t_cz = float(feat["center_z"]) if feat.get("center_z") is not None else (
                    float(feat["start_tangent_z"]) if feat.get("start_tangent_z") is not None else None
                )
                t_end_z = float(feat["end_tangent_z"]) if feat.get("end_tangent_z") is not None else (
                    (t_cz + t_r) if (t_cz is not None and t_r is not None) else None
                )
                if not torus_summary:
                    if faces_truncated or torus_truncated:
                        msg = f"弯头特征 #{idx} 未在截断后的圆环面表中命中，降级为待确认（unverified）"
                        unverified.append(msg)
                        _add_diag(
                            feature_id=ffid,
                            feature_type="bend",
                            operation=fop,
                            status="unverified",
                            target={"radius": t_r, "center_z": t_cz},
                            measured=None,
                            delta=None,
                            reason=msg,
                        )
                    else:
                        msg = f"弯头特征缺失（特征 #{idx}）：图纸要求弯曲特征，但 OCCT 未测得圆环过渡面。"
                        issues.append(msg)
                        _add_diag(
                            feature_id=ffid,
                            feature_type="bend",
                            operation=fop,
                            status="fail",
                            target={"radius": t_r, "center_z": t_cz},
                            measured=None,
                            delta=t_r or 1.0,
                            reason=msg,
                        )
                else:
                    matched_torus = False
                    best_bend_err = float("inf")
                    for tor in torus_summary:
                        if not isinstance(tor, dict):
                            continue
                        mr = tor.get("major_radius_mm")
                        tc = tor.get("center") or []
                        r_err = abs(float(mr) - t_r) if (t_r is not None and mr is not None) else 0.0
                        z_err = abs(float(tc[2]) - t_cz) if (t_cz is not None and len(tc) == 3) else 0.0
                        best_bend_err = min(best_bend_err, max(r_err, z_err))
                        r_ok = (t_r is None) or (mr is not None and r_err <= max(0.5, 0.1 * t_r))
                        z_ok = (t_cz is None) or (len(tc) == 3 and z_err <= 0.8)
                        if r_ok and z_ok:
                            matched_torus = True
                            break
                    if not matched_torus:
                        actual_t = [
                            f"R={t.get('major_radius_mm')}@Z={t.get('center', [None, None, None])[2]}"
                            for t in torus_summary[:3]
                        ]
                        if faces_truncated or torus_truncated:
                            msg = f"弯头特征 #{idx}（R={t_r}mm, Z={t_cz}mm）未在截断后的圆环面表中命中，降级为待确认（unverified）"
                            unverified.append(msg)
                            _add_diag(
                                feature_id=ffid,
                                feature_type="bend",
                                operation=fop,
                                status="unverified",
                                target={"radius": t_r, "center_z": t_cz},
                                measured=actual_t,
                                delta=best_bend_err if math.isfinite(best_bend_err) else None,
                                reason=msg,
                            )
                        else:
                            msg = (
                                f"弯头半径或圆心高度不符（特征 #{idx}）：要求 R={t_r}mm、圆心 Z={t_cz}mm，"
                                f"OCCT 实测圆环面为 {actual_t}，请修正弯头切点与圆心坐标。"
                            )
                            issues.append(msg)
                            _add_diag(
                                feature_id=ffid,
                                feature_type="bend",
                                operation=fop,
                                status="fail",
                                target={"radius": t_r, "center_z": t_cz},
                                measured=actual_t,
                                delta=best_bend_err if math.isfinite(best_bend_err) else None,
                                reason=msg,
                            )
                    else:
                        msg = f"弯头圆环面（R={t_r}mm, 圆心 Z={t_cz}mm）符合"
                        passed.append(msg)
                        _add_diag(
                            feature_id=ffid,
                            feature_type="bend",
                            operation=fop,
                            status="pass",
                            target={"radius": t_r, "center_z": t_cz},
                            measured={"radius": t_r, "center_z": t_cz},
                            delta=best_bend_err if math.isfinite(best_bend_err) else 0.0,
                            reason=msg,
                        )

                if t_end_z is not None and cyls_summary:
                    horiz_cyls = [
                        c for c in cyls_summary
                        if isinstance(c, dict)
                        and isinstance(c.get("axis"), list)
                        and len(c["axis"]) == 3
                        and abs(float(c["axis"][2])) < 0.2
                    ]
                    if not horiz_cyls:
                        if faces_truncated or cylinders_truncated:
                            msg = f"弯后水平圆柱段（特征 #{idx}，Z={t_end_z:g}mm）未在截断后的圆柱表中命中，降级为待确认（unverified）"
                            unverified.append(msg)
                            _add_diag(
                                feature_id=f"{ffid}_end_z",
                                feature_type="bend",
                                operation=fop,
                                status="unverified",
                                target=t_end_z,
                                measured=None,
                                delta=None,
                                reason=msg,
                            )
                        else:
                            msg = f"弯后水平圆柱段缺失（特征 #{idx}）：要求水平段中心高度 Z={t_end_z:g}mm，但 OCCT 未测得水平圆柱段。"
                            issues.append(msg)
                            _add_diag(
                                feature_id=f"{ffid}_end_z",
                                feature_type="bend",
                                operation=fop,
                                status="fail",
                                target=t_end_z,
                                measured=None,
                                delta=t_end_z,
                                reason=msg,
                            )
                    else:
                        valid_zs = [float(c["center"][2]) for c in horiz_cyls if len(c.get("center") or []) == 3]
                        closest_hz = min(valid_zs, key=lambda vz: abs(vz - t_end_z)) if valid_zs else None
                        hz_delta = abs(closest_hz - t_end_z) if closest_hz is not None else None
                        if hz_delta is None or hz_delta > 0.8:
                            if faces_truncated or cylinders_truncated:
                                msg = f"弯后水平杆中心高度（特征 #{idx}，Z={t_end_z:g}mm）未在截断后的圆柱表中命中，降级为待确认（unverified）"
                                unverified.append(msg)
                                _add_diag(
                                    feature_id=f"{ffid}_end_z",
                                    feature_type="bend",
                                    operation=fop,
                                    status="unverified",
                                    target=t_end_z,
                                    measured=closest_hz,
                                    delta=hz_delta,
                                    reason=msg,
                                )
                            else:
                                got_zs = valid_zs[:3]
                                msg = (
                                    f"弯后水平杆中心高度不符（特征 #{idx}）：要求水平段中心 Z={t_end_z:g}mm（直段+弯半径），"
                                    f"OCCT 实测水平圆柱中心 Z={got_zs}，请修正弯头连接切点。"
                                )
                                issues.append(msg)
                                _add_diag(
                                    feature_id=f"{ffid}_end_z",
                                    feature_type="bend",
                                    operation=fop,
                                    status="fail",
                                    target=t_end_z,
                                    measured=closest_hz,
                                    delta=hz_delta,
                                    reason=msg,
                                )
                        else:
                            msg = f"弯后水平段中心高度 Z={t_end_z:g}mm 符合"
                            passed.append(msg)
                            _add_diag(
                                feature_id=f"{ffid}_end_z",
                                feature_type="bend",
                                operation=fop,
                                status="pass",
                                target=t_end_z,
                                measured=closest_hz,
                                delta=hz_delta,
                                reason=msg,
                            )

            elif ftype in ("cylinder", "pin", "rod"):
                t_dia = float(feat["diameter"]) if feat.get("diameter") is not None else None
                if t_dia is not None and cyls_summary:
                    # 严格按内外极性过滤（保留 legacy is_internal=None 兼容），绝不回退到相反极性避免内孔冒充外轴/外轴冒充内孔
                    candidates = cyls_summary
                    if ftype in ("pin", "rod") or feat.get("operation") == "add":
                        candidates = [c for c in cyls_summary if isinstance(c, dict) and c.get("is_internal") is not True]
                    elif feat.get("operation") == "cut":
                        candidates = [c for c in cyls_summary if isinstance(c, dict) and c.get("is_internal") is not False]
                    dias = [float(c.get("diameter_mm") or 0.0) for c in candidates if isinstance(c, dict)]
                    closest_d = min(dias, key=lambda d: abs(d - t_dia)) if dias else None
                    d_delta = abs(closest_d - t_dia) if closest_d is not None else None
                    if d_delta is None or d_delta > 0.4:
                        if faces_truncated or cylinders_truncated:
                            msg = f"圆柱特征 #{idx}（Ø{t_dia:g}mm）未在截断后的圆柱表中命中，降级为待确认（unverified）"
                            unverified.append(msg)
                            _add_diag(
                                feature_id=ffid,
                                feature_type=ftype,
                                operation=fop,
                                status="unverified",
                                target=t_dia,
                                measured=closest_d,
                                delta=d_delta,
                                reason=msg,
                            )
                        else:
                            msg = f"圆柱特征直径不符（特征 #{idx}）：要求 Ø{t_dia:g}mm，OCCT 未测得匹配圆柱面。"
                            issues.append(msg)
                            _add_diag(
                                feature_id=ffid,
                                feature_type=ftype,
                                operation=fop,
                                status="fail",
                                target=t_dia,
                                measured=closest_d,
                                delta=d_delta,
                                reason=msg,
                            )
                    else:
                        msg = f"圆柱特征 Ø{t_dia:g}mm 符合"
                        passed.append(msg)
                        _add_diag(
                            feature_id=ffid,
                            feature_type=ftype,
                            operation=fop,
                            status="pass",
                            target=t_dia,
                            measured=closest_d,
                            delta=d_delta,
                            reason=msg,
                        )
                else:
                    msg = f"圆柱特征 #{idx} 缺少直径目标或实测圆柱数据，未核验"
                    unverified.append(msg)
                    _add_diag(
                        feature_id=ffid,
                        feature_type=ftype,
                        operation=fop,
                        status="unverified",
                        target=t_dia,
                        measured=None,
                        delta=None,
                        reason=msg,
                    )

            elif ftype == "cone":
                if not cones_summary:
                    if faces_truncated or cones_truncated:
                        msg = f"圆锥特征 #{idx} 未在截断后的圆锥表中命中，降级为待确认（unverified）"
                        unverified.append(msg)
                        _add_diag(
                            feature_id=ffid,
                            feature_type="cone",
                            operation=fop,
                            status="unverified",
                            target=1,
                            measured=0,
                            delta=1.0,
                            reason=msg,
                        )
                    else:
                        msg = f"圆锥特征缺失（特征 #{idx}）：图纸要求锥形轴端/圆锥面，但 OCCT 未测得圆锥面。"
                        issues.append(msg)
                        _add_diag(
                            feature_id=ffid,
                            feature_type="cone",
                            operation=fop,
                            status="fail",
                            target=1,
                            measured=0,
                            delta=1.0,
                            reason=msg,
                        )
                else:
                    msg = f"圆锥特征 #{idx} 存在且已测得"
                    passed.append(msg)
                    _add_diag(
                        feature_id=ffid,
                        feature_type="cone",
                        operation=fop,
                        status="pass",
                        target=1,
                        measured=len(cones_summary),
                        delta=0.0,
                        reason=msg,
                    )

    target_parts = extracted_dims.get("parts")
    if isinstance(target_parts, list) and len(target_parts) >= 2:
        solids_cnt = int(metrics.get("solids") or 0)
        if solids_cnt < len(target_parts):
            msg = (
                f"装配体零件数量不足：图纸分解包含 {len(target_parts)} 个独立零件，"
                f"但 OCCT 仅测得 {solids_cnt} 个实体，请定位缺失零件并补建。"
            )
            issues.append(msg)
            _add_diag(
                feature_id="assembly_parts",
                feature_type="assembly",
                operation="add",
                status="fail",
                target=len(target_parts),
                measured=solids_cnt,
                delta=float(len(target_parts) - solids_cnt),
                reason=msg,
            )
        else:
            msg = f"装配体零件数符合（实测 {solids_cnt} 个实体）"
            passed.append(msg)
            _add_diag(
                feature_id="assembly_parts",
                feature_type="assembly",
                operation="add",
                status="pass",
                target=len(target_parts),
                measured=solids_cnt,
                delta=0.0,
                reason=msg,
            )

    return {
        "passed": passed,
        "issues": issues,
        "unverified": unverified,
        "features": unified_features,
        "diagnostics": diagnostics,
    }


def verify_metrics_against_spec(
    metrics: dict[str, Any],
    extracted_dims: dict[str, Any] | None,
) -> list[str]:
    """用 OCCT 实测几何指标对图纸高置信度目标做确定性偏差检查，返回需要修复的缺陷清单。"""
    return verify_metrics_against_spec_detailed(metrics, extracted_dims)["issues"]
