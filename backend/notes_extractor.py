"""
Notes section extractor for engineering technical drawings — opendataloader edition.

Two-strategy extraction pipeline
---------------------------------
Strategy A — Bounding-box (opendataloader-pdf)
    1. Convert PDF to JSON with opendataloader-pdf.
    2. Search all elements on page 0 for one whose content contains "Notes:".
    3. Use that element's bounding box as the Notes region anchor.
    4. Collect all elements spatially inside/below the Notes: header
       (same horizontal band, lower y in PDF coordinates = visually below).
    5. Clean and return the text.

    Works for: any PDF that has embedded text or that opendataloader can OCR.
    Advantage over template cropping: no hardcoded coordinates; the Notes: text
    is the anchor, so layout variations across drawings are handled automatically.

Strategy B — Surya OCR crop (fallback)
    Identical to the original notes_extractor from the Marker version.
    Used when Strategy A finds no "Notes:" element — e.g. heavily scanned PDFs
    where opendataloader's local mode returns no text (hybrid mode not installed).

Template crop parameters (Strategy B fallback)
-----------------------------------------------

  LANDSCAPE (width > height)
  ┌──────────────────────────────────────────────────────────────────┐
  │ Header rows                                          0 – 12 %   │
  ├────────────────────────┬─────────────────────────────────────────┤
  │  Technical drawings    │ X_MIN (~62%)  Notes top (~9%)          │
  │  (left ~62%)           │  Notes:  …    Notes bottom (~53%)      │
  ├────────────────────────┴─────────────────────────────────────────┤
  │ Specification table                                 53 – 85 %   │
  └──────────────────────────────────────────────────────────────────┘

  PORTRAIT (height > width)
  ┌───────────────────────────────────────────────────┐
  │ Company header                            0 – 7 % │
  │  X_MIN (~8%) … X_MAX (~73%)                       │
  │  Notes:  top (~5%)  …  bottom (~40%)              │
  │  Technical drawing (excluded by Surya detect)     │
  └───────────────────────────────────────────────────┘
"""

import base64
import io
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Optional, Tuple

import pypdfium2 as pdfium
from PIL import Image

# ── Crop template constants (Strategy B) ──────────────────────────────────────
LAND_X_MIN, LAND_X_MAX = 0.62, 0.92
LAND_Y_MIN, LAND_Y_MAX = 0.09, 0.53
PORT_X_MIN, PORT_X_MAX = 0.08, 0.73
PORT_Y_MIN, PORT_Y_MAX = 0.05, 0.40

RENDER_DPI = 150
MAX_CROP_PIXELS = 1200
MIN_DET_CONFIDENCE = 0.5


# ── Strategy A: opendataloader bounding-box extraction ───────────────────────

def _load_odl_elements(pdf_path: str, page_idx: int = 0) -> list:
    """
    Convert PDF to JSON via opendataloader and return elements for *page_idx*.

    Each element looks like:
        {
            "type": "heading" | "paragraph" | "list_item" | ...,
            "page number": 1,
            "bounding box": [left, bottom, right, top],  # PDF points
            "content": "Notes:",
            ...
        }

    Returns empty list on any error so the caller falls back gracefully.
    """
    try:
        import opendataloader_pdf

        with tempfile.TemporaryDirectory() as tmp_out:
            opendataloader_pdf.convert(
                input_path=[str(pdf_path)],
                output_dir=tmp_out,
                format="json",
            )
            stem = Path(pdf_path).stem
            json_file = Path(tmp_out) / f"{stem}.json"
            if not json_file.exists():
                return []
            elements = json.loads(json_file.read_text(encoding="utf-8"))

        if not isinstance(elements, list):
            return []

        # Normalise key names (library may use "page number" or "page_number")
        normalised = []
        for el in elements:
            pg = el.get("page number", el.get("page_number", 1))
            bb = el.get("bounding box", el.get("bounding_box", []))
            if pg == page_idx + 1 and len(bb) == 4:  # 1-based page numbers
                normalised.append({"content": el.get("content", ""), "bbox": bb, "type": el.get("type", "")})
        return normalised

    except Exception as exc:
        print(f"[Notes] opendataloader parse failed (will use Surya fallback): {exc}")
        return []


def _find_notes_anchor(elements: list) -> Optional[dict]:
    """Find the element whose content starts with / contains 'Notes:'."""
    for el in elements:
        if re.search(r"\bNotes\s*:", el["content"], re.IGNORECASE):
            return el
    return None


