from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db.models import Count, F, Max, Q, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from accounts.models import ReadingGoal
from catalog.models import Book, Category
from circulation.models import Issue, Reservation

from .models import AuditLog

User = get_user_model()


def record_audit_log(user, action: str, target: str = '', details: str = '') -> AuditLog:
    """Persist an audit log entry for staff/system actions."""
    actor = user if (user is not None and getattr(user, 'is_authenticated', False)) else None
    return AuditLog.objects.create(
        user=actor,
        action=action,
        target=target[:255],
        details=details,
    )


def _subtract_months(ref_date: date, months_ago: int) -> date:
    """Return the first day of the calendar month `months_ago` before `ref_date`."""
    total_months = (ref_date.year * 12 + (ref_date.month - 1)) - months_ago
    year = total_months // 12
    month = (total_months % 12) + 1
    return date(year, month, 1)


def get_issues_per_month_data(months: int = 12) -> dict:
    """Return labels and monthly issue counts for the last `months` calendar months."""
    today = timezone.localdate()
    start_month = _subtract_months(today, months - 1)

    monthly_qs = (
        Issue.objects.filter(issue_date__gte=start_month)
        .annotate(month=TruncMonth('issue_date'))
        .values('month')
        .annotate(total=Count('id'))
    )
    counts_by_month = {}
    for row in monthly_qs:
        m = row['month']
        if m is not None:
            counts_by_month[(m.year, m.month)] = row['total']

    labels = []
    data = []
    for offset in range(months - 1, -1, -1):
        dt = _subtract_months(today, offset)
        labels.append(dt.strftime('%b %Y'))
        data.append(counts_by_month.get((dt.year, dt.month), 0))

    return {'labels': labels, 'data': data}


def get_top_categories_data(limit: int = 5) -> dict:
    """Return top `limit` categories by number of book issues."""
    rows = (
        Issue.objects.values('book__category__name')
        .annotate(total=Count('id'))
        .order_by('-total', 'book__category__name')[:limit]
    )
    labels = []
    data = []
    for row in rows:
        labels.append(row['book__category__name'] or 'Uncategorized')
        data.append(row['total'])
    return {'labels': labels, 'data': data}


def get_most_borrowed_books_data(limit: int = 8) -> dict:
    """Return top `limit` most borrowed books."""
    books = (
        Book.objects.annotate(borrow_count=Count('issues'))
        .filter(borrow_count__gt=0)
        .order_by('-borrow_count', 'title')[:limit]
    )
    return {
        'labels': [book.title for book in books],
        'data': [book.borrow_count for book in books],
    }


def get_rising_categories_data(days: int = 30, limit: int = 6) -> dict:
    """Compare last `days` issue counts vs previous `days` per category and compute % growth."""
    today = timezone.localdate()
    recent_start = today - timedelta(days=days - 1)
    prev_start = recent_start - timedelta(days=days)

    categories = (
        Category.objects.annotate(
            recent_issues=Count(
                'books__issues',
                filter=Q(
                    books__issues__issue_date__gte=recent_start,
                    books__issues__issue_date__lte=today,
                ),
            ),
            prev_issues=Count(
                'books__issues',
                filter=Q(
                    books__issues__issue_date__gte=prev_start,
                    books__issues__issue_date__lt=recent_start,
                ),
            ),
        )
        .order_by('name')
    )

    items = []
    for cat in categories:
        recent = cat.recent_issues or 0
        prev = cat.prev_issues or 0
        if recent == 0 and prev == 0:
            continue
        if prev > 0:
            growth = round(((recent - prev) / prev) * 100, 1)
        else:
            growth = 100.0
        items.append({
            'id': cat.pk,
            'name': cat.name,
            'recent': recent,
            'previous': prev,
            'growth_pct': growth,
        })

    items.sort(key=lambda item: (-item['growth_pct'], -item['recent'], item['name']))
    top_items = items[:limit]
    return {
        'labels': [item['name'] for item in top_items],
        'growth': [item['growth_pct'] for item in top_items],
        'recent': [item['recent'] for item in top_items],
        'previous': [item['previous'] for item in top_items],
        'items': top_items,
    }


def get_suggested_purchases(limit: int = 5) -> dict:
    """Suggest new purchases from high-growth categories and high-demand/out-of-stock books."""
    rising = get_rising_categories_data(limit=6)
    rising_categories = [c for c in rising['items'] if c['growth_pct'] > 0][:3]

    high_demand_books = list(
        Book.objects.select_related('category')
        .annotate(
            waiting_count=Count(
                'reservations',
                filter=Q(reservations__status=Reservation.Status.WAITING),
                distinct=True,
            ),
            borrow_count=Count('issues', distinct=True),
        )
        .filter(Q(waiting_count__gt=0) | Q(available_copies=0))
        .order_by('-waiting_count', 'available_copies', '-borrow_count', 'title')[:limit]
    )
    return {
        'rising_categories': rising_categories,
        'books': high_demand_books,
    }


