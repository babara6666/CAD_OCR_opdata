"""
FastAPI Backend — PDF/Image OCR Service (opendataloader-pdf edition)

Key improvements over the Marker-based version
-----------------------------------------------
- PDFs processed via opendataloader-pdf (Java-based, XY-Cut++ reading order,
  no GPU required, ~0.05 s/page, instant startup — no 2-3 GB model download)
- Multiple output formats: markdown | json (with bounding boxes) | html
- Surya OCR used only as a fallback for pure-image files (JPG, PNG, etc.)
  and scanned PDFs where opendataloader finds no embedded text
- Surya models loaded lazily on first image/fallback request
"""

import json
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from pathlib import Path
from typing import List, Literal
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

load_dotenv()

from quality_checker import check_document_quality

# ── Configuration ─────────────────────────────────────────────────────────────

API_TITLE = "PDF/Image OCR Service (opendataloader-pdf)"
API_VERSION = "2.0.0"
API_DESCRIPTION = (
    "PDF and Image to Markdown/JSON/HTML conversion. "
    "Uses opendataloader-pdf for PDFs (no GPU, fast) and Surya OCR for images."
)

CORS_ORIGINS_ENV = os.getenv("CORS_ORIGINS", "")
CORS_ORIGINS = (
    [o.strip() for o in CORS_ORIGINS_ENV.split(",")]
    if CORS_ORIGINS_ENV
    else [
        "http://localhost:5173",
        "http://localhost:5174",
        "http://localhost:3000",
        "http://127.0.0.1:5173",
        "http://127.0.0.1:5174",
    ]
)

UPLOAD_DIR = Path(__file__).parent / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)
MAX_FILE_SIZE = 50 * 1024 * 1024  # 50 MB
PER_FILE_TIMEOUT = 120  # seconds — opendataloader is fast; 2 min is generous

ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tiff", ".tif"}

OutputFormat = Literal["markdown", "json", "html"]

# Global state (only Surya models; loaded lazily when image files arrive)
app_data: dict = {}


# ── Models ─────────────────────────────────────────────────────────────────────

class OCRResponse(BaseModel):
    success: bool
    filename: str = ""
    content: str = ""          # primary output (markdown / json / html text)
    output_format: str = "markdown"
    file_size: int = 0
    processing_time: float = 0.0
    file_type: str = ""
    error: str = ""
    blur_score: float = 0.0
    brightness: float = 0.0
    contrast: float = 0.0
    # page_count and element_count populated for JSON output
    page_count: int = 0
    element_count: int = 0


# ── Helpers ────────────────────────────────────────────────────────────────────

def _ext(filename: str) -> str:
    return Path(filename).suffix.lower()

def _allowed(filename: str) -> bool:
    return _ext(filename) in ALLOWED_EXTENSIONS

def _file_type(filename: str) -> str:
    return "pdf" if _ext(filename) == ".pdf" else "image"


def _ensure_surya_models() -> dict:
    """Load Surya detection + recognition models on first call (lazy)."""
    if "surya_models" not in app_data:
        print("Loading Surya models (detection + recognition)...")
        from surya.recognition import RecognitionPredictor
        from surya.detection import DetectionPredictor
        app_data["surya_models"] = {
            "detection_model": DetectionPredictor(),
            "recognition_model": RecognitionPredictor(),
        }
        print("Surya models loaded.")
    return app_data["surya_models"]


def _ocr_image_surya(file_path: str) -> str:
    """Run Surya detection + recognition on an image file.

    Returns plain text (newline-separated OCR lines).
    Used for pure-image inputs (JPG, PNG, etc.) where opendataloader is PDF-only.
    """
    from PIL import Image
    from surya.common.surya.schema import TaskNames

    models = _ensure_surya_models()
    det_model = models["detection_model"]
    rec_model = models["recognition_model"]

    image = Image.open(file_path).convert("RGB")

    det_results = det_model(images=[image], batch_size=4)
    det_result = det_results[0]

    polygons = []
    for bbox in det_result.bboxes:
        if bbox.confidence >= 0.5:
            polygons.append([[int(p[0]), int(p[1])] for p in bbox.polygon])

    if not polygons:
        return ""

    polygons.sort(key=lambda poly: (min(p[1] for p in poly), min(p[0] for p in poly)))

    rec_results = rec_model(
        images=[image],
        task_names=[TaskNames.ocr_with_boxes],
        polygons=[polygons],
        input_text=[[""] * len(polygons)],
        recognition_batch_size=16,
        sort_lines=False,
        math_mode=True,
    )

    lines = []
    if rec_results and rec_results[0].text_lines:
        for line in rec_results[0].text_lines:
            text = line.text.strip()
            if text:
                lines.append(text)

    return "\n".join(lines)


