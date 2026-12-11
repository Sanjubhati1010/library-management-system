"""Services for bulk CSV/Excel book import and printable PDF barcode/QR label sheets."""

import csv
import io
import os
import re

import openpyxl
import qrcode
from django.db import transaction
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from config.cache_utils import invalidate_library_caches
from config.security import sanitize_plain_text

from .models import Book, Category

_ISBN_RE = re.compile(r'^(\d{9}[\dX]|\d{13})$')

SAMPLE_ROWS = [
    ['The Pragmatic Programmer', 'David Thomas, Andrew Hunt', '9780135957059', 'Computer Science', 3, 'Aisle 1 - Shelf A'],
    ['Project Hail Mary', 'Andy Weir', '9780593135204', 'Fiction', 4, 'Aisle 2 - Shelf B'],
    ['A Brief History of Time', 'Stephen Hawking', '9780553380163', 'Science', 2, 'Aisle 4 - Shelf C'],
]


def build_sample_csv_bytes() -> bytes:
    """Return a UTF-8 CSV sample file for bulk book import."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(['title', 'author', 'isbn', 'category', 'copies', 'shelf_location'])
    for row in SAMPLE_ROWS:
        writer.writerow(row)
    return buf.getvalue().encode('utf-8')


def build_sample_xlsx_bytes() -> bytes:
    """Return an XLSX workbook sample file for bulk book import."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Books Import'
    ws.append(['title', 'author', 'isbn', 'category', 'copies', 'shelf_location'])
    for row in SAMPLE_ROWS:
        ws.append(row)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _normalize_header(raw: str | None) -> str:
    key = re.sub(r'[\s_-]+', '_', (raw or '').strip().lower())
    aliases = {
        'book_title': 'title',
        'author_name': 'author',
        'authors': 'author',
        'isbn13': 'isbn',
        'isbn_13': 'isbn',
        'total_copies': 'copies',
        'quantity': 'copies',
        'qty': 'copies',
        'genre': 'category',
        'shelf': 'shelf_location',
        'location': 'shelf_location',
    }
    return aliases.get(key, key)


def _read_spreadsheet_rows(uploaded_file) -> list[dict]:
    """Read raw rows from an uploaded .csv or .xlsx file into dicts."""
    filename = (getattr(uploaded_file, 'name', '') or '').strip()
    ext = os.path.splitext(filename)[1].lower()
    uploaded_file.seek(0)

    if ext == '.csv':
        raw_bytes = uploaded_file.read()
        try:
            text = raw_bytes.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = raw_bytes.decode('latin-1', errors='replace')
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise ValueError('The CSV file appears empty or has no header row.')
        rows = []
        for idx, raw_row in enumerate(reader, start=2):
            norm = {_normalize_header(k): (v or '').strip() for k, v in raw_row.items() if k is not None}
            rows.append({'line': idx, 'data': norm})
        return rows

    if ext == '.xlsx':
        wb = openpyxl.load_workbook(uploaded_file, read_only=True, data_only=True)
        ws = wb.active
        iter_rows = list(ws.iter_rows(values_only=True))
        wb.close()
        if not iter_rows:
            raise ValueError('The Excel workbook is empty.')
        headers = [_normalize_header(str(h) if h is not None else '') for h in iter_rows[0]]
        rows = []
        for idx, vals in enumerate(iter_rows[1:], start=2):
            if all(v is None or str(v).strip() == '' for v in vals):
                continue
            norm = {}
            for col_idx, header in enumerate(headers):
                if not header:
                    continue
                val = vals[col_idx] if col_idx < len(vals) else ''
                norm[header] = '' if val is None else str(val).strip()
            rows.append({'line': idx, 'data': norm})
        return rows

    raise ValueError('Unsupported file format. Please upload a .csv or .xlsx file.')


def parse_and_validate_bulk_import(uploaded_file) -> dict:
    """Parse CSV/XLSX rows, validate fields, and return preview summary + valid row payloads."""
    raw_rows = _read_spreadsheet_rows(uploaded_file)
    if not raw_rows:
        raise ValueError('No data rows found below the header row.')

    existing_isbns = set(Book.objects.values_list('isbn', flat=True))
    seen_in_file: set[str] = set()
    preview_rows: list[dict] = []
    valid_rows: list[dict] = []

    for item in raw_rows:
        line_no = item['line']
        raw = item['data']
        title = sanitize_plain_text(raw.get('title', ''), allow_newlines=False)[:255]
        author = sanitize_plain_text(raw.get('author', ''), allow_newlines=False)[:255]
        raw_isbn = raw.get('isbn', '')
        clean_isbn = re.sub(r'[\s-]+', '', raw_isbn).upper()
        category_name = sanitize_plain_text(raw.get('category', ''), allow_newlines=False)[:120]
        shelf_location = sanitize_plain_text(raw.get('shelf_location', ''), allow_newlines=False)[:100]
        raw_copies = raw.get('copies', '')

        errors: list[str] = []
        if not title:
            errors.append('Title is required.')
        if not author:
            errors.append('Author is required.')
        if not clean_isbn or not _ISBN_RE.match(clean_isbn):
            errors.append('Invalid ISBN (must be 10 or 13 digits).')
        elif clean_isbn in seen_in_file:
            errors.append(f'Duplicate ISBN {clean_isbn} inside this file.')
        else:
            seen_in_file.add(clean_isbn)

        copies_int = None
        if raw_copies == '':
            copies_int = 1
        else:
            try:
                copies_val = int(float(raw_copies))
                if copies_val < 1 or copies_val > 500:
                    errors.append('Copies must be between 1 and 500.')
                else:
                    copies_int = copies_val
            except (ValueError, TypeError):
                errors.append('Copies must be a whole number.')

        is_existing = bool(clean_isbn and clean_isbn in existing_isbns)
        preview_rows.append({
            'line': line_no,
            'title': title or raw.get('title', ''),
            'author': author or raw.get('author', ''),
            'isbn': clean_isbn or raw_isbn,
            'category': category_name or 'Uncategorized',
            'copies': copies_int if copies_int is not None else raw_copies,
            'shelf_location': shelf_location,
            'is_valid': len(errors) == 0,
            'is_existing': is_existing,
            'errors': errors,
        })

        if not errors:
            valid_rows.append({
                'title': title,
                'author': author,
                'isbn': clean_isbn,
                'category': category_name,
                'copies': copies_int,
                'shelf_location': shelf_location,
            })

    return {
        'total_count': len(preview_rows),
        'valid_count': len(valid_rows),
        'error_count': len(preview_rows) - len(valid_rows),
        'preview_rows': preview_rows,
        'valid_rows': valid_rows,
    }


