import os
import uuid
import tempfile
import shutil
from flask import Flask, render_template, request, send_file, flash, redirect, url_for, jsonify, after_this_request
from werkzeug.utils import secure_filename
import pikepdf
from PyPDF2 import PdfMerger, PdfReader, PdfWriter
from PIL import Image
from reportlab.lib.pagesizes import letter, A4
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib import colors
from reportlab.lib.units import inch

app = Flask(__name__)
app.secret_key = os.urandom(32)

UPLOAD_FOLDER = os.path.join(tempfile.gettempdir(), 'pdf_tools_uploads')
OUTPUT_FOLDER = os.path.join(tempfile.gettempdir(), 'pdf_tools_output')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(OUTPUT_FOLDER, exist_ok=True)

ALLOWED_PDF = {'pdf'}
ALLOWED_WORD = {'docx'}
ALLOWED_EXCEL = {'xlsx', 'xls'}
MAX_CONTENT_LENGTH = 50 * 1024 * 1024  # 50MB

app.config['MAX_CONTENT_LENGTH'] = MAX_CONTENT_LENGTH


def allowed_file(filename, allowed_extensions):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in allowed_extensions


def unique_filename(filename):
    name, ext = os.path.splitext(secure_filename(filename))
    return f"{name}_{uuid.uuid4().hex[:8]}{ext}"


# ─── Routes ───────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    return render_template('index.html')


# ─── 1. PDF Compression ──────────────────────────────────────────────────────

@app.route('/compress', methods=['GET', 'POST'])
def compress():
    if request.method == 'GET':
        return render_template('compress.html')

    if 'file' not in request.files:
        flash('No file selected', 'error')
        return redirect(url_for('compress'))

    file = request.files['file']
    if file.filename == '' or not allowed_file(file.filename, ALLOWED_PDF):
        flash('Please upload a valid PDF file', 'error')
        return redirect(url_for('compress'))

    quality = request.form.get('quality', 'medium')

    input_path = os.path.join(UPLOAD_FOLDER, unique_filename(file.filename))
    file.save(input_path)

    output_name = f"compressed_{secure_filename(file.filename)}"
    output_path = os.path.join(OUTPUT_FOLDER, unique_filename(output_name))

    try:
        original_size = os.path.getsize(input_path)

        with pikepdf.open(input_path) as pdf:
            # Compression settings based on quality
            if quality == 'low':
                # Maximum compression
                pdf.save(output_path, recompress_flate=True, object_stream_mode=pikepdf.ObjectStreamMode.generate)
            elif quality == 'high':
                # Light compression
                pdf.save(output_path, object_stream_mode=pikepdf.ObjectStreamMode.generate)
            else:
                # Medium compression (default)
                pdf.save(output_path, recompress_flate=True, object_stream_mode=pikepdf.ObjectStreamMode.generate)

            # Also compress images if quality allows
            if quality in ('low', 'medium'):
                _compress_images_in_pdf(input_path, output_path, quality)

        compressed_size = os.path.getsize(output_path)
        reduction = round((1 - compressed_size / original_size) * 100, 1) if original_size > 0 else 0

        @after_this_request
        def cleanup_output(response):
            _cleanup(output_path)
            return response

        return send_file(
            output_path,
            as_attachment=True,
            download_name=f"compressed_{secure_filename(file.filename)}",
            mimetype='application/pdf'
        )
    except Exception as e:
        flash(f'Compression failed: {str(e)}', 'error')
        return redirect(url_for('compress'))
    finally:
        _cleanup(input_path)