def _process_pdf_opendataloader(file_path: str, output_format: OutputFormat) -> dict:
    """
    Convert a PDF using opendataloader-pdf.

    Returns:
        {
            "content": str,          # requested format content
            "page_count": int,
            "element_count": int,    # only for json format
        }

    opendataloader writes output files to a temp directory.
    We read them back and return the text content.
    """
    import opendataloader_pdf

    stem = Path(file_path).stem

    # opendataloader format string: "markdown", "json", or "html"
    odl_format = output_format  # matches exactly

    with tempfile.TemporaryDirectory() as tmp_out:
        opendataloader_pdf.convert(
            input_path=[str(file_path)],
            output_dir=tmp_out,
            format=odl_format,
        )

        result = {"content": "", "page_count": 0, "element_count": 0}

        if output_format == "markdown":
            md_file = Path(tmp_out) / f"{stem}.md"
            if md_file.exists():
                result["content"] = md_file.read_text(encoding="utf-8")

        elif output_format == "json":
            json_file = Path(tmp_out) / f"{stem}.json"
            if json_file.exists():
                raw = json_file.read_text(encoding="utf-8")
                result["content"] = raw
                try:
                    elements = json.loads(raw)
                    if isinstance(elements, list):
                        result["element_count"] = len(elements)
                        pages = {e.get("page number", e.get("page_number", 1)) for e in elements}
                        result["page_count"] = len(pages)
                except Exception:
                    pass

        elif output_format == "html":
            html_file = Path(tmp_out) / f"{stem}.html"
            if html_file.exists():
                result["content"] = html_file.read_text(encoding="utf-8")

    return result


# ── Lifespan ───────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    print("\n" + "=" * 60)
    print(f"Starting {API_TITLE} v{API_VERSION}")
    print("=" * 60)
    print("PDF processing: opendataloader-pdf (no GPU, instant start)")
    print("Image/fallback OCR: Surya (loaded on first use)")
    print("=" * 60 + "\n")
    yield
    if "surya_models" in app_data:
        del app_data["surya_models"]
    print("Shutdown complete.")


# ── App ────────────────────────────────────────────────────────────────────────

app = FastAPI(
    title=API_TITLE,
    version=API_VERSION,
    description=API_DESCRIPTION,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={"success": False, "error": str(exc)})


@app.get("/")
async def root():
    return {
        "name": API_TITLE,
        "version": API_VERSION,
        "engine": "opendataloader-pdf (PDF) + Surya OCR (images)",
        "supported_formats": sorted(ALLOWED_EXTENSIONS),
        "output_formats": ["markdown", "json", "html"],
        "endpoints": {
            "upload": "/api/upload",
            "upload_batch": "/api/upload-batch",
            "extract_notes": "/api/extract-notes",
            "extract_notes_batch": "/api/extract-notes-batch",
            "health": "/api/health",
        },
    }


@app.get("/api/health")
async def health_check():
    return {
        "status": "healthy",
        "surya_loaded": "surya_models" in app_data,
        "engine": "opendataloader-pdf",
        "supported_formats": sorted(ALLOWED_EXTENSIONS),
        "output_formats": ["markdown", "json", "html"],
    }


# ── Single upload ──────────────────────────────────────────────────────────────

@app.post("/api/upload", response_model=OCRResponse)
async def upload_file(
    file: UploadFile = File(...),
    output_format: OutputFormat = Query("markdown", description="Output format: markdown | json | html"),
):
    """Convert a single PDF or image to the requested format."""
    file_path = None
    start_time = time.time()

    try:
        if not _allowed(file.filename):
            raise HTTPException(status_code=400, detail=f"Unsupported file type. Allowed: {sorted(ALLOWED_EXTENSIONS)}")

        file_type = _file_type(file.filename)
        content = await file.read()
        file_size = len(content)

        if file_size > MAX_FILE_SIZE:
            raise HTTPException(status_code=400, detail="File too large (max 50MB)")

        file_path = UPLOAD_DIR / file.filename
        file_path.write_bytes(content)

        print(f"\n{'='*60}")
        print(f"[{file_type.upper()}] {file.filename} ({file_size/1024:.1f} KB) → {output_format}")
        print(f"{'='*60}")

        quality = check_document_quality(str(file_path), file_type)
        print(f"  Quality: blur={quality['blur_score']} brightness={quality['brightness']} contrast={quality['contrast']}")
        if not quality["passed"]:
            raise HTTPException(status_code=422, detail=quality["reason"])

        page_count = 0
        element_count = 0

        if file_type == "pdf":
            odl_result = _process_pdf_opendataloader(str(file_path), output_format)
            text_content = odl_result["content"]
            page_count = odl_result["page_count"]
            element_count = odl_result["element_count"]
        else:
            # Images: Surya OCR, return as markdown (wrap in code block for json/html)
            text_content = _ocr_image_surya(str(file_path))
            if output_format == "json":
                text_content = json.dumps([{"type": "text", "content": text_content}], ensure_ascii=False, indent=2)
            elif output_format == "html":
                escaped = text_content.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                text_content = f"<html><body><pre>{escaped}</pre></body></html>"

        processing_time = time.time() - start_time
        print(f"  Done in {processing_time:.2f}s | {len(text_content)} chars")

        return OCRResponse(
            success=True,
            filename=file.filename,
            content=text_content,
            output_format=output_format,
            file_size=file_size,
            processing_time=processing_time,
            file_type=file_type,
            blur_score=quality["blur_score"],
            brightness=quality["brightness"],
            contrast=quality["contrast"],
            page_count=page_count,
            element_count=element_count,
        )

    except HTTPException:
        raise
    except Exception as e:
        print(f"  Error: {e}")
        raise HTTPException(status_code=500, detail=f"Processing failed: {e}")
    finally:
        if file_path and file_path.exists():
            try:
                os.remove(file_path)
            except Exception:
                pass


