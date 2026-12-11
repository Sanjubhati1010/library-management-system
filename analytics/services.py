import copy
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractBaseUser
from django.db.models import Count, F, Max, Q, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone
from django.utils.timesince import timesince

from accounts.models import ReadingGoal
from catalog.models import Book, BookReview, Category
from circulation.models import BlindDatePick, Issue, Reservation, TimeCapsule, Wishlist
from config.cache_utils import get_or_set_library_cache

from .models import AuditLog, CommunityGoal

User = get_user_model()


def record_audit_log(
    user: AbstractBaseUser | None,
    action: str,
    target: str = '',
    details: str = '',
) -> AuditLog:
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
    """Return cached labels and monthly issue counts for the last `months` calendar months."""
    today = timezone.localdate()

    def _build():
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

    return get_or_set_library_cache(f'chart_issues_month:{months}:{today}', _build, timeout=300)


def get_top_categories_data(limit: int = 5) -> dict:
    """Return cached top `limit` categories by number of book issues."""
    def _build():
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

    return get_or_set_library_cache(f'chart_top_categories:{limit}', _build, timeout=300)


def get_most_borrowed_books_data(limit: int = 8) -> dict:
    """Return cached top `limit` most borrowed books."""
    def _build():
        books = (
            Book.objects.annotate(borrow_count=Count('issues'))
            .filter(borrow_count__gt=0)
            .order_by('-borrow_count', 'title')[:limit]
        )
        return {
            'labels': [book.title for book in books],
            'data': [book.borrow_count for book in books],
        }

    return get_or_set_library_cache(f'chart_most_borrowed:{limit}', _build, timeout=300)


def get_rising_categories_data(days: int = 30, limit: int = 6) -> dict:
    """Compare last `days` issue counts vs previous `days` per category and cache results."""
    today = timezone.localdate()

    def _build():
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

    return get_or_set_library_cache(f'chart_rising_cats:{days}:{limit}:{today}', _build, timeout=300)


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

    for idx, week in enumerate(grid_weeks):
        first_day_cell = next((c for c in week if c and c['date'].day == 1), None)
        if first_day_cell:
            label = first_day_cell['date'].strftime('%b')
        elif idx == 0:
            first_cell = next((c for c in week if c), None)
            next_has_first = (
                len(grid_weeks) > 1
                and any(c and c['date'].day == 1 for c in grid_weeks[1])
            )
            label = first_cell['date'].strftime('%b') if (first_cell and not next_has_first) else ''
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


def get_staff_dashboard_context(viewer: AbstractBaseUser | None = None) -> dict[str, Any]:
    """Compute greeting, cached stat cards, sparklines, Needs Attention, and heatmap."""
    now_local = timezone.localtime()
    hour = now_local.hour
    if hour < 12:
        greeting = 'Good morning'
    elif hour < 17:
        greeting = 'Good afternoon'
    else:
        greeting = 'Good evening'

    today = timezone.localdate()

    def _build_core():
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
            'suggested_purchases': get_suggested_purchases(limit=5),
        }

    core = dict(get_or_set_library_cache(f'staff_dashboard_core:{today}', _build_core, timeout=180))
    core['greeting'] = greeting
    core['today'] = today
    core['leaderboards'] = get_leaderboards(limit=5, viewer=viewer)
    core['community_goal'] = get_community_goal_context()
    core['activity_feed'] = get_live_activity_feed(limit=8)
    return core


def _clean_activity_target(raw_target: str) -> str:
    """Strip trailing ISBN parentheticals so titles read naturally in activity sentences."""
    if not raw_target:
        return 'Archive record'
    return re.sub(r'\s*\(\d{10,13}\)\s*$', '', raw_target).strip() or raw_target


def _format_relative_time(ts: datetime | None, now: datetime) -> str:
    """Return a concise relative timestamp like '5 minutes ago' or 'just now'."""
    if ts is None:
        return ''
    delta = (now - ts).total_seconds()
    if delta < 60:
        return 'just now'
    first_unit = timesince(ts, now).split(',')[0].strip()
    return f'{first_unit} ago'


