# PDF Tools

A web-based all-in-one PDF toolkit built with Flask. Compress, merge, edit, and convert documents right in your browser.

## Features

- **Compress PDF** — Reduce file size with low, medium, or high compression settings
- **Merge PDFs** — Combine multiple PDFs into a single document
- **Edit PDF** — Extract, rotate, or delete pages
- **Word to PDF** — Convert `.docx` files to PDF
- **PDF to Word** — Convert PDF files to editable `.docx`
- **Excel to PDF** — Convert spreadsheets to formatted PDFs
- **PDF to Excel** — Extract tables from PDFs into Excel

## Setup

```bash
# Clone the repo
git clone https://github.com/adnanafzalbhatti/pdf-tools.git
cd pdf-tools

# Create a virtual environment
python -m venv .venv
.venv\Scripts\activate  # Windows
# source .venv/bin/activate  # macOS/Linux

# Install dependencies
pip install -r requirements.txt
```

## Usage

```bash
python app.py
```

Then open http://localhost:5000 in your browser.

## Requirements

- Python 3.8+
- Java Runtime (required by `tabula-py` for PDF to Excel conversion)