def execute_bulk_import(valid_rows: list[dict], actor=None) -> tuple[int, int]:
    """Commit validated book rows inside a transaction; return (created_count, updated_count)."""
    created_count = 0
    updated_count = 0
    cat_cache = {c.name.lower(): c for c in Category.objects.all()}

    with transaction.atomic():
        for row in valid_rows:
            cat_obj = None
            cat_name = (row.get('category') or '').strip()
            if cat_name:
                key = cat_name.lower()
                if key not in cat_cache:
                    cat_cache[key], _ = Category.objects.get_or_create(name=cat_name)
                cat_obj = cat_cache[key]

            existing = Book.objects.select_for_update().filter(isbn=row['isbn']).first()
            copies = max(1, int(row['copies']))
            if existing is not None:
                existing.total_copies += copies
                existing.available_copies += copies
                update_fields = ['total_copies', 'available_copies']
                if row.get('shelf_location') and not existing.shelf_location:
                    existing.shelf_location = row['shelf_location']
                    update_fields.append('shelf_location')
                if cat_obj is not None and existing.category_id is None:
                    existing.category = cat_obj
                    update_fields.append('category')
                existing.save(update_fields=update_fields)
                updated_count += 1
            else:
                Book.objects.create(
                    title=row['title'],
                    author=row['author'],
                    isbn=row['isbn'],
                    category=cat_obj,
                    shelf_location=row.get('shelf_location', ''),
                    total_copies=copies,
                    available_copies=copies,
                )
                created_count += 1

    invalidate_library_caches()
    return created_count, updated_count


def render_barcode_labels_pdf(books: list[Book]) -> bytes:
    """Render printable A4 sheet of QR/ISBN book labels (3 columns x 6 rows per page)."""
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    page_w, page_h = A4

    margin_x = 12 * mm
    margin_y = 14 * mm
    cols = 3
    rows_per_page = 6
    gap_x = 5 * mm
    gap_y = 4 * mm

    label_w = (page_w - 2 * margin_x - (cols - 1) * gap_x) / cols
    label_h = (page_h - 2 * margin_y - (rows_per_page - 1) * gap_y) / rows_per_page
    per_page = cols * rows_per_page

    def _draw_header(page_num: int):
        pdf.setFont('Helvetica-Bold', 9)
        pdf.setFillColor(colors.HexColor('#333333'))
        pdf.drawString(margin_x, page_h - 9 * mm, f'LibraryHub — Printable Book Labels (Page {page_num})')

    _draw_header(1)

    for idx, book in enumerate(books):
        if idx > 0 and idx % per_page == 0:
            pdf.showPage()
            _draw_header((idx // per_page) + 1)

        pos = idx % per_page
        col = pos % cols
        row = pos // cols

        x = margin_x + col * (label_w + gap_x)
        y = page_h - margin_y - (row + 1) * label_h - row * gap_y

        # Cut guide card border
        pdf.setStrokeColor(colors.HexColor('#BBBBBB'))
        pdf.setLineWidth(0.75)
        pdf.roundRect(x, y, label_w, label_h, 3, stroke=1, fill=0)

        # Generate crisp QR encoding ISBN
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=6,
            border=1,
        )
        qr.add_data(book.isbn)
        qr.make(fit=True)
        qr_img = qr.make_image(fill_color='#111111', back_color='#FFFFFF').convert('RGB')
        qr_buf = io.BytesIO()
        qr_img.save(qr_buf, format='PNG')
        qr_buf.seek(0)

        qr_size = min(label_h - 6 * mm, 24 * mm)
        pdf.drawImage(
            ImageReader(qr_buf),
            x + 3 * mm,
            y + (label_h - qr_size) / 2,
            width=qr_size,
            height=qr_size,
            mask='auto',
        )

        # Book text block on right
        text_x = x + qr_size + 5 * mm
        max_chars = 22
        title_line1 = (book.title or '')[:max_chars]
        title_line2 = (book.title or '')[max_chars:max_chars * 2]

        pdf.setFillColor(colors.HexColor('#111111'))
        pdf.setFont('Helvetica-Bold', 8)
        pdf.drawString(text_x, y + label_h - 7 * mm, title_line1)
        if title_line2:
            pdf.drawString(text_x, y + label_h - 11 * mm, title_line2)

        pdf.setFillColor(colors.HexColor('#444444'))
        pdf.setFont('Courier-Bold', 7.5)
        pdf.drawString(text_x, y + 10.5 * mm, f'ISBN: {book.isbn}')

        pdf.setFont('Helvetica', 7)
        shelf = (book.shelf_location or 'General Stacks')[:24]
        pdf.drawString(text_x, y + 5.5 * mm, shelf)

    pdf.save()
    return buffer.getvalue()