def get_live_activity_feed(limit: int = 8) -> list[dict]:
    """Build a unified chronological activity feed from AuditLog and recent circulation events."""
    action_styles = {
        AuditLog.Action.ISSUE: ('bi-journal-plus', 'Issued', 'lms-pill-warning'),
        AuditLog.Action.RETURN: ('bi-journal-check', 'Returned', 'lms-pill-success'),
        AuditLog.Action.RENEW: ('bi-arrow-repeat', 'Renewed', 'lms-pill-neutral'),
        AuditLog.Action.BOOK_DELETE: ('bi-trash', 'Deleted Book', 'lms-pill-danger'),
        AuditLog.Action.FINE_WAIVE: ('bi-cash-coin', 'Fine Waived', 'lms-pill-success'),
        AuditLog.Action.BOOK_LOST: ('bi-exclamation-octagon', 'Marked Lost', 'lms-pill-danger'),
        AuditLog.Action.BOOK_DAMAGED: ('bi-bandaid', 'Marked Damaged', 'lms-pill-danger'),
        AuditLog.Action.DONATION_APPROVED: ('bi-gift', 'Donation Approved', 'lms-pill-success'),
    }
    action_verbs = {
        AuditLog.Action.ISSUE: 'issued',
        AuditLog.Action.RETURN: 'returned',
        AuditLog.Action.RENEW: 'renewed',
        AuditLog.Action.BOOK_DELETE: 'removed',
        AuditLog.Action.FINE_WAIVE: 'waived fine on',
        AuditLog.Action.BOOK_LOST: 'reported lost',
        AuditLog.Action.BOOK_DAMAGED: 'reported damaged',
        AuditLog.Action.DONATION_APPROVED: 'approved donation',
    }
    logs = list(AuditLog.objects.select_related('user').order_by('-timestamp', '-id')[:limit])

    # Pre-resolve member usernames mentioned in circulation details without N+1 queries.
    detail_usernames = set()
    detail_pattern = re.compile(r'^(?:Issued to|Returned by|Marked (?:lost|damaged) for)\s+([A-Za-z0-9_.+-]+)', re.IGNORECASE)
    for log in logs:
        match = detail_pattern.search(log.details or '')
        if match:
            detail_usernames.add(match.group(1))

    member_names_by_username = {}
    if detail_usernames:
        for member in User.objects.filter(username__in=detail_usernames).only('username', 'first_name', 'last_name'):
            full = (member.get_full_name() or '').strip()
            member_names_by_username[member.username] = full or member.username

    now = timezone.now()
    feed = []
    for log in logs:
        icon, label, pill_class = action_styles.get(
            log.action,
            ('bi-activity', log.get_action_display(), 'lms-pill-neutral'),
        )
        actor_name = (
            (log.user.get_full_name() or '').strip() or log.user.username
            if log.user
            else 'System'
        )
        clean_target = _clean_activity_target(log.target or log.details or 'Archive record')
        verb = action_verbs.get(log.action, log.get_action_display().lower())

        subject_name = actor_name
        match = detail_pattern.search(log.details or '')
        if match and log.action in (
            AuditLog.Action.ISSUE,
            AuditLog.Action.RETURN,
            AuditLog.Action.BOOK_LOST,
            AuditLog.Action.BOOK_DAMAGED,
        ):
            uname = match.group(1)
            subject_name = member_names_by_username.get(uname, uname)

        summary = f'{subject_name} {verb} {clean_target}'
        relative_time = _format_relative_time(log.timestamp, now)

        feed.append({
            'icon': icon,
            'action_label': label,
            'pill_class': pill_class,
            'actor': log.user.username if log.user else 'System',
            'actor_display': actor_name,
            'target': log.target or log.details or 'Archive record',
            'summary': summary,
            'relative_time': relative_time,
            'details': log.details,
            'timestamp': log.timestamp,
        })
    return feed


def _badges_from_counts(
    books_read: int,
    ontime_returns: int,
    distinct_categories: int,
) -> list[dict[str, Any]]:
    """Build badge progress dictionaries from aggregate circulation metrics."""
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


def get_member_badges(member: AbstractBaseUser) -> list[dict[str, Any]]:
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