def _compress_images_in_pdf(input_path, output_path, quality):
    """Re-compress images inside the PDF."""
    quality_map = {'low': 30, 'medium': 50, 'high': 80}
    jpeg_quality = quality_map.get(quality, 50)

    try:
        with pikepdf.open(output_path, allow_overwriting_input=True) as pdf:
            for page in pdf.pages:
                if '/Resources' not in page:
                    continue
                resources = page['/Resources']
                if '/XObject' not in resources:
                    continue
                xobjects = resources['/XObject']
                for key in xobjects:
                    xobj = xobjects[key]
                    if not isinstance(xobj, pikepdf.Stream):
                        continue
                    if xobj.get('/Subtype') != pikepdf.Name('/Image'):
                        continue
                    try:
                        raw = xobj.read_raw_bytes()
                        pil_image = Image.open(pikepdf.PdfImage(xobj).as_pil_image().fp) if hasattr(pikepdf.PdfImage(xobj).as_pil_image(), 'fp') else pikepdf.PdfImage(xobj).as_pil_image()
                        if pil_image.mode in ('RGBA', 'P'):
                            pil_image = pil_image.convert('RGB')
                        img_buffer = tempfile.NamedTemporaryFile(suffix='.jpg', delete=False)
                        pil_image.save(img_buffer.name, 'JPEG', quality=jpeg_quality, optimize=True)
                        # Only replace if smaller
                        if os.path.getsize(img_buffer.name) < len(raw):
                            with open(img_buffer.name, 'rb') as f:
                                xobj.write(f.read(), filter=pikepdf.Name('/DCTDecode'))
                        os.unlink(img_buffer.name)
                    except Exception:
                        continue
            pdf.save(output_path)
    except Exception:
        pass  # Fall back to basic compression already done


# ─── 2. PDF Merging ──────────────────────────────────────────────────────────

@app.route('/merge', methods=['GET', 'POST'])
def merge():
    if request.method == 'GET':
        return render_template('merge.html')

    files = request.files.getlist('files')
    if not files or len(files) < 2:
        flash('Please upload at least 2 PDF files to merge', 'error')
        return redirect(url_for('merge'))

    saved_files = []
    try:
        merger = PdfMerger()
        for f in files:
            if f.filename == '' or not allowed_file(f.filename, ALLOWED_PDF):
                continue
            path = os.path.join(UPLOAD_FOLDER, unique_filename(f.filename))
            f.save(path)
            saved_files.append(path)
            merger.append(path)

        if len(saved_files) < 2:
            flash('Please upload at least 2 valid PDF files', 'error')
            return redirect(url_for('merge'))

        output_path = os.path.join(OUTPUT_FOLDER, unique_filename('merged.pdf'))
        merger.write(output_path)
        merger.close()

        @after_this_request
        def cleanup_output(response):
            _cleanup(output_path)
            return response

        return send_file(output_path, as_attachment=True, download_name='merged.pdf', mimetype='application/pdf')
    except Exception as e:
        flash(f'Merge failed: {str(e)}', 'error')
        return redirect(url_for('merge'))
    finally:
        for p in saved_files:
            _cleanup(p)


# ─── 3. PDF Editing (full visual editor) ──────────────────────────────────────

@app.route('/edit', methods=['GET'])
def edit():
    return render_template('edit.html')


@app.route('/edit/upload', methods=['POST'])
def edit_upload():
    """Upload a PDF and return a URL the browser can fetch for PDF.js rendering."""
    if 'file' not in request.files:
        return jsonify({'error': 'No file selected'}), 400

    file = request.files['file']
    if file.filename == '' or not allowed_file(file.filename, ALLOWED_PDF):
        return jsonify({'error': 'Please upload a valid PDF file'}), 400

    safe_name = unique_filename(file.filename)
    save_path = os.path.join(UPLOAD_FOLDER, safe_name)
    file.save(save_path)

    return jsonify({
        'url': url_for('edit_serve_file', filename=safe_name),
        'filename': secure_filename(file.filename),
    })


@app.route('/edit/file/<filename>')
def edit_serve_file(filename):
    """Serve an uploaded file back to the browser (for PDF.js)."""
    safe = secure_filename(filename)
    path = os.path.join(UPLOAD_FOLDER, safe)
    if not os.path.isfile(path):
        return 'Not found', 404
    return send_file(path, mimetype='application/pdf')