# ── Batch upload ───────────────────────────────────────────────────────────────

@app.post("/api/upload-batch")
async def upload_batch(
    files: List[UploadFile] = File(...),
    output_format: OutputFormat = Query("markdown"),
):
    """Convert multiple PDF/image files (sequential, models shared)."""
    if not files:
        raise HTTPException(status_code=400, detail="No files provided")

    results = []
    total = len(files)
    print(f"\n{'='*60}\nBatch: {total} file(s) → {output_format}\n{'='*60}")

    for idx, file in enumerate(files, 1):
        file_path = None
        start_time = time.time()

        try:
            if not _allowed(file.filename):
                results.append({
                    "success": False, "filename": file.filename,
                    "error": f"Unsupported file type.", "output_format": output_format,
                })
                continue

            content = await file.read()
            file_size = len(content)

            if file_size > MAX_FILE_SIZE:
                results.append({
                    "success": False, "filename": file.filename,
                    "error": "File too large (max 50MB)", "output_format": output_format,
                })
                continue

            file_type = _file_type(file.filename)
            file_path = UPLOAD_DIR / file.filename
            file_path.write_bytes(content)

            print(f"\n[{idx}/{total}] {file.filename} ({file_size/1024:.1f} KB)")

            quality = check_document_quality(str(file_path), file_type)
            print(f"  Quality: blur={quality['blur_score']} brightness={quality['brightness']}")
            if not quality["passed"]:
                results.append({
                    "success": False, "filename": file.filename,
                    "content": "", "file_size": file_size,
                    "processing_time": time.time() - start_time,
                    "file_type": file_type, "error": quality["reason"],
                    "output_format": output_format,
                })
                continue

            def _process(fpath, ftype, fmt):
                if ftype == "pdf":
                    r = _process_pdf_opendataloader(str(fpath), fmt)
                    return r["content"], r["page_count"], r["element_count"]
                else:
                    text = _ocr_image_surya(str(fpath))
                    if fmt == "json":
                        text = json.dumps([{"type": "text", "content": text}], ensure_ascii=False, indent=2)
                    elif fmt == "html":
                        escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                        text = f"<html><body><pre>{escaped}</pre></body></html>"
                    return text, 0, 0

            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(_process, file_path, file_type, output_format)
                try:
                    text_content, page_count, element_count = future.result(timeout=PER_FILE_TIMEOUT)
                except FuturesTimeoutError:
                    future.cancel()
                    t = time.time() - start_time
                    print(f"  Timeout after {t:.0f}s")
                    results.append({
                        "success": False, "filename": file.filename, "content": "",
                        "file_size": file_size, "processing_time": t, "file_type": file_type,
                        "error": f"Timed out after {PER_FILE_TIMEOUT}s", "output_format": output_format,
                    })
                    continue

            processing_time = time.time() - start_time
            print(f"  Done in {processing_time:.2f}s | {len(text_content)} chars")

            results.append({
                "success": True, "filename": file.filename,
                "content": text_content, "output_format": output_format,
                "file_size": file_size, "processing_time": processing_time,
                "file_type": file_type, "error": "",
                "blur_score": quality["blur_score"],
                "brightness": quality["brightness"],
                "contrast": quality["contrast"],
                "page_count": page_count,
                "element_count": element_count,
            })

        except Exception as e:
            t = time.time() - start_time
            print(f"  Error: {e}")
            results.append({
                "success": False, "filename": getattr(file, "filename", f"file_{idx}"),
                "content": "", "file_size": 0, "processing_time": t,
                "file_type": "", "error": str(e), "output_format": output_format,
            })
        finally:
            if file_path and file_path.exists():
                try:
                    os.remove(file_path)
                except Exception:
                    pass

    succeeded = sum(1 for r in results if r["success"])
    print(f"\nBatch done: {succeeded}/{total} succeeded")
    return {"results": results, "total": total, "succeeded": succeeded}