def _collect_notes_elements(elements: list, anchor: dict) -> str:
    """
    Collect all elements that are spatially within or below the Notes: anchor.

    PDF y-axis: 0 = bottom of page, higher = top.
    The Notes: anchor has bbox [left, bottom, right, top].
    Elements *below* it visually have smaller 'top' values.

    We keep elements whose:
    - x range overlaps with the anchor's x range (within ±20%)
    - y position is at or below the anchor's top (anchor_top ≥ el_top)
    - y position is above an estimated footer (anchor_bottom - height_allowance)
    """
    al, ab, ar, at = anchor["bbox"]  # left, bottom, right, top
    anchor_width = ar - al
    anchor_height = at - ab

    # Allow elements in the same horizontal band (±20% width of anchor)
    x_tolerance = anchor_width * 0.2
    x_lo = al - x_tolerance
    x_hi = ar + x_tolerance

    # Collect notes area height: extend below anchor by 3× its own height
    y_lo = ab - anchor_height * 3  # lower bound (stop before spec table)

    collected = []
    for el in elements:
        el_l, el_b, el_r, el_t = el["bbox"]
        el_cx = (el_l + el_r) / 2

        if el_cx < x_lo or el_cx > x_hi:
            continue
        if el_t > at + 5:  # above anchor (skip header elements)
            continue
        if el_b < y_lo:    # below the allowed range (spec table leak)
            continue
        collected.append(el)

    # Sort top → bottom (descending y = visual top-to-bottom)
    collected.sort(key=lambda e: -e["bbox"][3])

    lines = [el["content"].strip() for el in collected if el["content"].strip()]
    return _clean_notes_text("\n".join(lines))


def _extract_via_bbox(pdf_path: str, page_idx: int = 0) -> Optional[str]:
    """
    Strategy A: use opendataloader JSON bounding boxes.

    Returns cleaned notes text, or None if Notes: anchor not found.
    """
    elements = _load_odl_elements(pdf_path, page_idx)
    if not elements:
        return None

    anchor = _find_notes_anchor(elements)
    if anchor is None:
        print("[Notes] Strategy A: 'Notes:' anchor not found in JSON elements.")
        return None

    print(f"[Notes] Strategy A: found anchor at bbox {anchor['bbox']}")
    result = _collect_notes_elements(elements, anchor)
    if result.strip():
        print(f"[Notes] Strategy A success: {len(result)} chars")
        return result

    print("[Notes] Strategy A: anchor found but no text collected — falling back.")
    return None


# ── Strategy B: Surya crop OCR (original approach) ───────────────────────────

def _render_page(pdf_path: str, page_idx: int, dpi: int) -> Image.Image:
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        page = doc[page_idx]
        return page.render(scale=float(dpi) / 72.0).to_pil()
    finally:
        doc.close()


def _detect_orientation(image: Image.Image) -> str:
    w, h = image.size
    return "landscape" if w > h else "portrait"


def _crop_notes_region(page_image, x_min, x_max, y_min, y_max) -> Tuple[Image.Image, tuple]:
    w, h = page_image.size
    x0, y0, x1, y1 = int(w * x_min), int(h * y_min), int(w * x_max), int(h * y_max)
    return page_image.crop((x0, y0, x1, y1)), (x0, y0, x1, y1)


def _limit_size(image: Image.Image, max_pixels: int = MAX_CROP_PIXELS) -> Image.Image:
    w, h = image.size
    if w <= max_pixels and h <= max_pixels:
        return image
    scale = min(max_pixels / w, max_pixels / h)
    new_w, new_h = max(1, int(w * scale)), max(1, int(h * scale))
    resample = getattr(Image, "Resampling", Image).LANCZOS
    return image.resize((new_w, new_h), resample)


def _ocr_image_surya(crop_image: Image.Image, models: dict, max_col_frac=None) -> str:
    """Run Surya detection + recognition on *crop_image* (Strategy B OCR step)."""
    from surya.common.surya.schema import TaskNames

    det_model = models.get("detection_model")
    rec_model = models.get("recognition_model")

    if not det_model or not rec_model:
        raise RuntimeError("detection_model / recognition_model missing from models dict.")

    det_results = det_model(images=[crop_image], batch_size=4)
    det_result = det_results[0]

    crop_w = crop_image.size[0]
    polygons, skipped = [], 0
    for bbox in det_result.bboxes:
        if bbox.confidence < MIN_DET_CONFIDENCE:
            continue
        if max_col_frac is not None:
            xs = [p[0] for p in bbox.polygon]
            centre_x = sum(xs) / len(xs)
            if centre_x > max_col_frac * crop_w:
                skipped += 1
                continue
        polygons.append([[int(p[0]), int(p[1])] for p in bbox.polygon])

    polygons.sort(key=lambda poly: (min(p[1] for p in poly), min(p[0] for p in poly)))
    note = f", {skipped} dropped (centre_x>{max_col_frac:.0%})" if max_col_frac else ""
    print(f"[Notes] Surya: {len(det_result.bboxes)} boxes → {len(polygons)} kept{note}")

    if not polygons:
        return ""

    rec_results = rec_model(
        images=[crop_image],
        task_names=[TaskNames.ocr_with_boxes],
        polygons=[polygons],
        input_text=[[""] * len(polygons)],
        recognition_batch_size=16,
        sort_lines=False,
        math_mode=True,
        drop_repeated_text=False,
        max_sliding_window=2148,
        max_tokens=2048,
    )

    lines = []
    if rec_results and rec_results[0].text_lines:
        for line in rec_results[0].text_lines:
            text = line.text.strip()
            if text:
                lines.append(text)
    return "\n".join(lines)