@app.route('/edit/save', methods=['POST'])
def edit_save():
    """
    Receive the original PDF + JSON annotations from the browser,
    burn annotations into real PDF objects and return the new file.
    """
    if 'file' not in request.files:
        return jsonify({'error': 'No PDF attached'}), 400

    pdf_file = request.files['file']
    annotations_raw = request.form.get('annotations', '[]')

    import json
    try:
        annotations = json.loads(annotations_raw)
    except (json.JSONDecodeError, TypeError):
        return jsonify({'error': 'Invalid annotations data'}), 400

    input_path = os.path.join(UPLOAD_FOLDER, unique_filename(pdf_file.filename))
    pdf_file.save(input_path)

    output_path = os.path.join(OUTPUT_FOLDER, unique_filename('edited.pdf'))

    try:
        _burn_annotations(input_path, output_path, annotations)

        @after_this_request
        def cleanup_output(response):
            _cleanup(output_path)
            return response

        return send_file(output_path, as_attachment=True,
                         download_name='edited.pdf', mimetype='application/pdf')
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        _cleanup(input_path)


def _burn_annotations(input_path, output_path, annotations):
    """Render annotations (text, shapes, images, drawings) onto PDF pages."""
    import io, base64, math
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.lib.utils import ImageReader

    reader = PdfReader(input_path)
    writer = PdfWriter()

    # Group annotations by page
    by_page = {}
    for ann in annotations:
        pg = ann.get('page', 0)
        by_page.setdefault(pg, []).append(ann)

    for i, page in enumerate(reader.pages):
        page_box = page.mediabox
        pw = float(page_box.width)
        ph = float(page_box.height)

        page_annotations = by_page.get(i, [])
        if not page_annotations:
            writer.add_page(page)
            continue

        # Build an overlay with ReportLab
        buf = io.BytesIO()
        c = rl_canvas.Canvas(buf, pagesize=(pw, ph))

        for ann in page_annotations:
            kind = ann.get('type')
            # All coords come in as fractions of the page (0..1)
            if kind == 'text':
                _draw_text_annotation(c, ann, pw, ph)
            elif kind == 'rect':
                _draw_rect_annotation(c, ann, pw, ph)
            elif kind == 'ellipse':
                _draw_ellipse_annotation(c, ann, pw, ph)
            elif kind == 'line':
                _draw_line_annotation(c, ann, pw, ph)
            elif kind == 'arrow':
                _draw_arrow_annotation(c, ann, pw, ph)
            elif kind == 'freehand':
                _draw_freehand_annotation(c, ann, pw, ph)
            elif kind == 'highlight':
                _draw_highlight_annotation(c, ann, pw, ph)
            elif kind == 'image':
                _draw_image_annotation(c, ann, pw, ph)

        c.save()
        buf.seek(0)

        overlay_reader = PdfReader(buf)
        page.merge_page(overlay_reader.pages[0])
        writer.add_page(page)

    with open(output_path, 'wb') as f:
        writer.write(f)


def _hex_to_rgb(hex_color):
    """Convert '#rrggbb' to (r, g, b) floats 0-1."""
    h = hex_color.lstrip('#')
    if len(h) == 3:
        h = ''.join(c * 2 for c in h)
    return tuple(int(h[i:i+2], 16) / 255.0 for i in (0, 2, 4))


def _draw_text_annotation(c, ann, pw, ph):
    x = ann['x'] * pw
    y = ph - ann['y'] * ph  # PDF y is bottom-up
    size = ann.get('fontSize', 16)
    color = _hex_to_rgb(ann.get('color', '#000000'))
    bold = ann.get('bold', False)
    italic = ann.get('italic', False)
    font = 'Helvetica'
    if bold and italic:
        font = 'Helvetica-BoldOblique'
    elif bold:
        font = 'Helvetica-Bold'
    elif italic:
        font = 'Helvetica-Oblique'
    c.setFont(font, size)
    c.setFillColorRGB(*color)
    # Handle multi-line
    for j, line in enumerate(ann.get('text', '').split('\n')):
        c.drawString(x, y - j * (size * 1.2), line)


def _draw_rect_annotation(c, ann, pw, ph):
    x = ann['x'] * pw
    y = ph - ann['y'] * ph
    w = ann['w'] * pw
    h = ann['h'] * ph
    color = _hex_to_rgb(ann.get('color', '#000000'))
    lw = ann.get('lineWidth', 2)
    fill = ann.get('fill', '')
    c.setStrokeColorRGB(*color)
    c.setLineWidth(lw)
    if fill:
        fc = _hex_to_rgb(fill)
        c.setFillColorRGB(*fc)
        c.rect(x, y - h, w, h, stroke=1, fill=1)
    else:
        c.rect(x, y - h, w, h, stroke=1, fill=0)