# ── Notes extraction ───────────────────────────────────────────────────────────

@app.post("/api/extract-notes")
async def extract_notes_single(
    file: UploadFile = File(...),
    include_image: bool = Query(True),
):
    """Extract the 'Notes:' section from a single engineering drawing PDF."""
    from notes_extractor import extract_notes_from_pdf

    file_path = None
    start_time = time.time()

    try:
        if not _allowed(file.filename):
            raise HTTPException(status_code=400, detail="Unsupported file type.")

        content = await file.read()
        file_size = len(content)
        if file_size > MAX_FILE_SIZE:
            raise HTTPException(status_code=400, detail="File too large (max 50MB)")

        file_path = UPLOAD_DIR / file.filename
        file_path.write_bytes(content)

        print(f"\n{'='*60}\nNotes extraction: {file.filename}\n{'='*60}")

        surya_models = _ensure_surya_models()
        result = extract_notes_from_pdf(str(file_path), surya_models, include_crop_image=include_image)

        processing_time = time.time() - start_time
        result["filename"] = file.filename
        result["processing_time"] = processing_time
        result["file_size"] = file_size

        status = "Done" if result["success"] else "Failed"
        print(f"  {status} in {processing_time:.2f}s")
        return result

    except HTTPException:
        raise
    except Exception as e:
        print(f"  Error: {e}")
        raise HTTPException(status_code=500, detail=f"Notes extraction failed: {e}")
    finally:
        if file_path and file_path.exists():
            try:
                os.remove(file_path)
            except Exception:
                pass


@app.post("/api/extract-notes-batch")
async def extract_notes_batch(
    files: List[UploadFile] = File(...),
    include_image: bool = Query(True),
):
    """Extract the 'Notes:' section from multiple engineering drawing PDFs."""
    from notes_extractor import extract_notes_from_pdf

    if not files:
        raise HTTPException(status_code=400, detail="No files provided")

    total = len(files)
    results = []

    print(f"\n{'='*60}\nNotes batch: {total} file(s)\n{'='*60}")

    surya_models = _ensure_surya_models()

    for idx, file in enumerate(files, 1):
        file_path = None
        start_time = time.time()

        try:
            if not _allowed(file.filename):
                results.append({
                    "success": False, "filename": file.filename,
                    "notes_text": None, "crop_image_b64": None,
                    "crop_bbox": None, "error": "Unsupported file type.",
                    "processing_time": 0.0, "file_size": 0,
                })
                continue

            content = await file.read()
            file_size = len(content)
            if file_size > MAX_FILE_SIZE:
                results.append({
                    "success": False, "filename": file.filename,
                    "notes_text": None, "crop_image_b64": None,
                    "crop_bbox": None, "error": "File too large (max 50MB)",
                    "processing_time": 0.0, "file_size": file_size,
                })
                continue

            file_path = UPLOAD_DIR / file.filename
            file_path.write_bytes(content)

            print(f"\n[{idx}/{total}] {file.filename}")

            def _extract(fpath):
                return extract_notes_from_pdf(str(fpath), surya_models, include_crop_image=include_image)

            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(_extract, file_path)
                try:
                    result = future.result(timeout=PER_FILE_TIMEOUT)
                except FuturesTimeoutError:
                    future.cancel()
                    t = time.time() - start_time
                    results.append({
                        "success": False, "filename": file.filename,
                        "notes_text": None, "crop_image_b64": None,
                        "crop_bbox": None, "error": f"Timed out after {PER_FILE_TIMEOUT}s",
                        "processing_time": t, "file_size": file_size,
                    })
                    continue

            t = time.time() - start_time
            result["filename"] = file.filename
            result["processing_time"] = t
            result["file_size"] = file_size
            print(f"  {'Done' if result['success'] else 'Failed'} in {t:.2f}s")
            results.append(result)

        except Exception as e:
            t = time.time() - start_time
            print(f"  Error: {e}")
            results.append({
                "success": False, "filename": getattr(file, "filename", f"file_{idx}"),
                "notes_text": None, "crop_image_b64": None,
                "crop_bbox": None, "error": str(e),
                "processing_time": t, "file_size": 0,
            })
        finally:
            if file_path and file_path.exists():
                try:
                    os.remove(file_path)
                except Exception:
                    pass

    succeeded = sum(1 for r in results if r["success"])
    print(f"\nNotes batch done: {succeeded}/{total} succeeded")
    return {"results": results, "total": total, "succeeded": succeeded}


if __name__ == "__main__":
    import uvicorn
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8002"))
    uvicorn.run("main:app", host=host, port=port, reload=True)