def get_member_reading_goal_progress(member: AbstractBaseUser) -> dict[str, Any]:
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


def get_member_dashboard_context(member: AbstractBaseUser) -> dict[str, Any]:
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

    from circulation.services import attach_queue_positions

    member_reservations = attach_queue_positions(list(
        Reservation.objects.filter(
            member=member,
            status__in=[Reservation.Status.WAITING, Reservation.Status.NOTIFIED],
        )
        .select_related('book', 'book__category')
        .order_by('-status', 'reserved_on', 'id')
    ))
    member_wishlist = list(
        Wishlist.objects.filter(member=member)
        .select_related('book', 'book__category')
        .order_by('-created_at', '-id')[:10]
    )
    member_blind_dates = list(
        BlindDatePick.objects.filter(member=member)
        .exclude(status=BlindDatePick.Status.CANCELLED)
        .select_related('book', 'book__category', 'genre')
        .order_by('-created_at', '-id')[:6]
    )
    member_capsules = list(
        TimeCapsule.objects.filter(member=member)
        .select_related('book')
        .order_by('-delivered', 'deliver_on', '-created_at')[:8]
    )

    return {
        'current_issues': current_issues,
        'plan_name': member.get_membership_plan_display(),
        'plan_max_books': member.max_borrowing_limit(),
        'plan_loan_days': member.loan_duration_days(),
        'plan_expires_at': member.membership_expires_at,
        'plan_is_expired': member.is_membership_expired(),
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
        'leaderboards': get_leaderboards(limit=5, viewer=member),
        'community_goal': get_community_goal_context(member=member),
        'reading_twins': get_reading_twins(member, limit=3),
        'member_reservations': member_reservations,
        'member_wishlist': member_wishlist,
        'member_blind_dates': member_blind_dates,
        'member_capsules': member_capsules,
    }


def _member_initials(user_obj: AbstractBaseUser | None) -> str:
    """Return privacy-safe initials like 'M.L.' for a user."""
    first = (getattr(user_obj, 'first_name', '') or '').strip()
    last = (getattr(user_obj, 'last_name', '') or '').strip()
    if first and last:
        return f'{first[0].upper()}.{last[0].upper()}.'
    if first:
        return f'{first[0].upper()}.'
    parts = [p for p in re.split(r'[\s._-]+', (getattr(user_obj, 'username', '') or '').strip()) if p]
    if len(parts) >= 2:
        return f'{parts[0][0].upper()}.{parts[1][0].upper()}.'
    if parts:
        return f'{parts[0][0].upper()}.'
    return 'R.'


def _attach_leaderboard_privacy(
    items: list[Any],
    viewer: AbstractBaseUser | None,
    noun: str = 'Reader',
) -> list[Any]:
    """Attach viewer-appropriate display name, sub-label, and avatar initials."""
    is_staff_viewer = bool(
        viewer
        and getattr(viewer, 'is_authenticated', False)
        and (getattr(viewer, 'is_superuser', False) or getattr(viewer, 'role', '') in ('admin', 'librarian'))
    )
    viewer_pk = getattr(viewer, 'pk', None)

    for obj in items:
        initials = _member_initials(obj)
        avatar = initials.replace('.', '')[:2] or 'R'
        if is_staff_viewer:
            obj.public_display_name = obj.get_full_name() or obj.username
            obj.public_sublabel = obj.member_code or obj.username
            obj.public_avatar = avatar
        elif viewer_pk is not None and obj.pk == viewer_pk:
            obj.public_display_name = 'You'
            obj.public_sublabel = 'Your Profile'
            obj.public_avatar = 'ME'
        else:
            obj.public_display_name = f'{noun} {initials}'
            obj.public_sublabel = 'Verified Member'
            obj.public_avatar = avatar
    return items