def _draw_ellipse_annotation(c, ann, pw, ph):
    x = ann['x'] * pw
    y = ph - ann['y'] * ph
    w = ann['w'] * pw
    h = ann['h'] * ph
    color = _hex_to_rgb(ann.get('color', '#000000'))
    lw = ann.get('lineWidth', 2)
    fill = ann.get('fill', '')
    c.setStrokeColorRGB(*color)
    c.setLineWidth(lw)
    if fill:
        fc = _hex_to_rgb(fill)
        c.setFillColorRGB(*fc)
        c.ellipse(x, y - h, x + w, y, stroke=1, fill=1)
    else:
        c.ellipse(x, y - h, x + w, y, stroke=1, fill=0)


def _draw_line_annotation(c, ann, pw, ph):
    x1 = ann['x1'] * pw
    y1 = ph - ann['y1'] * ph
    x2 = ann['x2'] * pw
    y2 = ph - ann['y2'] * ph
    color = _hex_to_rgb(ann.get('color', '#000000'))
    lw = ann.get('lineWidth', 2)
    c.setStrokeColorRGB(*color)
    c.setLineWidth(lw)
    c.line(x1, y1, x2, y2)


def _draw_arrow_annotation(c, ann, pw, ph):
    import math
    x1 = ann['x1'] * pw
    y1 = ph - ann['y1'] * ph
    x2 = ann['x2'] * pw
    y2 = ph - ann['y2'] * ph
    color = _hex_to_rgb(ann.get('color', '#000000'))
    lw = ann.get('lineWidth', 2)
    c.setStrokeColorRGB(*color)
    c.setFillColorRGB(*color)
    c.setLineWidth(lw)
    c.line(x1, y1, x2, y2)
    # Arrowhead
    angle = math.atan2(y2 - y1, x2 - x1)
    hl = 12
    c.beginPath()
    c.moveTo(x2, y2)
    c.lineTo(x2 - hl * math.cos(angle - 0.4), y2 - hl * math.sin(angle - 0.4))
    c.lineTo(x2 - hl * math.cos(angle + 0.4), y2 - hl * math.sin(angle + 0.4))
    c.closePath()
    c.drawPath(fill=1, stroke=0)


def _draw_freehand_annotation(c, ann, pw, ph):
    points = ann.get('points', [])
    if len(points) < 2:
        return
    color = _hex_to_rgb(ann.get('color', '#000000'))
    lw = ann.get('lineWidth', 2)
    c.setStrokeColorRGB(*color)
    c.setLineWidth(lw)
    c.setLineCap(1)  # round
    c.setLineJoin(1)
    p = c.beginPath()
    p.moveTo(points[0][0] * pw, ph - points[0][1] * ph)
    for pt in points[1:]:
        p.lineTo(pt[0] * pw, ph - pt[1] * ph)
    c.drawPath(p, fill=0, stroke=1)


def _draw_highlight_annotation(c, ann, pw, ph):
    x = ann['x'] * pw
    y = ph - ann['y'] * ph
    w = ann['w'] * pw
    h = ann['h'] * ph
    color = _hex_to_rgb(ann.get('color', '#FFFF00'))
    c.saveState()
    c.setFillColorRGB(*color, alpha=0.35)
    c.rect(x, y - h, w, h, stroke=0, fill=1)
    c.restoreState()


def _draw_image_annotation(c, ann, pw, ph):
    import base64, io
    from reportlab.lib.utils import ImageReader
    data = ann.get('data', '')
    if not data:
        return
    # data is a base64 data-url
    if ',' in data:
        data = data.split(',', 1)[1]
    img_bytes = base64.b64decode(data)
    img = ImageReader(io.BytesIO(img_bytes))
    x = ann['x'] * pw
    y = ph - ann['y'] * ph
    w = ann['w'] * pw
    h = ann['h'] * ph
    c.drawImage(img, x, y - h, w, h, mask='auto')


# ─── 4. Word to PDF ──────────────────────────────────────────────────────────

