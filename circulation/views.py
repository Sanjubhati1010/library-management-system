import re
from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Exists, OuterRef, Q, Value
from django.db.models.functions import Concat
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required, safe_redirect, staff_required
from catalog.models import Book

from . import room_services, services
from .forms import IssueBookForm, LostDamagedForm, ReturnBookForm, RoomBookingForm, RoomForm
from .models import Issue, Notification, Reservation, Room, RoomBooking, Wishlist
from .room_services import RoomBookingError
from .services import CirculationError

User = get_user_model()


def _filter_issues_by_query(queryset, query: str):
    if not query:
        return queryset
    clean_isbn = re.sub(r'[\s-]+', '', query)
    return queryset.filter(
        Q(book__title__icontains=query)
        | Q(book__isbn__icontains=clean_isbn)
        | Q(member__username__icontains=query)
        | Q(member__first_name__icontains=query)
        | Q(member__last_name__icontains=query)
        | Q(member__member_code__icontains=query)
    )


def _with_reservation_flag(queryset):
    active_res = Reservation.objects.filter(
        book=OuterRef('book_id'),
        status__in=[Reservation.Status.WAITING, Reservation.Status.NOTIFIED],
    )
    return queryset.annotate(has_active_reservation=Exists(active_res))


@staff_required
def issue_book_view(request):
    """Issue a book copy to an active library member."""
    member_q = request.GET.get('member_q', '').strip()
    book_q = request.GET.get('book_q', '').strip()

    members = (
        User.objects.filter(role=User.Role.MEMBER)
        .annotate(
            full_name=Concat('first_name', Value(' '), 'last_name'),
            active_issues_count=Count(
                'issues',
                filter=Q(issues__return_date__isnull=True),
            ),
        )
        .order_by('first_name', 'username')
    )
    if member_q:
        members = members.filter(
            Q(member_code__icontains=member_q)
            | Q(username__icontains=member_q)
            | Q(first_name__icontains=member_q)
            | Q(last_name__icontains=member_q)
            | Q(full_name__icontains=member_q)
        )

    books = Book.objects.select_related('category').order_by('title')
    if book_q:
        clean_isbn = re.sub(r'[\s-]+', '', book_q)
        books = books.filter(
            Q(title__icontains=book_q) | Q(isbn__icontains=clean_isbn)
        )

    selected_member_id = request.POST.get('member') or request.GET.get('member') or ''
    selected_book_id = request.POST.get('book') or request.GET.get('book') or ''

    if request.method == 'POST':
        form = IssueBookForm(request.POST)
        if form.is_valid():
            try:
                issue = services.issue_book(
                    book_id=form.cleaned_data['book'],
                    member_id=form.cleaned_data['member'],
                    actor=request.user,
                )
            except CirculationError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(
                    request,
                    f'Issued "{issue.book.title}" to {issue.member.get_full_name() or issue.member.username}. '
                    f'Due on {issue.due_date:%b %d, %Y}.',
                )
                return redirect('circulation:active_issues')
        else:
            messages.error(request, 'Please select both a member and a book.')
    else:
        form = IssueBookForm()

    return render(
        request,
        'circulation/issue_book.html',
        {
            'form': form,
            'members': members,
            'books': books,
            'member_q': member_q,
            'book_q': book_q,
            'selected_member_id': str(selected_member_id),
            'selected_book_id': str(selected_book_id),
            'today': timezone.localdate(),
            'default_due_date': timezone.localdate() + timedelta(days=14),
        },
    )


