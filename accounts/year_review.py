import io
from collections import Counter
from datetime import date
from pathlib import Path

from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont

from circulation.models import Issue


def _load_font(size: int, bold: bool = False, mono: bool = False):
    """Resolve a readable TrueType font across Windows/Linux, falling back cleanly."""
    candidates = []
    if mono:
        candidates = [
            'C:/Windows/Fonts/consolab.ttf' if bold else 'C:/Windows/Fonts/consola.ttf',
            '/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf' if bold else '/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf',
        ]
    else:
        candidates = [
            'C:/Windows/Fonts/georgiab.ttf' if bold else 'C:/Windows/Fonts/segoeui.ttf',
            'C:/Windows/Fonts/segoeuib.ttf' if bold else 'C:/Windows/Fonts/segoeui.ttf',
            'C:/Windows/Fonts/arialbd.ttf' if bold else 'C:/Windows/Fonts/arial.ttf',
            '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf' if bold else '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
        ]
    for path_str in candidates:
        if Path(path_str).exists():
            try:
                return ImageFont.truetype(path_str, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _compute_longest_streak_days(issues: list[Issue], year: int, today: date) -> int:
    """Compute the longest contiguous calendar-day streak with an active/completed loan in `year`."""
    year_start = date(year, 1, 1)
    year_end = min(today, date(year, 12, 31))
    if year_end < year_start:
        return 0

    intervals = []
    for iss in issues:
        start = max(year_start, iss.issue_date)
        end_raw = iss.return_date or year_end
        end = min(year_end, end_raw)
        if end >= start:
            intervals.append((start, end))

    if not intervals:
        return 0

    intervals.sort(key=lambda pair: pair[0])
    merged = [intervals[0]]
    for start, end in intervals[1:]:
        prev_start, prev_end = merged[-1]
        if start <= date.fromordinal(prev_end.toordinal() + 1):
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))

    return max((end - start).days + 1 for start, end in merged)


def get_year_in_review_context(member, year: int | None = None) -> dict:
    """Aggregate shareable Year in Review metrics for a library member."""
    from analytics.services import get_member_badges

    today = timezone.localdate()
    target_year = int(year or today.year)

    all_member_issues = list(
        Issue.objects.filter(member=member)
        .select_related('book', 'book__category')
        .order_by('-return_date', '-issue_date')
    )

    available_years = sorted(
        {
            today.year,
            *(iss.issue_date.year for iss in all_member_issues),
            *(iss.return_date.year for iss in all_member_issues if iss.return_date),
        },
        reverse=True,
    )

    returned_in_year = [
        iss
        for iss in all_member_issues
        if iss.return_date is not None and iss.return_date.year == target_year
    ]
    year_span_issues = [
        iss
        for iss in all_member_issues
        if iss.issue_date.year <= target_year
        and (iss.return_date is None or iss.return_date.year >= target_year)
    ]

    books_read = len(returned_in_year)
    pages_read = sum((iss.book.pages or 0) for iss in returned_in_year)
    ontime_returns = sum(1 for iss in returned_in_year if iss.return_date <= iss.due_date)
    ontime_rate = int(round((ontime_returns / books_read) * 100)) if books_read else 0

    category_source = returned_in_year or year_span_issues
    cat_counts = Counter(
        iss.book.category.name if iss.book.category else 'Uncategorized'
        for iss in category_source
    )
    if cat_counts:
        favourite_category, favourite_category_count = cat_counts.most_common(1)[0]
    else:
        favourite_category, favourite_category_count = 'Archive Explorer', 0

    longest_streak_days = _compute_longest_streak_days(year_span_issues, target_year, today)

    badges = get_member_badges(member)
    earned_badges = [b for b in badges if b.get('earned')]
    priority_order = {'Bookworm': 3, 'Explorer': 2, 'Early Bird': 1}
    if earned_badges:
        earned_badges_sorted = sorted(
            earned_badges,
            key=lambda b: priority_order.get(b['name'], 0),
            reverse=True,
        )
        top_badge = earned_badges_sorted[0]['name']
        top_badge_desc = earned_badges_sorted[0]['description']
    else:
        top_badge = 'Rising Reader'
        top_badge_desc = 'Keep borrowing to unlock your first archive stamp'

    top_books = []
    seen_books = set()
    for iss in returned_in_year:
        if iss.book_id in seen_books:
            continue
        seen_books.add(iss.book_id)
        top_books.append(iss.book)
        if len(top_books) >= 4:
            break

    member_name = (member.get_full_name() or '').strip() or member.username
    return {
        'year': target_year,
        'available_years': available_years,
        'member_name': member_name,
        'member_code': member.member_code or f'@{member.username}',
        'plan_label': member.get_membership_plan_display(),
        'books_read': books_read,
        'pages_read': pages_read,
        'ontime_returns': ontime_returns,
        'ontime_rate': ontime_rate,
        'favourite_category': favourite_category,
        'favourite_category_count': favourite_category_count,
        'longest_streak_days': longest_streak_days,
        'top_badge': top_badge,
        'top_badge_desc': top_badge_desc,
        'earned_badges': earned_badges,
        'earned_badges_count': len(earned_badges),
        'top_books': top_books,
    }


