# CAD OCR opdata

PDF / Image OCR service for engineering drawings. Converts PDFs and images to Markdown, JSON, or HTML, and extracts the **Notes** section from CAD drawings.

- **Backend**: FastAPI + opendataloader-pdf (fast, no GPU) + Surya OCR (fallback for scanned/image files)
- **Frontend**: React 18 + Vite + Tailwind CSS

---

## Features

| Feature | Details |
|---|---|
| PDF → Markdown / JSON / HTML | XY-Cut++ reading order, bounding boxes, ~0.05 s/page |
| Image OCR | Surya detection + recognition (JPG, PNG, TIFF, …) |
| Notes extraction | Locates and crops the *Notes:* section in engineering drawings |
| Batch processing | Upload multiple files in one request |
| Quality check | Blur / brightness / contrast pre-screening |

---

## Project Structure

```
.
├── backend/
│   ├── main.py               # FastAPI app & API endpoints
│   ├── notes_extractor.py    # Notes section extraction logic
│   ├── quality_checker.py    # Document quality pre-screening
│   ├── requirements.txt
│   └── .env.example          # Copy to .env and fill in values
└── frontend/
    ├── src/
    │   ├── App.jsx
    │   ├── main.jsx
    │   └── index.css
    ├── index.html
    └── package.json
```

---

## Getting Started

### Backend

```bash
cd backend

# Create and activate virtual environment
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Configure environment
cp .env.example .env
# Edit .env as needed

# Start the server
python main.py
# API available at http://localhost:8002
```

### Frontend

```bash
cd frontend
npm install
npm run dev
# UI available at http://localhost:5173
```

---

## API Endpoints

| Method | Path | Description |
|---|---|---|
| GET | `/` | Service info |
| GET | `/api/health` | Health check |
| POST | `/api/upload` | Convert single PDF or image |
| POST | `/api/upload-batch` | Convert multiple files |
| POST | `/api/extract-notes` | Extract Notes section from a drawing |
| POST | `/api/extract-notes-batch` | Extract Notes from multiple drawings |

### Query Parameters (`/api/upload`, `/api/upload-batch`)

| Parameter | Values | Default |
|---|---|---|
| `output_format` | `markdown` \| `json` \| `html` | `markdown` |

### Supported Input Formats

`.pdf` `.jpg` `.jpeg` `.png` `.gif` `.webp` `.bmp` `.tiff` `.tif`

---

## Environment Variables

Create `backend/.env` (see `.env.example`):

```ini
HOST=0.0.0.0
PORT=8002
# Comma-separated allowed CORS origins (leave empty for defaults)
CORS_ORIGINS=
```

---

## Requirements

- Python 3.10+
- Java 11+ (required by opendataloader-pdf)
- Node.js 18+