@staff_required
def return_book_view(request):
    """Select an active issue, set return date, and calculate any overdue fine."""
    if request.method == 'POST':
        form = ReturnBookForm(request.POST)
        if form.is_valid():
            issue_id = form.cleaned_data['issue_id']
            ret_date = form.cleaned_data.get('return_date') or timezone.localdate()
            try:
                issue = services.return_book(
                    issue_id=issue_id,
                    return_date=ret_date,
                    actor=request.user,
                )
            except CirculationError as exc:
                messages.error(request, str(exc))
            else:
                if issue.fine_amount > 0:
                    messages.warning(
                        request,
                        f'Returned "{issue.book.title}". Overdue fine: Rs {issue.fine_amount}.',
                    )
                else:
                    messages.success(
                        request,
                        f'Returned "{issue.book.title}" on time (Fine: Rs 0.00).',
                    )
                return redirect('circulation:return_book')
        else:
            messages.error(request, 'Invalid return submission.')

    query = request.GET.get('q', '').strip()
    active_issues = _filter_issues_by_query(
        Issue.objects.filter(return_date__isnull=True).select_related('book', 'member'),
        query,
    ).order_by('due_date', '-id')

    return render(
        request,
        'circulation/return_book.html',
        {
            'active_issues': active_issues,
            'query': query,
            'today': timezone.localdate(),
        },
    )


@staff_required
@require_POST
def renew_issue_view(request, pk):
    """Renew an active issue by 7 days if eligible."""
    try:
        issue = services.renew_issue(pk, actor=request.user)
    except CirculationError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            f'Renewed "{issue.book.title}". New due date: {issue.due_date:%b %d, %Y}.',
        )
    return safe_redirect(request, 'circulation:active_issues')


@staff_required
@require_POST
def mark_fine_paid_view(request, pk):
    """Mark an issue's overdue fine as paid."""
    try:
        issue = services.mark_fine_paid(pk)
    except CirculationError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            f'Fine of Rs {issue.fine_amount} marked as paid for "{issue.book.title}".',
        )
    return safe_redirect(request, 'circulation:issue_history')


@staff_required
def report_lost_damaged_view(request, pk):
    """Allow staff to mark an active issue as Lost or Damaged with replacement/damage fine."""
    issue = get_object_or_404(
        Issue.objects.select_related('book', 'member'),
        pk=pk,
    )
    if issue.is_returned:
        messages.error(request, 'This issue is already closed.')
        return redirect('circulation:issue_history')

    if request.method == 'POST':
        form = LostDamagedForm(request.POST)
        if form.is_valid():
            try:
                updated = services.report_lost_or_damaged(
                    issue_id=issue.pk,
                    condition_status=form.cleaned_data['condition_status'],
                    cost=form.cleaned_data['replacement_cost'],
                    notes=form.cleaned_data['notes'],
                    reduce_copies=form.cleaned_data['reduce_copies'],
                    actor=request.user,
                )
            except CirculationError as exc:
                messages.error(request, str(exc))
            else:
                messages.warning(
                    request,
                    f'Marked "{updated.book.title}" as {updated.get_condition_status_display()} '
                    f'with fine Rs {updated.fine_amount}.',
                )
                return redirect('analytics:lost_damaged_report')
        else:
            messages.error(request, 'Please correct the form errors below.')
    else:
        form = LostDamagedForm()

    return render(
        request,
        'circulation/report_lost_damaged.html',
        {'issue': issue, 'form': form},
    )


@admin_required
@require_POST
def waive_fine_view(request, pk):
    """Allow an administrator to waive an issue's unpaid fine."""
    try:
        issue = services.waive_fine(pk, request.user)
    except CirculationError as exc:
        messages.error(request, str(exc))
    else:
        messages.info(
            request,
            f'Fine of Rs {issue.fine_amount} waived for "{issue.book.title}".',
        )
    return safe_redirect(request, 'circulation:issue_history')