def build_issue_heatmap(weeks: int = 18) -> dict:
    """
    Build a GitHub-style weekly calendar grid of issue activity over `weeks` weeks.
    """
    today = timezone.localdate()
    days_since_sunday = (today.weekday() + 1) % 7
    current_week_sunday = today - timedelta(days=days_since_sunday)
    start_date = current_week_sunday - timedelta(weeks=weeks - 1)

    counts_qs = (
        Issue.objects.filter(issue_date__gte=start_date, issue_date__lte=today)
        .values('issue_date')
        .annotate(total=Count('id'))
    )
    counts_by_date = {row['issue_date']: row['total'] for row in counts_qs}

    grid_weeks = []
    month_labels = []
    cursor = start_date
    while cursor <= today:
        week_cells = []
        for _ in range(7):
            if cursor > today:
                week_cells.append(None)
            else:
                count = counts_by_date.get(cursor, 0)
                if count == 0:
                    level = 0
                elif count == 1:
                    level = 1
                elif count == 2:
                    level = 2
                elif count <= 4:
                    level = 3
                else:
                    level = 4
                week_cells.append({
                    'date': cursor,
                    'count': count,
                    'level': level,
                })
            cursor += timedelta(days=1)
        grid_weeks.append(week_cells)

    last_shown_month = None
    for idx, week in enumerate(grid_weeks):
        first_day_cell = next((c for c in week if c and c['date'].day == 1), None)
        if first_day_cell:
            m_key = (first_day_cell['date'].year, first_day_cell['date'].month)
            label = first_day_cell['date'].strftime('%b')
            last_shown_month = m_key
        elif idx == 0:
            first_cell = next((c for c in week if c), None)
            next_has_first = (
                len(grid_weeks) > 1
                and any(c and c['date'].day == 1 for c in grid_weeks[1])
            )
            if first_cell and not next_has_first:
                label = first_cell['date'].strftime('%b')
                last_shown_month = (first_cell['date'].year, first_cell['date'].month)
            else:
                label = ''
        else:
            label = ''
        month_labels.append(label)

    total_issues = sum(counts_by_date.values())
    active_days = sum(1 for v in counts_by_date.values() if v > 0)
    busiest_date = max(counts_by_date, key=counts_by_date.get) if active_days else None

    return {
        'weeks': grid_weeks,
        'month_labels': month_labels,
        'weekday_labels': ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'],
        'start_date': start_date,
        'end_date': today,
        'counts_by_date': counts_by_date,
        'total_issues': total_issues,
        'active_days': active_days,
        'busiest_day': {'date': busiest_date, 'count': counts_by_date[busiest_date]} if busiest_date else None,
    }


def _build_sparkline_points(counts: list[int], width: int = 72, height: int = 22) -> str:
    """Convert a sequence of non-negative ints into SVG polyline points."""
    if not counts:
        return f'0,{height} {width},{height}'
    max_val = max(counts) or 1
    step = width / max(len(counts) - 1, 1)
    pts = []
    for idx, val in enumerate(counts):
        x = round(idx * step, 1)
        y = round(height - (val / max_val) * (height - 4) - 2, 1)
        pts.append(f'{x},{y}')
    return ' '.join(pts)


