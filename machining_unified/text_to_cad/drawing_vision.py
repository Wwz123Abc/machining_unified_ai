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


def normalize_uploaded_drawings(
    files: list[tuple[str, bytes]],
    *,
    existing_count: int = 0,
) -> list[dict[str, Any]]:
    """校验并标准化上传的图片/PDF 文件（合计最多 4 张参考图），落盘并返回轻量元数据与缩略图。"""
    if not files:
        raise ValueError("请至少选择一张工程图或一份 PDF 文件")
    remaining = MAX_DRAWING_IMAGES - max(0, int(existing_count))
    if remaining <= 0:
        raise ValueError(f"单次最多上传 {MAX_DRAWING_IMAGES} 张工程图，请先移除部分参考图")

    items: list[dict[str, Any]] = []
    for raw_name, data in files:
        if len(items) >= remaining:
            break
        filename = Path(raw_name or "drawing.png").name[:120] or "drawing.png"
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
                if len(doc) == 0:
                    raise ValueError(f"PDF 文件「{filename}」不包含有效页面")
                max_pages = min(len(doc), remaining - len(items), MAX_PDF_PAGES)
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
                    zoom = 200.0 / 72.0
                    # 同时约束长边与总像素峰值，防止超大图幅图纸耗尽内存
                    max_edge_zoom = HIGHRES_LONG_EDGE / max(base_w, base_h)
                    max_area_zoom = (MAX_PDF_RENDER_PIXELS / (base_w * base_h)) ** 0.5
                    zoom = max(0.5, min(zoom, max_edge_zoom, max_area_zoom))
                    mat = pymupdf.Matrix(zoom, zoom)
                    pix = page.get_pixmap(matrix=mat, alpha=False)
                    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                    page_label = f"{Path(filename).stem}_p{page_idx + 1}.png"
                    items.append(
                        _save_normalized_image(
                            img,
                            filename=page_label,
                            source_type="pdf_page",
                            page_number=page_idx + 1,
                            vector_text=vec_text,
                        )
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
    return items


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
            raw = (resp.choices[0].message.content or "").strip()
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
    if not isinstance(entry, dict):
        return False
    if entry.get("requires_confirmation") is True:
        return False
    src = str(entry.get("source") or "drawing_annotation").strip().lower()
    return src in _HIGH_CONFIDENCE_SOURCES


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


def verify_metrics_against_spec(
    metrics: dict[str, Any],
    extracted_dims: dict[str, Any] | None,
) -> list[str]:
    """用 OCCT 实测几何指标对图纸高置信度目标做确定性偏差检查，返回需要修复的缺陷清单。"""
    if not isinstance(extracted_dims, dict) or not extracted_dims:
        return []

    issues: list[str] = []
    measured_bbox = metrics.get("bbox_mm") or {}
    target_bbox = extracted_dims.get("bounding_box")
    if isinstance(target_bbox, dict) and _is_high_confidence(target_bbox):
        try:
            t_vals = [float(target_bbox[k]) for k in ("length", "width", "height") if target_bbox.get(k) is not None]
            m_vals = [float(measured_bbox[k]) for k in ("x", "y", "z") if measured_bbox.get(k) is not None]
            if len(t_vals) == 3 and len(m_vals) == 3 and all(v > 0 for v in t_vals):
                t_sorted = sorted(t_vals)
                m_sorted = sorted(m_vals)
                diffs = [abs(a - b) for a, b in zip(t_sorted, m_sorted)]
                tols = [max(1.2, 0.04 * t) for t in t_sorted]
                if any(d > tol for d, tol in zip(diffs, tols)):
                    issues.append(
                        f"外包尺寸与图纸标注不符：图纸要求 {t_vals[0]:.1f}×{t_vals[1]:.1f}×{t_vals[2]:.1f} mm，"
                        f"OCCT 实测为 {m_vals[0]:.1f}×{m_vals[1]:.1f}×{m_vals[2]:.1f} mm，请按图纸外包尺寸修正。"
                    )
                else:
                    # 明确 Z 为高度轴时，核对总高度是否被弄反
                    datum = extracted_dims.get("datum") or {}
                    if str(datum.get("up_axis") or "Z").upper() == "Z":
                        t_h = float(target_bbox["height"])
                        m_z = float(measured_bbox["z"])
                        if abs(m_z - t_h) > max(1.0, 0.04 * t_h):
                            issues.append(
                                f"零件 Z 向总高度与图纸不符：图纸要求高度 {t_h:.1f} mm，实测 Z={m_z:.1f} mm，请核对摆放方向或拉伸高度。"
                            )
        except (TypeError, ValueError):
            pass

    audit = metrics.get("geometry_audit") or {}
    hole_summary = audit.get("hole_summary") or []
    target_holes = extracted_dims.get("holes") or []
    if isinstance(target_holes, list) and target_holes and isinstance(hole_summary, list):
        for h in target_holes:
            if not _is_high_confidence(h):
                continue
            try:
                t_dia = float(h.get("diameter"))
                t_cnt = int(h.get("count") or len(h.get("positions") or []) or 0)
            except (TypeError, ValueError):
                continue
            if t_dia <= 0 or t_cnt <= 0:
                continue
            matched_cnt = sum(
                int(m.get("count") or 0)
                for m in hole_summary
                if isinstance(m, dict) and abs(float(m.get("diameter_mm") or 0.0) - t_dia) <= 0.4
            )
            if matched_cnt < t_cnt:
                issues.append(
                    f"孔数量不足：图纸明确要求 {t_cnt} 个 Ø{t_dia:g}mm 孔，但 OCCT 仅测得 {matched_cnt} 个匹配孔，请补全对应孔位与孔径。"
                )

            cb_dia_raw = h.get("counterbore_diameter")
            if cb_dia_raw is not None:
                try:
                    cb_dia = float(cb_dia_raw)
                except (TypeError, ValueError):
                    cb_dia = 0.0
                if cb_dia > t_dia:
                    cb_cnt = sum(
                        int(m.get("count") or 0)
                        for m in hole_summary
                        if isinstance(m, dict) and abs(float(m.get("diameter_mm") or 0.0) - cb_dia) <= 0.4
                    )
                    if cb_cnt < t_cnt:
                        issues.append(
                            f"沉孔数量不足：图纸明确要求 {t_cnt} 个 Ø{cb_dia:g}mm 沉孔，但 OCCT 仅测得 {cb_cnt} 个，请补齐沉孔特征。"
                        )

    return issues