def _extract_via_surya(pdf_path: str, models: dict, page_idx: int, dpi: int, include_crop_image: bool) -> dict:
    """
    Strategy B: template-crop + Surya OCR.

    Returns the same dict shape as the public API.
    """
    try:
        page_image = _render_page(pdf_path, page_idx, dpi)
    except Exception as exc:
        return {"success": False, "notes_text": None, "crop_bbox": None,
                "orientation": None, "error": f"Render failed: {exc}", "crop_image_b64": None}

    img_w, img_h = page_image.size
    print(f"[Notes] Page rendered: {img_w}×{img_h} px  (dpi={dpi})")

    orientation = _detect_orientation(page_image)
    if orientation == "landscape":
        x_min, x_max, y_min, y_max = LAND_X_MIN, LAND_X_MAX, LAND_Y_MIN, LAND_Y_MAX
    else:
        x_min, x_max, y_min, y_max = PORT_X_MIN, PORT_X_MAX, PORT_Y_MIN, PORT_Y_MAX

    print(f"[Notes] Orientation: {orientation}  crop=({x_min},{y_min})→({x_max},{y_max})")

    crop, bbox = _crop_notes_region(page_image, x_min, x_max, y_min, y_max)
    crop = _limit_size(crop)

    crop_b64 = None
    if include_crop_image:
        try:
            buf = io.BytesIO()
            crop.save(buf, format="PNG")
            crop_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
        except Exception as exc:
            print(f"[Notes] Crop encode warning: {exc}")

    max_col_frac = 0.80 if orientation == "portrait" else None

    try:
        raw_text = _ocr_image_surya(crop, models, max_col_frac=max_col_frac)
    except Exception as exc:
        return {"success": False, "notes_text": None, "crop_bbox": list(bbox),
                "orientation": orientation, "error": f"OCR failed: {exc}", "crop_image_b64": crop_b64}

    notes_text = _clean_notes_text(raw_text)
    print(f"[Notes] Strategy B done — {len(notes_text)} chars")

    return {"success": True, "notes_text": notes_text, "crop_bbox": list(bbox),
            "orientation": orientation, "error": None, "crop_image_b64": crop_b64}


# ── Shared text cleaning ──────────────────────────────────────────────────────