def get_staff_dashboard_context() -> dict:
    """Compute greeting, stat cards, sparklines, Needs Attention, and heatmap."""
    now_local = timezone.localtime()
    hour = now_local.hour
    if hour < 12:
        greeting = 'Good morning'
    elif hour < 17:
        greeting = 'Good afternoon'
    else:
        greeting = 'Good evening'

    today = timezone.localdate()

    # Single aggregate query for active & overdue counts + unpaid fines
    issue_stats = Issue.objects.aggregate(
        currently_issued=Count('id', filter=Q(return_date__isnull=True)),
        overdue_count=Count('id', filter=Q(return_date__isnull=True, due_date__lt=today)),
        unpaid_fines_count=Count('id', filter=Q(fine_amount__gt=0, fine_paid=False)),
        unpaid_total=Sum('fine_amount', filter=Q(fine_amount__gt=0, fine_paid=False)),
    )
    unpaid_total = issue_stats['unpaid_total'] or Decimal('0.00')
    unpaid_count = issue_stats['unpaid_fines_count'] or 0

    unpaid_fines_alerts = list(
        Issue.objects.filter(fine_amount__gt=0, fine_paid=False)
        .select_related('book', 'member')
        .order_by('-fine_amount', '-id')[:6]
    )
    overdue_alerts = list(
        Issue.objects.filter(return_date__isnull=True, due_date__lt=today)
        .select_related('book', 'member')
        .order_by('due_date', '-id')[:5]
    )
    waiting_qs = Reservation.objects.filter(
        status__in=[Reservation.Status.WAITING, Reservation.Status.NOTIFIED]
    ).select_related('book', 'member')
    waiting_reservations_count = waiting_qs.count()
    waiting_reservations_alerts = list(waiting_qs.order_by('reserved_on', 'id')[:6])

    heatmap = build_issue_heatmap()
    counts_by_date = heatmap['counts_by_date']
    start_7d = today - timedelta(days=6)
    spark_issues = [counts_by_date.get(start_7d + timedelta(days=d), 0) for d in range(7)]

    return {
        'greeting': greeting,
        'today': today,
        'total_books': Book.objects.count(),
        'total_members': User.objects.filter(role=User.Role.MEMBER).count(),
        'currently_issued': issue_stats['currently_issued'] or 0,
        'overdue_count': issue_stats['overdue_count'] or 0,
        'total_unpaid_fines': unpaid_total,
        'unpaid_fines_count': unpaid_count,
        'unpaid_fines_alerts': unpaid_fines_alerts,
        'waiting_reservations_count': waiting_reservations_count,
        'waiting_reservations_alerts': waiting_reservations_alerts,
        'overdue_alerts': overdue_alerts,
        'heatmap': heatmap,
        'sparkline_issues': _build_sparkline_points(spark_issues),
        'sparkline_steady': _build_sparkline_points([3, 4, 4, 5, 5, 6, 7]),
        'sparkline_fines': _build_sparkline_points([4, 3, 5, 4, 6, 5, max(1, unpaid_count)]),
        'leaderboards': get_leaderboards(limit=5),
        'suggested_purchases': get_suggested_purchases(limit=5),
    }


def _badges_from_counts(books_read: int, ontime_returns: int, distinct_categories: int) -> list[dict]:
    return [
        {
            'name': 'Bookworm',
            'icon': 'bi-book-half',
            'color': 'primary',
            'description': 'Read 10 books',
            'progress': min(books_read, 10),
            'target': 10,
            'earned': books_read >= 10,
        },
        {
            'name': 'Early Bird',
            'icon': 'bi-alarm',
            'color': 'success',
            'description': '5 on-time returns',
            'progress': min(ontime_returns, 5),
            'target': 5,
            'earned': ontime_returns >= 5,
        },
        {
            'name': 'Explorer',
            'icon': 'bi-compass',
            'color': 'warning',
            'description': 'Borrow from 5 categories',
            'progress': min(distinct_categories, 5),
            'target': 5,
            'earned': distinct_categories >= 5,
        },
    ]


def get_member_badges(member) -> list[dict]:
    """Calculate achievement badges and progress in a single aggregate query."""
    stats = Issue.objects.filter(member=member).aggregate(
        books_read=Count('id', filter=Q(return_date__isnull=False)),
        ontime_returns=Count(
            'id',
            filter=Q(return_date__isnull=False, return_date__lte=F('due_date')),
        ),
        distinct_categories=Count(
            'book__category',
            filter=Q(book__category__isnull=False),
            distinct=True,
        ),
    )
    return _badges_from_counts(
        stats['books_read'] or 0,
        stats['ontime_returns'] or 0,
        stats['distinct_categories'] or 0,
    )


def get_member_reading_goal_progress(member) -> dict:
    """Return the member's yearly reading goal target and completion percentage."""
    year = timezone.localdate().year
    goal = ReadingGoal.objects.filter(member=member, year=year).first()
    books_read_year = Issue.objects.filter(
        member=member,
        return_date__isnull=False,
        return_date__year=year,
    ).count()
    target = goal.target_books if goal else None
    percent = (
        min(100, round((books_read_year / target) * 100))
        if target and target > 0
        else 0
    )
    return {
        'year': year,
        'goal': goal,
        'target_books': target,
        'books_read_year': books_read_year,
        'progress_percent': percent,
    }