def _truncate_text(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + '…'


def render_year_in_review_png(review: dict) -> bytes:
    """Render a crisp 1080x1350 PNG Reading Year card styled in The Living Archive palette."""
    width, height = 1080, 1350
    bg = '#0F1115'
    surface = '#171A21'
    raised = '#1F2430'
    border = '#2D3446'
    ink = '#ECE7DD'
    muted = '#9A968C'
    amber = '#FFB020'
    teal = '#2DD4BF'
    coral = '#FF6B57'

    img = Image.new('RGB', (width, height), bg)
    draw = ImageDraw.Draw(img)

    font_eyebrow = _load_font(24, bold=True, mono=True)
    font_h1 = _load_font(64, bold=True)
    font_sub = _load_font(30, bold=False)
    font_stat_val = _load_font(68, bold=True, mono=True)
    font_stat_text = _load_font(38, bold=True)
    font_label = _load_font(22, bold=True, mono=True)
    font_body = _load_font(26, bold=False)
    font_small = _load_font(22, bold=False, mono=True)

    # Outer index card frame with amber top accent strip
    pad = 54
    draw.rounded_rectangle(
        [(pad, pad), (width - pad, height - pad)],
        radius=20,
        fill=surface,
        outline=border,
        width=2,
    )
    draw.rectangle([(pad + 2, pad), (width - pad - 2, pad + 10)], fill=amber)

    # Header block
    draw.text((104, 108), f"LIBRARYHUB · THE LIVING ARCHIVE · {review['year']}", fill=amber, font=font_eyebrow)
    draw.text((104, 158), f"Your {review['year']} Reading Year", fill=ink, font=font_h1)
    draw.text(
        (104, 244),
        f"{_truncate_text(review['member_name'], 28)}  ·  {review['member_code']}  ·  {review['plan_label']} Plan",
        fill=muted,
        font=font_sub,
    )

    draw.line([(104, 308), (width - 104, 308)], fill=border, width=2)

    # 2x2 Metric Tiles
    tile_w = 418
    tile_h = 240
    gap = 36
    x0, y0 = 104, 344

    tiles = [
        (
            0,
            0,
            'BOOKS READ',
            str(review['books_read']),
            f"{review['pages_read']:,} pages · {review['ontime_rate']}% on time",
            amber,
            True,
        ),
        (
            1,
            0,
            'FAVOURITE CATEGORY',
            _truncate_text(review['favourite_category'], 18),
            f"{review['favourite_category_count']} volume(s) borrowed",
            teal,
            False,
        ),
        (
            0,
            1,
            'LONGEST STREAK',
            f"{review['longest_streak_days']} days",
            'Contiguous reading span',
            coral,
            True,
        ),
        (
            1,
            1,
            'TOP BADGE EARNED',
            _truncate_text(review['top_badge'], 18),
            f"{review['earned_badges_count']} archive stamp(s) unlocked",
            amber,
            False,
        ),
    ]

    for col, row, title, value, subline, accent, big_num in tiles:
        tx = x0 + col * (tile_w + gap)
        ty = y0 + row * (tile_h + gap)
        draw.rounded_rectangle(
            [(tx, ty), (tx + tile_w, ty + tile_h)],
            radius=14,
            fill=raised,
            outline=border,
            width=2,
        )
        draw.rectangle([(tx + 24, ty + 26), (tx + 72, ty + 32)], fill=accent)
        draw.text((tx + 24, ty + 48), title, fill=muted, font=font_label)
        val_font = font_stat_val if big_num else font_stat_text
        val_y = ty + 92 if big_num else ty + 102
        draw.text((tx + 24, val_y), value, fill=ink, font=val_font)
        draw.text((tx + 24, ty + 186), _truncate_text(subline, 34), fill=muted, font=font_small)

    # Notable shelf list
    shelf_y = 890
    draw.rounded_rectangle(
        [(104, shelf_y), (width - 104, 1170)],
        radius=14,
        fill=raised,
        outline=border,
        width=2,
    )
    draw.text((132, shelf_y + 26), 'HIGHLIGHTED RETURNS THIS YEAR', fill=teal, font=font_label)
    if review['top_books']:
        for idx, book in enumerate(review['top_books'][:4]):
            line_y = shelf_y + 72 + idx * 46
            draw.ellipse([(136, line_y + 10), (146, line_y + 20)], fill=amber)
            line_text = f"{_truncate_text(book.title, 40)} — {_truncate_text(book.author, 22)}"
            draw.text((164, line_y), line_text, fill=ink, font=font_body)
    else:
        draw.text(
            (132, shelf_y + 92),
            'Return your first book this year to stamp highlights here.',
            fill=muted,
            font=font_body,
        )

    # Footer stamp
    draw.line([(104, 1212), (width - 104, 1212)], fill=border, width=2)
    draw.text(
        (104, 1236),
        f"ARCHIVED RECORD · GENERATED {timezone.localdate():%d %b %Y}",
        fill=muted,
        font=font_small,
    )
    draw.text((width - 335, 1236), 'LIBRARYHUB · ARCHIVE', fill=amber, font=font_small)

    buf = io.BytesIO()
    img.save(buf, format='PNG', optimize=True)
    return buf.getvalue()