def _clean_notes_text(text: str) -> str:
    """
    Re-order OCR lines into Notes-friendly reading order:
      1) "Notes:" header
      2) numbered items (1, 2, 3 …) in numeric order
      3) remaining lines (Chinese translations, etc.)
    Also strips spec-table noise and near-duplicate lines.
    """
    if not text:
        return ""

    raw_lines = [l.strip() for l in text.splitlines() if l.strip()]

    _SPEC_NOISE = re.compile(
        r"^(?:Case\s*Depth|渗碳層|滲碳層|Torsional|扭力值?\s*Min|扭力強度"
        r"|Drive\s+in\s+Torsional|旋入扭力.*|kgf[\s·]*cm|lb-in\.?|Nm"
        r"|Eht\s*\d+.*|Min|Max|Ref\.$|RF-[A-Z0-9\-]+"
        r"|Torsion\s*Stre.*|渗碳層\s*mm|滲碳層\s*mm)$",
        re.IGNORECASE,
    )
    _PURE_NUM = re.compile(r"^[\d.,\s~±\-/×≥≤<>°%]+$")

    def _is_noise(line: str) -> bool:
        return bool(_PURE_NUM.fullmatch(line) or _SPEC_NOISE.fullmatch(line))

    cleaned = []
    for line in raw_lines:
        line = re.sub(r"\s+", " ", line).strip()
        if len(line) < 3:
            continue
        if re.search(r"Drawing\s*N(?:O|o)\.?", line):
            continue
        if re.fullmatch(r"[\W_]+", line):
            continue
        if _is_noise(line):
            continue
        cleaned.append(line)

    # De-duplicate
    deduped, seen = [], set()
    for line in cleaned:
        key = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "", line).lower()
        if len(key) < 2 or key in seen:
            continue
        seen.add(key)
        deduped.append(line)

    # Classify
    notes_header, numbered, english_rest, translation_rest = [], {}, [], []
    for line in deduped:
        if re.search(r"\bNotes\s*:", line, re.IGNORECASE):
            notes_header.append("Notes:")
            continue
        m = re.match(r"^\s*(\d{1,2})(?!\s*/\s*\d)\s*[\.):]?\s*(.+?)\s*$", line)
        if m:
            idx = int(m.group(1))
            body = m.group(2).strip()
            if body:
                numbered.setdefault(idx, f"{idx}. {body}")
            continue
        if re.match(r"^\s*#?\d+\s*/\s*\d+\s*:\s*.+$", line, re.IGNORECASE):
            if 1 in numbered and re.search(r"material", numbered[1], re.IGNORECASE):
                numbered[1] = f"{numbered[1]}\n{line}"
            else:
                english_rest.append(line)
            continue
        if re.match(r"^\s*[（(].+[)）]\s*$", line):
            translation_rest.append(line)
        else:
            english_rest.append(line)

    # Recover missing numbered items from english_rest
    if numbered and english_rest:
        note_like, non_note_like = [], []
        for line in english_rest:
            if re.search(r"material|hardness|thread|hydrogen|impact|bending|according|test|head", line, re.IGNORECASE):
                note_like.append(line)
            else:
                non_note_like.append(line)
        if note_like:
            used = set(numbered.keys())
            max_scan = max(used) + len(note_like) + 3
            missing = [i for i in range(1, max_scan + 1) if i not in used]
            for line in note_like:
                idx = missing.pop(0) if missing else (max(numbered.keys()) + 1)
                numbered[idx] = f"{idx}. {line}"
        english_rest = non_note_like

    # Chinese translation pairing
    map_rules = [
        (("材質",), ("material",)),
        (("表面硬度",), ("surface hardness",)),
        (("心部硬度", "芯部硬度"), ("core hardness",)),
        (("敲擊", "撞擊", "衝擊", "冲击"), ("impact", "head toughness")),
        (("彎", "弯"), ("bending",)),
        (("氫脆", "氢脆"), ("hydrogen", "embrittlement")),
        (("螺紋", "螺纹"), ("thread",)),
    ]
    attached, unmatched_translation = {}, []
    for line in translation_rest:
        target_idx = None
        for zh_tokens, en_tokens in map_rules:
            if not any(t in line for t in zh_tokens):
                continue
            for idx, eng_line in numbered.items():
                if any(t in eng_line.lower() for t in en_tokens):
                    target_idx = idx
                    break
            if target_idx is not None:
                break
        if target_idx is None:
            unmatched_translation.append(line)
        else:
            attached.setdefault(target_idx, []).append(line)

    ordered = []
    if notes_header:
        ordered.append("Notes:")
    for idx in sorted(numbered):
        ordered.append(numbered[idx])
        ordered.extend(attached.get(idx, []))
    ordered.extend(english_rest)
    ordered.extend(unmatched_translation)

    return "\n".join(ordered)


# ── Public API ────────────────────────────────────────────────────────────────

def extract_notes_from_pdf(
    pdf_path: str,
    models: dict,
    page_idx: int = 0,
    dpi: int = RENDER_DPI,
    include_crop_image: bool = True,
) -> dict:
    """
    Extract the Notes section from an engineering drawing PDF.

    Tries Strategy A (opendataloader JSON bounding boxes) first.
    Falls back to Strategy B (Surya crop OCR) if Strategy A yields no result.

    Parameters
    ----------
    pdf_path          : path to the PDF or image file
    models            : Surya model dict  {detection_model, recognition_model}
    page_idx          : 0-based page index
    dpi               : render DPI for Strategy B
    include_crop_image: if True, return base64 PNG of the Notes crop (Strategy B)

    Returns
    -------
    dict with: success, notes_text, crop_bbox, orientation, error, crop_image_b64
               extraction_strategy ("bbox" | "surya")
    """
    ext = Path(pdf_path).suffix.lower()

    # Strategy A only applies to PDFs (opendataloader is PDF-only)
    if ext == ".pdf":
        print("[Notes] Attempting Strategy A (opendataloader bbox)...")
        bbox_result = _extract_via_bbox(pdf_path, page_idx)
        if bbox_result is not None:
            return {
                "success": True,
                "notes_text": bbox_result,
                "crop_bbox": None,
                "orientation": "unknown",
                "error": None,
                "crop_image_b64": None,
                "extraction_strategy": "bbox",
            }
        print("[Notes] Strategy A found nothing — trying Strategy B (Surya crop).")

    # Strategy B: Surya crop OCR
    result = _extract_via_surya(pdf_path, models, page_idx, dpi, include_crop_image)
    result["extraction_strategy"] = "surya"
    return result