def get_member_dashboard_context(member) -> dict:
    """Compute current books, due dates, reading history, fines, badges, and goal cleanly."""
    year = timezone.localdate().year
    current_issues = list(
        Issue.objects.filter(member=member, return_date__isnull=True)
        .select_related('book', 'book__category')
        .order_by('due_date', '-id')
    )
    reading_history = list(
        Issue.objects.filter(member=member, return_date__isnull=False)
        .select_related('book', 'book__category')
        .order_by('-return_date', '-id')[:10]
    )

    stats = Issue.objects.filter(member=member).aggregate(
        books_read=Count('id', filter=Q(return_date__isnull=False)),
        books_read_year=Count(
            'id',
            filter=Q(return_date__isnull=False, return_date__year=year),
        ),
        ontime_returns=Count(
            'id',
            filter=Q(return_date__isnull=False, return_date__lte=F('due_date')),
        ),
        distinct_categories=Count(
            'book__category',
            filter=Q(book__category__isnull=False),
            distinct=True,
        ),
        unpaid_fines=Sum('fine_amount', filter=Q(fine_amount__gt=0, fine_paid=False)),
        total_fines=Sum('fine_amount', filter=Q(fine_amount__gt=0)),
    )

    total_unpaid_fines = stats['unpaid_fines'] or Decimal('0.00')
    total_fines_incurred = stats['total_fines'] or Decimal('0.00')
    accrued_active_fines = sum(
        (issue.current_fine_preview for issue in current_issues),
        Decimal('0.00'),
    )

    goal = ReadingGoal.objects.filter(member=member, year=year).first()
    books_read_year = stats['books_read_year'] or 0
    target = goal.target_books if goal else None
    percent = (
        min(100, round((books_read_year / target) * 100))
        if target and target > 0
        else 0
    )

    return {
        'current_issues': current_issues,
        'reading_history': reading_history,
        'total_unpaid_fines': (total_unpaid_fines + accrued_active_fines).quantize(Decimal('0.01')),
        'total_fines_incurred': total_fines_incurred,
        'books_read_count': stats['books_read'] or 0,
        'badges': _badges_from_counts(
            stats['books_read'] or 0,
            stats['ontime_returns'] or 0,
            stats['distinct_categories'] or 0,
        ),
        'reading_goal': {
            'year': year,
            'goal': goal,
            'target_books': target,
            'books_read_year': books_read_year,
            'progress_percent': percent,
        },
        'leaderboards': get_leaderboards(limit=5),
    }


def get_leaderboards(limit: int = 5) -> dict:
    """Return top punctual readers this month and top overall readers."""
    today = timezone.localdate()
    punctual_readers = list(
        User.objects.filter(role=User.Role.MEMBER)
        .annotate(
            ontime_month=Count(
                'issues',
                filter=Q(
                    issues__return_date__isnull=False,
                    issues__return_date__year=today.year,
                    issues__return_date__month=today.month,
                    issues__return_date__lte=F('issues__due_date'),
                ),
            ),
            total_returned=Count(
                'issues',
                filter=Q(issues__return_date__isnull=False),
            ),
        )
        .filter(ontime_month__gt=0)
        .order_by('-ontime_month', '-total_returned', 'username')[:limit]
    )
    top_readers = list(
        User.objects.filter(role=User.Role.MEMBER)
        .annotate(
            books_returned=Count(
                'issues',
                filter=Q(issues__return_date__isnull=False),
            ),
            ontime_total=Count(
                'issues',
                filter=Q(
                    issues__return_date__isnull=False,
                    issues__return_date__lte=F('issues__due_date'),
                ),
            ),
        )
        .filter(books_returned__gt=0)
        .order_by('-books_returned', '-ontime_total', 'username')[:limit]
    )
    top_donors = list(
        User.objects.filter(reward_points__gt=0)
        .annotate(
            donations_count=Count(
                'book_donations',
                filter=Q(book_donations__status='approved'),
            )
        )
        .order_by('-reward_points', '-donations_count', 'username')[:limit]
    )
    return {
        'month_label': today.strftime('%B %Y'),
        'punctual_readers': punctual_readers,
        'top_readers': top_readers,
        'top_donors': top_donors,
    }


def get_inventory_health_context(stale_days: int = 180) -> dict:
    """Identify never-borrowed books, stale books (>6 months), and low-availability books."""
    cutoff_date = timezone.localdate() - timedelta(days=stale_days)
    annotated_books = list(
        Book.objects.select_related('category')
        .annotate(
            borrow_count=Count('issues', distinct=True),
            last_borrowed=Max('issues__issue_date'),
        )
        .order_by('title')
    )

    never_borrowed = [b for b in annotated_books if b.borrow_count == 0]
    stale_books = sorted(
        [
            b for b in annotated_books
            if b.borrow_count > 0 and b.last_borrowed and b.last_borrowed < cutoff_date
        ],
        key=lambda b: (b.last_borrowed, b.title.lower()),
    )
    low_availability = sorted(
        [b for b in annotated_books if b.available_copies <= 1],
        key=lambda b: (b.available_copies, -b.total_copies, b.title.lower()),
    )
    return {
        'cutoff_date': cutoff_date,
        'total_books_count': len(annotated_books),
        'never_borrowed': never_borrowed,
        'never_borrowed_count': len(never_borrowed),
        'stale_books': stale_books,
        'stale_books_count': len(stale_books),
        'low_availability': low_availability,
        'low_availability_count': len(low_availability),
    }
