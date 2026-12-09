import csv

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from accounts.permissions import admin_required, safe_redirect, staff_required
from catalog.models import Book
from circulation.models import Issue, Notification

from . import services
from .models import AuditLog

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
    """Export currently overdue issues as CSV."""
    today = timezone.localdate()
    issues = (
        Issue.objects.filter(return_date__isnull=True, due_date__lt=today)
        .select_related('book', 'member')
        .order_by('due_date', 'id')
    )

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="overdue_books.csv"'
    writer = csv.writer(response)
    writer.writerow([
        'Book Title',
        'ISBN',
        'Member Name',
        'Member Code',
        'Issue Date',
        'Due Date',
        'Days Overdue',
        'Estimated Fine (Rs)',
    ])
    for issue in issues:
        writer.writerow([
            issue.book.title,
            issue.book.isbn,
            issue.member.get_full_name() or issue.member.username,
            issue.member.member_code or '',
            issue.issue_date.isoformat(),
            issue.due_date.isoformat(),
            issue.days_overdue,
            f'{issue.current_fine_preview:.2f}',
        ])
    return response


@staff_required
@require_GET
def export_member_history_csv(request):
    """Export member borrowing history as CSV (optionally filtered by member_id)."""
    member_id = request.GET.get('member_id', '').strip()
    issues = Issue.objects.select_related('book', 'member').order_by('-issue_date', '-id')
    if member_id.isdigit():
        issues = issues.filter(member_id=int(member_id))

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="member_history.csv"'
    writer = csv.writer(response)
    writer.writerow([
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
    ])
    for issue in issues:
        writer.writerow([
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
        ])
    return response


@staff_required
@require_GET
def export_inventory_csv(request):
    """Export complete book inventory including books that were never borrowed."""
    books = (
        Book.objects.select_related('category')
        .annotate(times_borrowed=Count('issues'))
        .order_by('title')
    )

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="library_inventory.csv"'
    writer = csv.writer(response)
    writer.writerow([
        'Title',
        'Author',
        'ISBN',
        'Category',
        'Shelf Location',
        'Total Copies',
        'Available Copies',
        'Times Borrowed',
    ])
    for book in books:
        writer.writerow([
            book.title,
            book.author,
            book.isbn,
            book.category.name if book.category else 'Uncategorized',
            book.shelf_location,
            book.total_copies,
            book.available_copies,
            book.times_borrowed,
        ])
    return response
