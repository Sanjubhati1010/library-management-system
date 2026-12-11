from decimal import Decimal

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from accounts.permissions import admin_required, safe_redirect, staff_required
from catalog.models import Book
from circulation.models import Issue, Notification

from . import exports, services
from .models import AuditLog, CommunityGoal

User = get_user_model()


@staff_required
@require_GET
def issues_per_month_json(request):
    """Return last 12 months issue counts for Chart.js line chart."""
    return JsonResponse(services.get_issues_per_month_data())


@staff_required
@require_GET
def top_categories_json(request):
    """Return top 5 categories by issue count for Chart.js doughnut chart."""
    return JsonResponse(services.get_top_categories_data())


@staff_required
@require_GET
def most_borrowed_json(request):
    """Return most borrowed books for Chart.js horizontal bar chart."""
    return JsonResponse(services.get_most_borrowed_books_data())


@staff_required
@require_GET
def rising_categories_json(request):
    """Return 30-day category growth percentages for Chart.js rising categories chart."""
    return JsonResponse(services.get_rising_categories_data())


@staff_required
@require_GET
def activity_feed_json(request):
    """Return latest live circulation & catalog audit events for the staff bento dashboard."""
    feed = services.get_live_activity_feed(limit=8)
    payload = [
        {
            'icon': item['icon'],
            'action_label': item['action_label'],
            'pill_class': item['pill_class'],
            'actor': item['actor'],
            'actor_display': item['actor_display'],
            'target': item['target'],
            'summary': item['summary'],
            'relative_time': item['relative_time'],
            'details': item['details'],
            'timestamp': timezone.localtime(item['timestamp']).strftime('%b %d, %H:%M'),
        }
        for item in feed
    ]
    return JsonResponse({'events': payload})


@staff_required
@require_POST
def send_overdue_reminder_view(request, issue_id):
    """Create an in-app overdue reminder notification for the borrower."""
    issue = get_object_or_404(
        Issue.objects.select_related('book', 'member'),
        pk=issue_id,
        return_date__isnull=True,
    )
    Notification.objects.create(
        member=issue.member,
        message=(
            f'Overdue reminder: "{issue.book.title}" was due on '
            f'{issue.due_date:%b %d, %Y} ({issue.days_overdue} day(s) late). '
            f'Current fine: Rs {issue.current_fine_preview}. Please return it promptly.'
        ),
        link=reverse('accounts:my_history'),
    )
    messages.success(
        request,
        f'Sent overdue reminder notification to {issue.member.username}.',
    )
    return safe_redirect(request, 'accounts:home')


@admin_required
def audit_log_list_view(request):
    """Searchable audit log page restricted to administrators."""
    query = request.GET.get('q', '').strip()
    action_filter = request.GET.get('action', '').strip()

    logs = AuditLog.objects.select_related('user').all()
    if query:
        logs = logs.filter(
            Q(user__username__icontains=query)
            | Q(target__icontains=query)
            | Q(details__icontains=query)
        )
    if action_filter:
        logs = logs.filter(action=action_filter)

    paginator = Paginator(logs, 20)
    page_obj = paginator.get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)

    return render(
        request,
        'analytics/audit_logs.html',
        {
            'page_obj': page_obj,
            'query': query,
            'action_filter': action_filter,
            'action_choices': AuditLog.Action.choices,
            'filter_querystring': params.urlencode(),
        },
    )


@admin_required
def inventory_health_view(request):
    """Display paginated inventory health insights for administrators."""
    context = dict(services.get_inventory_health_context())
    context['never_borrowed'] = Paginator(context['never_borrowed'], 15).get_page(
        request.GET.get('nb_page')
    )
    context['stale_books'] = Paginator(context['stale_books'], 15).get_page(
        request.GET.get('stale_page')
    )
    context['low_availability'] = Paginator(context['low_availability'], 15).get_page(
        request.GET.get('low_page')
    )
    return render(request, 'analytics/inventory_health.html', context)


