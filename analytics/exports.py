import csv
from io import BytesIO
from xml.sax.saxutils import escape

from django.db.models import Count
from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from catalog.models import Book
from circulation.models import Issue


def get_overdue_export_dataset() -> tuple[list[str], list[list]]:
    """Build headers and rows for currently overdue issues."""
    today = timezone.localdate()
    issues = (
        Issue.objects.filter(return_date__isnull=True, due_date__lt=today)
        .select_related('book', 'member')
        .order_by('due_date', 'id')
    )
    headers = [
        'Book Title',
        'ISBN',
        'Member Name',
        'Member Code',
        'Issue Date',
        'Due Date',
        'Days Overdue',
        'Estimated Fine (Rs)',
    ]
    rows = [
        [
            issue.book.title,
            issue.book.isbn,
            issue.member.get_full_name() or issue.member.username,
            issue.member.member_code or '',
            issue.issue_date.isoformat(),
            issue.due_date.isoformat(),
            issue.days_overdue,
            f'{issue.current_fine_preview:.2f}',
        ]
        for issue in issues
    ]
    return headers, rows


def get_member_history_export_dataset(member_id: str = '') -> tuple[list[str], list[list]]:
    """Build headers and rows for member borrowing history (optionally filtered)."""
    issues = Issue.objects.select_related('book', 'member').order_by('-issue_date', '-id')
    if member_id.isdigit():
        issues = issues.filter(member_id=int(member_id))

    headers = [
        'Member Username',
        'Member Name',
        'Member Code',
        'Book Title',
        'ISBN',
        'Issue Date',
        'Due Date',
        'Return Date',
        'Fine Amount (Rs)',
        'Fine Paid',
        'Fine Waived',
    ]
    rows = [
        [
            issue.member.username,
            issue.member.get_full_name() or issue.member.username,
            issue.member.member_code or '',
            issue.book.title,
            issue.book.isbn,
            issue.issue_date.isoformat(),
            issue.due_date.isoformat(),
            issue.return_date.isoformat() if issue.return_date else '',
            f'{issue.fine_amount:.2f}',
            'Yes' if issue.fine_paid else 'No',
            'Yes' if issue.fine_waived else 'No',
        ]
        for issue in issues
    ]
    return headers, rows


def get_inventory_export_dataset() -> tuple[list[str], list[list]]:
    """Build headers and rows for complete catalog inventory."""
    books = (
        Book.objects.select_related('category')
        .annotate(times_borrowed=Count('issues'))
        .order_by('title')
    )
    headers = [
        'Title',
        'Author',
        'ISBN',
        'Category',
        'Shelf Location',
        'Total Copies',
        'Available Copies',
        'Times Borrowed',
    ]
    rows = [
        [
            book.title,
            book.author,
            book.isbn,
            book.category.name if book.category else 'Uncategorized',
            book.shelf_location,
            book.total_copies,
            book.available_copies,
            book.times_borrowed,
        ]
        for book in books
    ]
    return headers, rows


def render_csv_response(base_name: str, headers: list[str], rows: list[list]) -> HttpResponse:
    """Render tabular dataset as a downloadable CSV response."""
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="{base_name}.csv"'
    writer = csv.writer(response)
    writer.writerow(headers)
    writer.writerows(rows)
    return response


def render_excel_response(
    base_name: str,
    sheet_title: str,
    headers: list[str],
    rows: list[list],
) -> HttpResponse:
    """Render tabular dataset as an openpyxl .xlsx workbook response."""
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title[:31]

    header_fill = PatternFill(start_color='1F4D3A', end_color='1F4D3A', fill_type='solid')
    header_font = Font(bold=True, color='FCF9F2')
    stripe_fill = PatternFill(start_color='F7F1E5', end_color='F7F1E5', fill_type='solid')

    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(vertical='center')

    for row_idx, row in enumerate(rows, start=2):
        ws.append(row)
        if row_idx % 2 == 1:
            for col_idx in range(1, len(headers) + 1):
                ws.cell(row=row_idx, column=col_idx).fill = stripe_fill

    for col_idx, header in enumerate(headers, start=1):
        max_len = max(
            [len(str(header))] + [len(str(r[col_idx - 1])) for r in rows[:200]]
        )
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 4, 42)

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = f'attachment; filename="{base_name}.xlsx"'
    return response


def render_pdf_response(
    base_name: str,
    title: str,
    headers: list[str],
    rows: list[list],
) -> HttpResponse:
    """Render tabular dataset as a Reading Room styled ReportLab PDF response."""
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=28,
        rightMargin=28,
        topMargin=28,
        bottomMargin=28,
    )
    styles = getSampleStyleSheet()
    heading_style = styles['Heading2']
    heading_style.textColor = colors.HexColor('#1F4D3A')
    meta_style = styles['Normal']
    meta_style.fontSize = 9
    meta_style.textColor = colors.HexColor('#655B4E')

    cell_style = styles['BodyText']
    cell_style.fontSize = 7.5
    cell_style.leading = 9.5

    header_style = styles['BodyText']
    header_style.fontSize = 8
    header_style.leading = 10
    header_style.textColor = colors.HexColor('#FCF9F2')

    elements = [
        Paragraph(f'LibraryHub &mdash; {escape(title)}', heading_style),
        Paragraph(
            f'Generated on {timezone.localtime():%Y-%m-%d %H:%M} &middot; {len(rows)} record(s)',
            meta_style,
        ),
        Spacer(1, 12),
    ]

    table_data = [[Paragraph(f'<b>{escape(str(h))}</b>', header_style) for h in headers]]
    if rows:
        for row in rows:
            table_data.append([Paragraph(escape(str(val)), cell_style) for val in row])
    else:
        table_data.append([Paragraph('No records found.', cell_style)] + [''] * (len(headers) - 1))

    avail_width = landscape(A4)[0] - 56
    col_width = avail_width / max(1, len(headers))
    table = Table(table_data, colWidths=[col_width] * len(headers), repeatRows=1)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1F4D3A')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.HexColor('#FCF9F2')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.HexColor('#FCF9F2'), colors.HexColor('#F7F1E5')]),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#DFD4C0')),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
    ]))
    elements.append(table)
    doc.build(elements)

    pdf_bytes = buffer.getvalue()
    buffer.close()

    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{base_name}.pdf"'
    return response


def export_dataset_response(
    export_format: str,
    base_name: str,
    title: str,
    headers: list[str],
    rows: list[list],
) -> HttpResponse:
    """Dispatch CSV, Excel, or PDF export from a single dataset."""
    fmt = (export_format or 'csv').strip().lower()
    if fmt in ('excel', 'xlsx'):
        return render_excel_response(base_name, title, headers, rows)
    if fmt == 'pdf':
        return render_pdf_response(base_name, title, headers, rows)
    return render_csv_response(base_name, headers, rows)