def get_leaderboards(limit: int = 5, viewer: AbstractBaseUser | None = None) -> dict[str, Any]:
    """Return cached top punctual readers, top overall readers, and donors with viewer-scoped privacy."""
    today = timezone.localdate()

    def _build_raw():
        punctual = list(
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
        readers = list(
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
        donors = list(
            User.objects.filter(reward_points__gt=0)
            .annotate(
                donations_count=Count(
                    'book_donations',
                    filter=Q(book_donations__status='approved'),
                )
            )
            .order_by('-reward_points', '-donations_count', 'username')[:limit]
        )
        return {'punctual': punctual, 'readers': readers, 'donors': donors}

    raw = get_or_set_library_cache(f'leaderboards_raw:{limit}:{today}', _build_raw, timeout=180)
    punctual_readers = [copy.copy(u) for u in raw['punctual']]
    top_readers = [copy.copy(u) for u in raw['readers']]
    top_donors = [copy.copy(u) for u in raw['donors']]
    _attach_leaderboard_privacy(punctual_readers, viewer, noun='Reader')
    _attach_leaderboard_privacy(top_readers, viewer, noun='Reader')
    _attach_leaderboard_privacy(top_donors, viewer, noun='Donor')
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


def get_community_goal_context(member: AbstractBaseUser | None = None) -> dict[str, Any]:
    """Compute cached monthly library-wide reading target, milestones (25/50/75/100%), and badges."""
    today = timezone.localdate()

    def _build_base():
        month_dates = [_subtract_months(today, offset) for offset in range(5, -1, -1)]
        start_6m = month_dates[0]

        monthly_reads = {
            (row['return_date__year'], row['return_date__month']): row['total']
            for row in (
                Issue.objects.filter(return_date__isnull=False, return_date__gte=start_6m)
                .values('return_date__year', 'return_date__month')
                .annotate(total=Count('id'))
            )
        }

        goal_map = {
            (g.year, g.month): g.target_books
            for g in CommunityGoal.objects.filter(year__gte=start_6m.year)
        }

        history_stamps: list[dict] = []
        for m_date in month_dates:
            y, m = m_date.year, m_date.month
            target = goal_map.get((y, m), CommunityGoal.DEFAULT_MONTHLY_TARGET)
            books_read = monthly_reads.get((y, m), 0)
            raw_pct = round((books_read / target) * 100) if target > 0 else 0
            history_stamps.append({
                'year': y,
                'month': m,
                'label': m_date.strftime('%b %Y'),
                'short_label': m_date.strftime('%b'),
                'month_name': m_date.strftime('%B'),
                'books_read': books_read,
                'target': target,
                'percent': min(100, raw_pct),
                'raw_percent': raw_pct,
                'achieved_100': books_read >= target,
            })

        current = history_stamps[-1]
        raw_percent = current['raw_percent']
        milestones = [
            {'pct': threshold, 'reached': raw_percent >= threshold}
            for threshold in (25, 50, 75, 100)
        ]
        reached_thresholds = [m['pct'] for m in milestones if m['reached']]
        current_milestone = max(reached_thresholds) if reached_thresholds else None

        if raw_percent >= 100:
            celebration_text = (
                f"100% Milestone Celebrated! Every active member unlocked the "
                f"Community Reader badge for {current['month_name']}!"
            )
        elif raw_percent >= 75:
            celebration_text = '75% Milestone Reached! Final stretch to unlock the Community Reader badge!'
        elif raw_percent >= 50:
            celebration_text = 'Halfway There (50% Milestone)! Keep the pages turning together!'
        elif raw_percent >= 25:
            celebration_text = '25% Milestone Reached! Great community momentum this month!'
        else:
            celebration_text = ''

        return {
            'year': current['year'],
            'month': current['month'],
            'month_label': f"{current['month_name']} {current['year']}",
            'books_read': current['books_read'],
            'target_books': current['target'],
            'progress_percent': current['percent'],
            'raw_percent': raw_percent,
            'milestones': milestones,
            'current_milestone': current_milestone,
            'celebration_text': celebration_text,
            'achieved_100': current['achieved_100'],
            'history_stamps': history_stamps,
        }

    base = dict(get_or_set_library_cache(f'community_goal_base:{today.year}:{today.month}', _build_base, timeout=180))
    is_active = bool(member and getattr(member, 'is_active_member', False))
    base['earned_community_badges'] = (
        [
            {
                'label': stamp['label'],
                'month_year': f"{stamp['month_name']} {stamp['year']}",
                'books_read': stamp['books_read'],
                'target': stamp['target'],
            }
            for stamp in base['history_stamps']
            if stamp['achieved_100']
        ]
        if is_active
        else []
    )
    return base


def get_reading_twins(member: AbstractBaseUser, limit: int = 3) -> dict[str, Any]:
    """
    Compute top Reading Twins via Jaccard overlap of borrowed books & categories.
    Strictly opt-in (`reading_twin_opt_in=True`), requires >= 5 distinct borrowed books each,
    and exposes only nickname, match percentage, and unread books the twin loved.
    """
    my_issues = list(
        Issue.objects.filter(member=member).values_list('book_id', 'book__category_id')
    )
    my_books = {book_id for book_id, _ in my_issues}
    my_cats = {cat_id for _, cat_id in my_issues if cat_id is not None}

    if not getattr(member, 'reading_twin_opt_in', False):
        return {
            'opted_in': False,
            'eligible': False,
            'reason': 'opt_in_required',
            'member_book_count': len(my_books),
            'twins': [],
        }

    if len(my_books) < 5:
        return {
            'opted_in': True,
            'eligible': False,
            'reason': 'min_books',
            'member_book_count': len(my_books),
            'twins': [],
        }

    # Fetch ONLY opted-in, active members with non-empty nicknames
    candidates = list(
        User.objects.filter(
            role=User.Role.MEMBER,
            is_active_member=True,
            reading_twin_opt_in=True,
        )
        .exclude(pk=member.pk)
        .exclude(reading_twin_nickname='')
        .values('id', 'reading_twin_nickname')
    )
    if not candidates:
        return {
            'opted_in': True,
            'eligible': True,
            'reason': 'no_matches',
            'member_book_count': len(my_books),
            'twins': [],
        }

    candidate_by_id = {c['id']: c['reading_twin_nickname'] for c in candidates}
    books_by_member: dict[int, set[int]] = {}
    cats_by_member: dict[int, set[int]] = {}

    for uid, book_id, cat_id in Issue.objects.filter(
        member_id__in=candidate_by_id.keys()
    ).values_list('member_id', 'book_id', 'book__category_id'):
        books_by_member.setdefault(uid, set()).add(book_id)
        if cat_id is not None:
            cats_by_member.setdefault(uid, set()).add(cat_id)

    scored: list[tuple[int, int, str, set[int]]] = []
    for uid, nickname in candidate_by_id.items():
        other_books = books_by_member.get(uid, set())
        if len(other_books) < 5:
            continue
        other_cats = cats_by_member.get(uid, set())

        book_union = my_books | other_books
        book_jaccard = (len(my_books & other_books) / len(book_union)) if book_union else 0.0
        cat_union = my_cats | other_cats
        cat_jaccard = (len(my_cats & other_cats) / len(cat_union)) if cat_union else 0.0

        match_pct = round((0.6 * book_jaccard + 0.4 * cat_jaccard) * 100)
        if match_pct > 0:
            scored.append((match_pct, uid, nickname, other_books))

    scored.sort(key=lambda item: (-item[0], item[2].lower(), item[1]))
    top_scored = scored[:limit]
    if not top_scored:
        return {
            'opted_in': True,
            'eligible': True,
            'reason': 'no_matches',
            'member_book_count': len(my_books),
            'twins': [],
        }

    top_ids = [item[1] for item in top_scored]
    loved_ratings: dict[tuple[int, int], int] = {
        (rev.member_id, rev.book_id): rev.rating
        for rev in BookReview.objects.filter(member_id__in=top_ids, rating__gte=4)
    }

    unread_candidate_ids: set[int] = set()
    for _, _, _, other_books in top_scored:
        unread_candidate_ids.update(other_books - my_books)

    books_map = Book.objects.select_related('category').in_bulk(unread_candidate_ids)

    twins_payload = []
    for match_pct, uid, nickname, other_books in top_scored:
        unread_ids = list(other_books - my_books)
        # Prioritize books the twin rated 4-5 stars, then remaining unread books they read
        unread_ids.sort(
            key=lambda bid: (
                -(loved_ratings.get((uid, bid), 0)),
                books_map[bid].title.lower() if bid in books_map else '',
            )
        )
        recommended_books = [
            books_map[bid] for bid in unread_ids[:4] if bid in books_map
        ]
        twins_payload.append({
            'nickname': nickname,
            'match_pct': match_pct,
            'loved_books': recommended_books,
        })

    return {
        'opted_in': True,
        'eligible': True,
        'reason': 'ok',
        'member_book_count': len(my_books),
        'twins': twins_payload,
    }


_SHELF_RE = re.compile(
    r'^\s*aisle\s+(\d+)\s*[-–:\s]+shelf\s+([a-z0-9]+)\s*$',
    re.IGNORECASE,
)


def parse_shelf_location(value: str) -> tuple[int, str] | None:
    """Parse shelf strings like 'Aisle 3 - Shelf D' into (3, 'D')."""
    if not value:
        return None
    match = _SHELF_RE.match(value)
    if not match:
        return None
    return int(match.group(1)), match.group(2).upper()


def _heat_level_for(count: int, max_count: int) -> int:
    """Map a borrow count into a discrete 0-4 heatmap intensity bucket."""
    if count <= 0 or max_count <= 0:
        return 0
    ratio = count / max_count
    if ratio <= 0.25:
        return 1
    if ratio <= 0.50:
        return 2
    if ratio <= 0.75:
        return 3
    return 4


def get_shelf_map_context(days: int = 30) -> dict:
    """Build cached SVG floor plan coordinates, 30/90d borrow heatmap counts, and suggestions."""
    days = 90 if days == 90 else 30
    today = timezone.localdate()
    return get_or_set_library_cache(
        f'shelf_map:{days}:{today}',
        lambda: _build_shelf_map_context(days, today),
        timeout=300,
    )


def _build_shelf_map_context(days: int, today: date) -> dict[str, Any]:
    """Assemble SVG floor coordinates, shelf heat buckets, and placement suggestions."""
    cutoff_window = today - timedelta(days=days)
    cutoff_90 = today - timedelta(days=90)

    # Aggregate borrows per book in both active window and 90-day window (1 query each / combined!)
    borrow_stats = {
        row['book_id']: {
            'win': row['win_count'] or 0,
            'd90': row['d90_count'] or 0,
        }
        for row in Issue.objects.values('book_id').annotate(
            win_count=Count('id', filter=Q(issue_date__gte=cutoff_window)),
            d90_count=Count('id', filter=Q(issue_date__gte=cutoff_90)),
        )
    }

    books = list(Book.objects.select_related('category').order_by('title'))
    shelf_buckets: dict[tuple[int, str], list[dict]] = {}
    unparsed_books: list[Book] = []

    for book in books:
        parsed = parse_shelf_location(book.shelf_location)
        if parsed is None:
            unparsed_books.append(book)
            continue
        stats = borrow_stats.get(book.pk, {'win': 0, 'd90': 0})
        shelf_buckets.setdefault(parsed, []).append({
            'book': book,
            'borrows_win': stats['win'],
            'borrows_90d': stats['d90'],
        })

    parsed_aisles = [a for a, _ in shelf_buckets.keys()]
    parsed_shelves = {s for _, s in shelf_buckets.keys()}
    max_aisle = max(max(parsed_aisles), 8) if parsed_aisles else 8
    aisle_numbers = list(range(1, max_aisle + 1))

    base_shelves = ['A', 'B', 'C', 'D', 'E']
    extra_shelves = sorted(s for s in parsed_shelves if s not in base_shelves)
    shelf_codes = base_shelves + extra_shelves

    band_w = 112
    band_gap = 16
    margin_x = 20
    header_y = 48
    cell_w = 92
    cell_h = 56
    cell_gap_y = 12
    footer_h = 52

    svg_width = margin_x * 2 + len(aisle_numbers) * band_w + max(0, len(aisle_numbers) - 1) * band_gap
    shelves_area_h = len(shelf_codes) * cell_h + max(0, len(shelf_codes) - 1) * cell_gap_y
    svg_height = header_y + shelves_area_h + footer_h

    raw_cells: list[dict] = []
    max_borrows = 0
    for aisle_idx, aisle_num in enumerate(aisle_numbers):
        band_x = margin_x + aisle_idx * (band_w + band_gap)
        cell_x = band_x + (band_w - cell_w) // 2
        for shelf_idx, shelf_code in enumerate(shelf_codes):
            cell_y = header_y + shelf_idx * (cell_h + cell_gap_y)
            entries = shelf_buckets.get((aisle_num, shelf_code), [])
            sorted_entries = sorted(
                entries,
                key=lambda e: (-e['borrows_win'], -e['borrows_90d'], e['book'].title.lower()),
            )
            borrows_win = sum(e['borrows_win'] for e in sorted_entries)
            borrows_90d = sum(e['borrows_90d'] for e in sorted_entries)
            max_borrows = max(max_borrows, borrows_win)

            top_entry = sorted_entries[0] if sorted_entries else None
            raw_cells.append({
                'aisle': aisle_num,
                'shelf': shelf_code,
                'band_x': band_x,
                'x': cell_x,
                'y': cell_y,
                'width': cell_w,
                'height': cell_h,
                'label': f'Aisle {aisle_num} - Shelf {shelf_code}',
                'short_name': f'Aisle {aisle_num} Shelf {shelf_code}',
                'borrows': borrows_win,
                'borrows_90d': borrows_90d,
                'book_count': len(sorted_entries),
                'available_copies': sum(e['book'].available_copies for e in sorted_entries),
                'total_copies': sum(e['book'].total_copies for e in sorted_entries),
                'top_book_title': top_entry['book'].title if top_entry else '',
                'top_book_author': top_entry['book'].author if top_entry else '',
                'top_book_pk': top_entry['book'].pk if top_entry else None,
                'top_book_borrows': top_entry['borrows_win'] if top_entry else 0,
                'books_preview': [
                    {
                        'pk': e['book'].pk,
                        'title': e['book'].title,
                        'author': e['book'].author,
                        'borrows': e['borrows_win'],
                        'available': e['book'].available_copies,
                        'total': e['book'].total_copies,
                    }
                    for e in sorted_entries
                ],
            })

    aisle_bands = []
    for aisle_idx, aisle_num in enumerate(aisle_numbers):
        band_x = margin_x + aisle_idx * (band_w + band_gap)
        cells_for_aisle = [c for c in raw_cells if c['aisle'] == aisle_num]
        for cell in cells_for_aisle:
            cell['heat_level'] = _heat_level_for(cell['borrows'], max_borrows)
        aisle_bands.append({
            'aisle': aisle_num,
            'label': f'Aisle {aisle_num}',
            'x': band_x,
            'y': 14,
            'width': band_w,
            'height': header_y + shelves_area_h - 4,
            'center_x': band_x + band_w // 2,
            'total_borrows': sum(c['borrows'] for c in cells_for_aisle),
            'cells': cells_for_aisle,
        })

    # Suggestions
    populated_cells = [c for c in raw_cells if c['book_count'] > 0]
    busiest_cell = None
    if populated_cells:
        top_candidate = max(
            populated_cells,
            key=lambda c: (c['borrows'], c['borrows_90d'], -c['aisle']),
        )
        if top_candidate['borrows'] > 0:
            busiest_cell = top_candidate

    cold_cells = sorted(
        [c for c in populated_cells if c['borrows_90d'] == 0],
        key=lambda c: (c['aisle'], c['shelf']),
    )

    suggestions = []
    if busiest_cell is not None:
        suggestions.append({
            'kind': 'hot',
            'icon': 'bi-fire',
            'text': (
                f"{busiest_cell['short_name']} is the busiest ({busiest_cell['borrows']} "
                f"borrow{'s' if busiest_cell['borrows'] != 1 else ''} in last {days} days), "
                f"consider moving its top books near the entrance"
            ),
            'shelf_label': busiest_cell['label'],
            'top_book_title': busiest_cell['top_book_title'],
            'top_book_pk': busiest_cell['top_book_pk'],
        })
    for cold in cold_cells[:4]:
        suggestions.append({
            'kind': 'cold',
            'icon': 'bi-snow2',
            'text': f"{cold['short_name']} hasn't had a borrow in 90 days",
            'shelf_label': cold['label'],
            'top_book_title': cold['top_book_title'],
            'top_book_pk': cold['top_book_pk'],
        })

    return {
        'days': days,
        'svg_width': svg_width,
        'svg_height': svg_height,
        'entrance_y': header_y + shelves_area_h + 16,
        'entrance_w': min(240, svg_width - margin_x * 2),
        'aisle_bands': aisle_bands,
        'shelf_codes': shelf_codes,
        'all_cells': raw_cells,
        'max_borrows': max_borrows,
        'total_mapped_books': sum(c['book_count'] for c in raw_cells),
        'total_borrows_window': sum(c['borrows'] for c in raw_cells),
        'unparsed_count': len(unparsed_books),
        'busiest_cell': busiest_cell,
        'cold_cells': cold_cells,
        'suggestions': suggestions,
    }


def get_book_mini_map_context(book: Book) -> dict | None:
    """Return compact SVG floor plan coordinates highlighting a single book's shelf."""
    parsed = parse_shelf_location(book.shelf_location)
    if parsed is None:
        return None
    target_aisle, target_shelf = parsed

    existing_locations = get_or_set_library_cache(
        'book_shelf_locations_all',
        lambda: list(
            Book.objects.exclude(shelf_location='')
            .values_list('shelf_location', flat=True)
            .distinct()
        ),
        timeout=300,
    )
    aisles_found = [target_aisle]
    shelves_found = {target_shelf}
    for loc in existing_locations:
        p = parse_shelf_location(loc)
        if p is not None:
            aisles_found.append(p[0])
            shelves_found.add(p[1])

    max_aisle = max(max(aisles_found), 8)
    aisle_numbers = list(range(1, max_aisle + 1))
    base_shelves = ['A', 'B', 'C', 'D', 'E']
    shelf_codes = base_shelves + sorted(s for s in shelves_found if s not in base_shelves)

    band_w = 34
    band_gap = 6
    margin_x = 10
    header_y = 24
    cell_w = 26
    cell_h = 18
    cell_gap_y = 5
    footer_h = 26

    svg_width = margin_x * 2 + len(aisle_numbers) * band_w + max(0, len(aisle_numbers) - 1) * band_gap
    shelves_area_h = len(shelf_codes) * cell_h + max(0, len(shelf_codes) - 1) * cell_gap_y
    svg_height = header_y + shelves_area_h + footer_h

    aisle_bands = []
    target_coords = None
    for a_idx, a_num in enumerate(aisle_numbers):
        band_x = margin_x + a_idx * (band_w + band_gap)
        cell_x = band_x + (band_w - cell_w) // 2
        cells = []
        for s_idx, s_code in enumerate(shelf_codes):
            cell_y = header_y + s_idx * (cell_h + cell_gap_y)
            is_target = a_num == target_aisle and s_code == target_shelf
            cell_dict = {
                'aisle': a_num,
                'shelf': s_code,
                'x': cell_x,
                'y': cell_y,
                'width': cell_w,
                'height': cell_h,
                'is_target': is_target,
                'center_x': cell_x + cell_w // 2,
                'center_y': cell_y + cell_h // 2,
            }
            if is_target:
                target_coords = cell_dict
            cells.append(cell_dict)
        aisle_bands.append({
            'aisle': a_num,
            'x': band_x,
            'y': 6,
            'width': band_w,
            'height': header_y + shelves_area_h - 2,
            'center_x': band_x + band_w // 2,
            'is_target_aisle': a_num == target_aisle,
            'cells': cells,
        })

    return {
        'target_aisle': target_aisle,
        'target_shelf': target_shelf,
        'label': f'Aisle {target_aisle} - Shelf {target_shelf}',
        'svg_width': svg_width,
        'svg_height': svg_height,
        'entrance_x': margin_x,
        'entrance_y': header_y + shelves_area_h + 8,
        'aisle_bands': aisle_bands,
        'target_coords': target_coords,
    }