@staff_required
def report_lost_damaged_view(request, pk):
    """Allow staff to mark an active issue as Lost or Damaged with replacement/damage fine."""
    issue = get_object_or_404(
        Issue.objects.select_related('book', 'member'),
        pk=pk,
    )
    if issue.is_returned:
        messages.error(request, 'This issue is already closed.')
        return redirect('circulation:issue_history')

    if request.method == 'POST':
        form = LostDamagedForm(request.POST)
        if form.is_valid():
            try:
                updated = services.report_lost_or_damaged(
                    issue_id=issue.pk,
                    condition_status=form.cleaned_data['condition_status'],
                    cost=form.cleaned_data['replacement_cost'],
                    notes=form.cleaned_data['notes'],
                    reduce_copies=form.cleaned_data['reduce_copies'],
                    actor=request.user,
                )
            except CirculationError as exc:
                messages.error(request, str(exc))
            else:
                messages.warning(
                    request,
                    f'Marked "{updated.book.title}" as {updated.get_condition_status_display()} '
                    f'with fine Rs {updated.fine_amount}.',
                )
                return redirect('analytics:lost_damaged_report')
        else:
            messages.error(request, 'Please correct the form errors below.')
    else:
        form = LostDamagedForm()

    return render(
        request,
        'circulation/report_lost_damaged.html',
        {'issue': issue, 'form': form},
    )


@staff_required
def active_issues_view(request):
    """List all currently active (unreturned) issues, highlighting overdue ones."""
    query = request.GET.get('q', '').strip()
    issues = _with_reservation_flag(
        _filter_issues_by_query(
            Issue.objects.filter(return_date__isnull=True).select_related('book', 'member'),
            query,
        )
    ).order_by('due_date', '-id')

    paginator = Paginator(issues, 15)
    page_obj = paginator.get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)

    return render(
        request,
        'circulation/active_issues.html',
        {
            'page_obj': page_obj,
            'query': query,
            'filter_querystring': params.urlencode(),
            'today': timezone.localdate(),
        },
    )


@staff_required
def overdue_issues_view(request):
    """List all overdue active issues highlighted in red."""
    today = timezone.localdate()
    query = request.GET.get('q', '').strip()
    issues = _with_reservation_flag(
        _filter_issues_by_query(
            Issue.objects.filter(
                return_date__isnull=True,
                due_date__lt=today,
            ).select_related('book', 'member'),
            query,
        )
    ).order_by('due_date', '-id')

    paginator = Paginator(issues, 15)
    page_obj = paginator.get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)

    return render(
        request,
        'circulation/overdue_issues.html',
        {
            'page_obj': page_obj,
            'query': query,
            'filter_querystring': params.urlencode(),
            'today': today,
        },
    )


@staff_required
def issue_history_view(request):
    """Display full circulation history with status and fine filters."""
    today = timezone.localdate()
    query = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()
    fine_filter = request.GET.get('fine_status', '').strip()

    issues = _with_reservation_flag(
        _filter_issues_by_query(
            Issue.objects.select_related('book', 'member').all(),
            query,
        )
    )

    if status_filter == 'active':
        issues = issues.filter(return_date__isnull=True)
    elif status_filter == 'overdue':
        issues = issues.filter(return_date__isnull=True, due_date__lt=today)
    elif status_filter == 'returned':
        issues = issues.filter(return_date__isnull=False)

    if fine_filter == 'unpaid':
        issues = issues.filter(fine_amount__gt=0, fine_paid=False)
    elif fine_filter == 'paid':
        issues = issues.filter(fine_amount__gt=0, fine_paid=True, fine_waived=False)
    elif fine_filter == 'waived':
        issues = issues.filter(fine_waived=True)

    issues = issues.order_by('-issue_date', '-id')
    paginator = Paginator(issues, 15)
    page_obj = paginator.get_page(request.GET.get('page'))

    params = request.GET.copy()
    params.pop('page', None)

    return render(
        request,
        'circulation/issue_history.html',
        {
            'page_obj': page_obj,
            'query': query,
            'status_filter': status_filter,
            'fine_filter': fine_filter,
            'filter_querystring': params.urlencode(),
            'is_admin_user': request.user.is_superuser or request.user.role == User.Role.ADMIN,
        },
    )