@staff_required
def lost_damaged_report_view(request):
    """Display Lost & Damaged books incident report with summary totals."""
    condition_filter = request.GET.get('condition', '').strip()
    incidents = (
        Issue.objects.filter(
            condition_status__in=[
                Issue.ConditionStatus.LOST,
                Issue.ConditionStatus.DAMAGED,
            ]
        )
        .select_related('book', 'member')
        .order_by('-return_date', '-id')
    )
    if condition_filter in (Issue.ConditionStatus.LOST, Issue.ConditionStatus.DAMAGED):
        filtered = incidents.filter(condition_status=condition_filter)
    else:
        condition_filter = ''
        filtered = incidents

    stats = incidents.aggregate(
        lost_count=Count('id', filter=Q(condition_status=Issue.ConditionStatus.LOST)),
        damaged_count=Count('id', filter=Q(condition_status=Issue.ConditionStatus.DAMAGED)),
        total_charges=Sum('replacement_cost'),
        unpaid_charges=Sum('fine_amount', filter=Q(fine_amount__gt=0, fine_paid=False)),
    )

    paginator = Paginator(filtered, 15)
    page_obj = paginator.get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)

    return render(
        request,
        'analytics/lost_damaged_report.html',
        {
            'page_obj': page_obj,
            'condition_filter': condition_filter,
            'filter_querystring': params.urlencode(),
            'lost_count': stats['lost_count'] or 0,
            'damaged_count': stats['damaged_count'] or 0,
            'total_charges': stats['total_charges'] or Decimal('0.00'),
            'unpaid_charges': stats['unpaid_charges'] or Decimal('0.00'),
        },
    )


@staff_required
def reports_page_view(request):
    """Display library report previews and CSV download actions."""
    today = timezone.localdate()
    overdue_count = Issue.objects.filter(
        return_date__isnull=True,
        due_date__lt=today,
    ).count()
    total_issues_count = Issue.objects.count()
    total_books_count = Book.objects.count()
    never_borrowed_count = (
        Book.objects.annotate(borrow_count=Count('issues'))
        .filter(borrow_count=0)
        .count()
    )
    members = User.objects.filter(role=User.Role.MEMBER).order_by('username')

    return render(
        request,
        'analytics/reports.html',
        {
            'overdue_count': overdue_count,
            'total_issues_count': total_issues_count,
            'total_books_count': total_books_count,
            'never_borrowed_count': never_borrowed_count,
            'members': members,
        },
    )


@staff_required
@require_GET
def export_overdue_csv(request):
    """Export currently overdue issues as CSV, Excel, or PDF."""
    headers, rows = exports.get_overdue_export_dataset()
    return exports.export_dataset_response(
        request.GET.get('format', 'csv'),
        'overdue_books',
        'Overdue Books Report',
        headers,
        rows,
    )


@staff_required
@require_GET
def export_member_history_csv(request):
    """Export member borrowing history as CSV, Excel, or PDF."""
    member_id = request.GET.get('member_id', '').strip()
    headers, rows = exports.get_member_history_export_dataset(member_id)
    return exports.export_dataset_response(
        request.GET.get('format', 'csv'),
        'member_history',
        'Member Borrowing History',
        headers,
        rows,
    )


@staff_required
@require_GET
def export_inventory_csv(request):
    """Export complete book inventory as CSV, Excel, or PDF."""
    headers, rows = exports.get_inventory_export_dataset()
    return exports.export_dataset_response(
        request.GET.get('format', 'csv'),
        'library_inventory',
        'Full Library Inventory',
        headers,
        rows,
    )


@admin_required
@require_POST
def set_community_goal_view(request):
    """Allow admin to set or update the library-wide monthly Community Goal target."""
    today = timezone.localdate()
    raw_target = (request.POST.get('target_books') or '').strip()
    if not raw_target.isdigit() or not (1 <= int(raw_target) <= 50000):
        messages.error(request, 'Please enter a valid monthly community target between 1 and 50,000.')
        return safe_redirect(request, 'accounts:admin_dashboard')

    target_val = int(raw_target)
    goal, _ = CommunityGoal.objects.update_or_create(
        year=today.year,
        month=today.month,
        defaults={'target_books': target_val, 'updated_by': request.user},
    )
    messages.success(
        request,
        f'Updated {today:%B %Y} Community Goal to {goal.target_books} books.',
    )
    return safe_redirect(request, 'accounts:admin_dashboard')


@staff_required
def shelf_map_view(request):
    """Interactive SVG floor plan and 30/90-day borrow heatmap for staff."""
    raw_days = request.GET.get('days', '30').strip()
    days = 90 if raw_days == '90' else 30
    context = services.get_shelf_map_context(days=days)
    return render(request, 'analytics/shelf_map.html', context)