@app.route('/word-to-pdf', methods=['GET', 'POST'])
def word_to_pdf():
    if request.method == 'GET':
        return render_template('word_to_pdf.html')

    if 'file' not in request.files:
        flash('No file selected', 'error')
        return redirect(url_for('word_to_pdf'))

    file = request.files['file']
    if file.filename == '' or not allowed_file(file.filename, ALLOWED_WORD):
        flash('Please upload a valid .docx file', 'error')
        return redirect(url_for('word_to_pdf'))

    input_path = os.path.join(UPLOAD_FOLDER, unique_filename(file.filename))
    file.save(input_path)

    try:
        from docx import Document as DocxDocument
        doc = DocxDocument(input_path)

        output_name = secure_filename(file.filename).rsplit('.', 1)[0] + '.pdf'
        output_path = os.path.join(OUTPUT_FOLDER, unique_filename(output_name))

        pdf_doc = SimpleDocTemplate(output_path, pagesize=A4,
                                     leftMargin=72, rightMargin=72,
                                     topMargin=72, bottomMargin=72)
        styles = getSampleStyleSheet()
        story = []

        for para in doc.paragraphs:
            text = para.text.strip()
            if not text:
                story.append(Spacer(1, 12))
                continue

            style_name = 'Normal'
            if para.style and para.style.name:
                if 'Heading 1' in para.style.name:
                    style_name = 'Heading1'
                elif 'Heading 2' in para.style.name:
                    style_name = 'Heading2'
                elif 'Heading 3' in para.style.name:
                    style_name = 'Heading3'

            story.append(Paragraph(text, styles[style_name]))

        if not story:
            story.append(Paragraph("(Empty document)", styles['Normal']))

        pdf_doc.build(story)

        @after_this_request
        def cleanup_output(response):
            _cleanup(output_path)
            return response

        return send_file(output_path, as_attachment=True, download_name=output_name, mimetype='application/pdf')
    except Exception as e:
        flash(f'Conversion failed: {str(e)}', 'error')
        return redirect(url_for('word_to_pdf'))
    finally:
        _cleanup(input_path)


# ─── 5. PDF to Word ──────────────────────────────────────────────────────────

@app.route('/pdf-to-word', methods=['GET', 'POST'])
def pdf_to_word():
    if request.method == 'GET':
        return render_template('pdf_to_word.html')

    if 'file' not in request.files:
        flash('No file selected', 'error')
        return redirect(url_for('pdf_to_word'))

    file = request.files['file']
    if file.filename == '' or not allowed_file(file.filename, ALLOWED_PDF):
        flash('Please upload a valid PDF file', 'error')
        return redirect(url_for('pdf_to_word'))

    input_path = os.path.join(UPLOAD_FOLDER, unique_filename(file.filename))
    file.save(input_path)

    try:
        from pdf2docx import Converter

        output_name = secure_filename(file.filename).rsplit('.', 1)[0] + '.docx'
        output_path = os.path.join(OUTPUT_FOLDER, unique_filename(output_name))

        cv = Converter(input_path)
        cv.convert(output_path)
        cv.close()

        @after_this_request
        def cleanup_output(response):
            _cleanup(output_path)
            return response

        return send_file(output_path, as_attachment=True, download_name=output_name,
                         mimetype='application/vnd.openxmlformats-officedocument.wordprocessingml.document')
    except Exception as e:
        flash(f'Conversion failed: {str(e)}', 'error')
        return redirect(url_for('pdf_to_word'))
    finally:
        _cleanup(input_path)


# ─── 6. Excel to PDF ─────────────────────────────────────────────────────────