@login_required
@require_POST
def reserve_book_view(request, book_id):
    """Create a reservation for the logged-in member."""
    try:
        reservation = services.reserve_book(book_id=book_id, member_id=request.user.pk)
    except CirculationError as exc:
        messages.error(request, str(exc))
    else:
        pos = reservation.queue_position
        messages.success(
            request,
            f'Reserved "{reservation.book.title}". You are #{pos} in the queue.',
        )
    return redirect('catalog:book_detail', pk=book_id)


@login_required
@require_POST
def cancel_reservation_view(request, pk):
    """Cancel an active waiting or notified reservation."""
    try:
        reservation = services.cancel_reservation(pk, request.user)
    except CirculationError as exc:
        messages.error(request, str(exc))
    else:
        messages.info(
            request,
            f'Reservation for "{reservation.book.title}" has been cancelled.',
        )
    return safe_redirect(request, 'circulation:my_reservations')


@login_required
def my_reservations_view(request):
    """Display the logged-in member's active and past reservations."""
    reservations = (
        Reservation.objects.filter(member=request.user)
        .select_related('book', 'book__category')
        .order_by('-reserved_on', '-id')
    )
    active_reservations = services.attach_queue_positions([
        r for r in reservations
        if r.status in (Reservation.Status.WAITING, Reservation.Status.NOTIFIED)
    ])
    past_reservations = [
        r for r in reservations
        if r.status in (Reservation.Status.FULFILLED, Reservation.Status.CANCELLED)
    ]
    return render(
        request,
        'circulation/my_reservations.html',
        {
            'active_reservations': active_reservations,
            'past_reservations': past_reservations,
        },
    )


@login_required
def wishlist_view(request):
    """Display the logged-in member's wishlisted books."""
    items = (
        Wishlist.objects.filter(member=request.user)
        .select_related('book', 'book__category')
        .order_by('-created_at', '-id')
    )
    return render(request, 'circulation/wishlist.html', {'wishlist_items': items})


@login_required
@require_POST
def toggle_wishlist_view(request, book_id):
    """Add or remove a book from the logged-in member's wishlist."""
    try:
        added = services.toggle_wishlist(book_id, request.user)
    except CirculationError as exc:
        messages.error(request, str(exc))
    else:
        if added:
            messages.success(request, 'Added book to your wishlist.')
        else:
            messages.info(request, 'Removed book from your wishlist.')
    return safe_redirect(request, reverse('catalog:book_detail', args=[book_id]))


@login_required
def mark_notification_read_view(request, pk):
    """Mark a notification as read and navigate to its target link."""
    notification = get_object_or_404(Notification, pk=pk, member=request.user)
    if not notification.is_read:
        notification.is_read = True
        notification.save(update_fields=['is_read'])
    if notification.link:
        return redirect(notification.link)
    return redirect('accounts:home')


@login_required
@require_POST
def mark_all_notifications_read_view(request):
    """Mark all unread notifications for the current user as read."""
    Notification.objects.filter(member=request.user, is_read=False).update(is_read=True)
    messages.info(request, 'All notifications marked as read.')
    return safe_redirect(request, 'accounts:home')