@app.route('/excel-to-pdf', methods=['GET', 'POST'])
def excel_to_pdf():
    if request.method == 'GET':
        return render_template('excel_to_pdf.html')

    if 'file' not in request.files:
        flash('No file selected', 'error')
        return redirect(url_for('excel_to_pdf'))

    file = request.files['file']
    if file.filename == '' or not allowed_file(file.filename, ALLOWED_EXCEL):
        flash('Please upload a valid .xlsx or .xls file', 'error')
        return redirect(url_for('excel_to_pdf'))

    input_path = os.path.join(UPLOAD_FOLDER, unique_filename(file.filename))
    file.save(input_path)

    try:
        import openpyxl

        wb = openpyxl.load_workbook(input_path, data_only=True)

        output_name = secure_filename(file.filename).rsplit('.', 1)[0] + '.pdf'
        output_path = os.path.join(OUTPUT_FOLDER, unique_filename(output_name))

        pdf_doc = SimpleDocTemplate(output_path, pagesize=A4,
                                     leftMargin=36, rightMargin=36,
                                     topMargin=36, bottomMargin=36)
        styles = getSampleStyleSheet()
        story = []

        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            story.append(Paragraph(f"Sheet: {sheet_name}", styles['Heading2']))
            story.append(Spacer(1, 12))

            data = []
            for row in ws.iter_rows(values_only=True):
                data.append([str(cell) if cell is not None else '' for cell in row])

            if data:
                col_count = max(len(row) for row in data) if data else 1
                available_width = A4[0] - 72
                col_width = available_width / col_count if col_count else available_width

                table = Table(data, colWidths=[col_width] * col_count)
                table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#4A90D9')),
                    ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 8),
                    ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
                    ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
                    ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.whitesmoke, colors.white]),
                ]))
                story.append(table)
            story.append(Spacer(1, 24))

        if not story:
            story.append(Paragraph("(Empty workbook)", styles['Normal']))

        pdf_doc.build(story)

        @after_this_request
        def cleanup_output(response):
            _cleanup(output_path)
            return response

        return send_file(output_path, as_attachment=True, download_name=output_name, mimetype='application/pdf')
    except Exception as e:
        flash(f'Conversion failed: {str(e)}', 'error')
        return redirect(url_for('excel_to_pdf'))
    finally:
        _cleanup(input_path)


# ─── 7. PDF to Excel ─────────────────────────────────────────────────────────

@app.route('/pdf-to-excel', methods=['GET', 'POST'])
def pdf_to_excel():
    if request.method == 'GET':
        return render_template('pdf_to_excel.html')

    if 'file' not in request.files:
        flash('No file selected', 'error')
        return redirect(url_for('pdf_to_excel'))

    file = request.files['file']
    if file.filename == '' or not allowed_file(file.filename, ALLOWED_PDF):
        flash('Please upload a valid PDF file', 'error')
        return redirect(url_for('pdf_to_excel'))

    input_path = os.path.join(UPLOAD_FOLDER, unique_filename(file.filename))
    file.save(input_path)

    try:
        import openpyxl
        from PyPDF2 import PdfReader as Pdf2Reader

        reader = Pdf2Reader(input_path)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Extracted Text"

        row_num = 1
        for i, page in enumerate(reader.pages):
            text = page.extract_text()
            if text:
                for line in text.split('\n'):
                    line = line.strip()
                    if line:
                        # Try to split by common delimiters
                        cells = _smart_split(line)
                        for col_num, cell_val in enumerate(cells, 1):
                            ws.cell(row=row_num, column=col_num, value=cell_val)
                        row_num += 1

        output_name = secure_filename(file.filename).rsplit('.', 1)[0] + '.xlsx'
        output_path = os.path.join(OUTPUT_FOLDER, unique_filename(output_name))
        wb.save(output_path)

        @after_this_request
        def cleanup_output(response):
            _cleanup(output_path)
            return response

        return send_file(output_path, as_attachment=True, download_name=output_name,
                         mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    except Exception as e:
        flash(f'Conversion failed: {str(e)}', 'error')
        return redirect(url_for('pdf_to_excel'))
    finally:
        _cleanup(input_path)


def _smart_split(line):
    """Try to split a text line into cells by detecting table-like structure."""
    # Try tab-separated first
    if '\t' in line:
        return [c.strip() for c in line.split('\t')]
    # Try multiple spaces (common in PDF tables)
    import re
    parts = re.split(r'\s{2,}', line)
    if len(parts) > 1:
        return [p.strip() for p in parts]
    return [line]


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _cleanup(*paths):
    for p in paths:
        try:
            if os.path.exists(p):
                os.remove(p)
        except Exception:
            pass


# ─── Main ─────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    app.run(debug=True, port=5000, use_reloader=False)