@login_required
def room_schedule_view(request):
    """Display the weekly study room availability grid and handle slot bookings."""
    active_rooms = list(Room.objects.filter(is_active=True).order_by('name'))

    selected_room = None
    room_param = request.GET.get('room') or request.POST.get('room')
    if room_param and str(room_param).isdigit():
        selected_room = next(
            (r for r in active_rooms if r.pk == int(room_param)),
            None,
        )
    if selected_room is None and active_rooms:
        selected_room = active_rooms[0]

    week_param = request.GET.get('week', '').strip()
    target_date = None
    if week_param:
        try:
            target_date = date.fromisoformat(week_param)
        except ValueError:
            target_date = None
    week_start = room_services.get_week_start(target_date)

    if request.method == 'POST':
        form = RoomBookingForm(request.POST)
        if form.is_valid():
            cd = form.cleaned_data
            try:
                booking = room_services.create_room_booking(
                    room_id=cd['room'].pk,
                    member=request.user,
                    booking_date=cd['date'],
                    start_time=cd['start_time'],
                    end_time=cd['end_time'],
                    purpose=cd.get('purpose', ''),
                )
            except RoomBookingError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(
                    request,
                    (
                        f'Booked {booking.room.name} on {booking.date:%b %d, %Y} '
                        f'from {booking.start_time:%H:%M} to {booking.end_time:%H:%M}.'
                    ),
                )
                return redirect(
                    f"{reverse('circulation:room_schedule')}?room={booking.room.pk}"
                    f"&week={room_services.get_week_start(booking.date).isoformat()}"
                )
        else:
            messages.error(request, 'Please fix the highlighted booking fields.')
    else:
        form = RoomBookingForm(
            initial={
                'room': selected_room.pk if selected_room else None,
                'date': timezone.localdate(),
                'start_time': '10:00',
                'end_time': '11:00',
            }
        )

    grid = room_services.build_weekly_room_grid(selected_room, week_start, request.user)
    today = timezone.localdate()
    my_bookings = list(
        RoomBooking.objects.filter(
            member=request.user,
            status=RoomBooking.Status.CONFIRMED,
            date__gte=today,
        )
        .select_related('room')
        .order_by('date', 'start_time')
    )
    is_admin_user = request.user.is_superuser or request.user.role == User.Role.ADMIN

    return render(
        request,
        'circulation/room_schedule.html',
        {
            'rooms': active_rooms,
            'selected_room': selected_room,
            'grid': grid,
            'form': form,
            'my_bookings': my_bookings,
            'is_admin_user': is_admin_user,
        },
    )


@login_required
@require_POST
def cancel_room_booking_view(request, pk):
    """Cancel a confirmed study room booking."""
    try:
        booking = room_services.cancel_room_booking(pk, request.user)
    except RoomBookingError as exc:
        messages.error(request, str(exc))
    else:
        messages.info(
            request,
            f'Cancelled booking for {booking.room.name} on {booking.date:%b %d, %Y}.',
        )
    return safe_redirect(request, 'circulation:room_schedule')


@admin_required
def room_manage_view(request):
    """Admin view to list and create study rooms."""
    if request.method == 'POST':
        form = RoomForm(request.POST)
        if form.is_valid():
            room = form.save()
            messages.success(request, f'Study room "{room.name}" created.')
            return redirect('circulation:room_manage')
        messages.error(request, 'Please fix the errors below.')
    else:
        form = RoomForm()

    rooms = Room.objects.annotate(
        upcoming_count=Count(
            'bookings',
            filter=Q(
                bookings__status=RoomBooking.Status.CONFIRMED,
                bookings__date__gte=timezone.localdate(),
            ),
        )
    ).order_by('name')
    return render(
        request,
        'circulation/room_manage.html',
        {'rooms': rooms, 'form': form, 'is_edit': False},
    )


@admin_required
def room_edit_view(request, pk):
    """Admin view to edit a study room."""
    room = get_object_or_404(Room, pk=pk)
    if request.method == 'POST':
        form = RoomForm(request.POST, instance=room)
        if form.is_valid():
            room = form.save()
            messages.success(request, f'Updated study room "{room.name}".')
            return redirect('circulation:room_manage')
        messages.error(request, 'Please fix the errors below.')
    else:
        form = RoomForm(instance=room)

    rooms = Room.objects.all().order_by('name')
    return render(
        request,
        'circulation/room_manage.html',
        {'rooms': rooms, 'form': form, 'editing_room': room, 'is_edit': True},
    )


@admin_required
@require_POST
def room_delete_view(request, pk):
    """Admin endpoint to remove a study room."""
    room = get_object_or_404(Room, pk=pk)
    name = room.name
    room.delete()
    messages.info(request, f'Removed study room "{name}".')
    return redirect('circulation:room_manage')

