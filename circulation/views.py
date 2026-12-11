import base64
import json
import re
from datetime import date, timedelta
from io import BytesIO

import qrcode
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Exists, OuterRef, Q, Value
from django.db.models.functions import Concat
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from accounts.permissions import admin_required, safe_redirect, staff_required
from catalog.models import Book, BookNote, Category
from catalog.services import create_book_note, validate_book_note_text

from . import room_services, services
from .forms import (
    BlindDateRequestForm,
    IssueBookForm,
    LostDamagedForm,
    ReturnBookForm,
    RoomBookingForm,
    RoomForm,
)
from .models import (
    BlindDatePick,
    Issue,
    Notification,
    Reservation,
    Room,
    RoomBooking,
    TimeCapsule,
    Wishlist,
)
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

    books_list = list(books)
    book_ids = [b.pk for b in books_list]
    notes_by_book: dict[int, list[dict]] = {}
    if book_ids:
        for note in BookNote.objects.filter(
            book_id__in=book_ids,
            is_hidden=False,
        ).order_by('-created_at', '-id'):
            bucket = notes_by_book.setdefault(note.book_id, [])
            if len(bucket) < 3:
                bucket.append({
                    'text': note.text,
                    'date': note.created_at.strftime('%b %d, %Y'),
                })
    for b in books_list:
        b.reader_notes_json = json.dumps(notes_by_book.get(b.pk, []))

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
                request.session['lms_stamp_slip'] = {
                    'label': 'ISSUED',
                    'meta': f'{issue.book.title[:30]} · DUE {issue.due_date:%d %b}'.upper(),
                    'variant': 'issued',
                }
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

    pending_blind_dates = list(
        BlindDatePick.objects.filter(status=BlindDatePick.Status.PENDING_PICKUP)
        .select_related('member', 'book', 'genre')
        .order_by('created_at', 'id')
    )

    return render(
        request,
        'circulation/issue_book.html',
        {
            'form': form,
            'members': members,
            'books': books_list,
            'pending_blind_dates': pending_blind_dates,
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
    """Select an active issue, set return date, optionally leave a pass-it-on note, and calculate fine."""
    if request.method == 'POST':
        form = ReturnBookForm(request.POST)
        if form.is_valid():
            issue_id = form.cleaned_data['issue_id']
            ret_date = form.cleaned_data.get('return_date') or timezone.localdate()
            raw_note = (form.cleaned_data.get('reader_note') or '').strip()
            raw_capsule = (form.cleaned_data.get('time_capsule_message') or '').strip()
            cleaned_note = ''
            note_error = None
            if raw_note:
                try:
                    cleaned_note = validate_book_note_text(raw_note)
                except ValidationError as exc:
                    note_error = exc.messages[0] if exc.messages else str(exc)

            if note_error:
                messages.error(request, note_error)
            else:
                try:
                    issue = services.return_book(
                        issue_id=issue_id,
                        return_date=ret_date,
                        actor=request.user,
                    )
                except CirculationError as exc:
                    messages.error(request, str(exc))
                else:
                    if cleaned_note:
                        create_book_note(
                            book=issue.book,
                            author=issue.member,
                            raw_text=cleaned_note,
                        )
                    if raw_capsule:
                        capsule = services.create_time_capsule(
                            member=issue.member,
                            book=issue.book,
                            raw_message=raw_capsule,
                        )
                        messages.info(
                            request,
                            f'Time capsule sealed until {capsule.deliver_on:%b %d, %Y}.',
                        )
                    request.session['lms_stamp_slip'] = {
                        'label': 'RETURNED',
                        'meta': f'{issue.book.title[:30]} · FINE RS {issue.fine_amount}'.upper(),
                        'variant': 'overdue' if issue.fine_amount > 0 else 'available',
                    }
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
    active_issues_qs = _filter_issues_by_query(
        Issue.objects.filter(return_date__isnull=True).select_related('book', 'member'),
        query,
    ).order_by('due_date', '-id')
    paginator = Paginator(active_issues_qs, 15)
    page_obj = paginator.get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)

    return render(
        request,
        'circulation/return_book.html',
        {
            'active_issues': page_obj,
            'page_obj': page_obj,
            'filter_querystring': params.urlencode(),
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
        request.session['lms_stamp_slip'] = {
            'label': 'PAID',
            'meta': f'RS {issue.fine_amount} · {issue.book.title[:28]}'.upper(),
            'variant': 'available',
        }
        messages.success(
            request,
            f'Fine of Rs {issue.fine_amount} marked as paid for "{issue.book.title}".',
        )
    return safe_redirect(request, 'circulation:issue_history')


def _can_access_issue_billing(user, issue: Issue) -> bool:
    return bool(
        user.is_authenticated
        and (
            issue.member_id == user.pk
            or user.is_superuser
            or user.role in ('admin', 'librarian')
        )
    )


def _build_upi_demo_qr_uri(issue: Issue) -> str:
    payload = (
        f'upi://pay?pa=libraryhub.demo@upi&pn=LibraryHub'
        f'&am={issue.fine_amount:.2f}&cu=INR&tn=Fine-Issue-{issue.pk}'
    )
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=7,
        border=2,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color='#1B1A17', back_color='#FFFFFF')
    buf = BytesIO()
    img.save(buf, format='PNG')
    b64 = base64.b64encode(buf.getvalue()).decode('ascii')
    return f'data:image/png;base64,{b64}'


@login_required
def pay_fine_demo_view(request, pk):
    """Simulated UPI-style fine payment demo flow with mock confirmation."""
    issue = get_object_or_404(Issue.objects.select_related('book', 'member'), pk=pk)
    if not _can_access_issue_billing(request.user, issue):
        raise PermissionDenied
    if issue.fine_amount <= 0:
        messages.info(request, 'This loan has no fine balance to settle.')
        return redirect('accounts:my_history')

    if request.method == 'POST':
        if not issue.fine_paid:
            try:
                issue = services.mark_fine_paid(issue.pk)
            except CirculationError as exc:
                messages.error(request, str(exc))
                return redirect('circulation:pay_fine_demo', pk=issue.pk)
            Notification.objects.create(
                member=issue.member,
                message=f'Demo online payment confirmed: Rs {issue.fine_amount} settled for "{issue.book.title}".',
                link=reverse('circulation:fine_receipt_pdf', args=[issue.pk]),
            )
            request.session['lms_stamp_slip'] = {
                'label': 'FINE PAID',
                'meta': f'DEMO UPI · RS {issue.fine_amount}'.upper(),
                'variant': 'available',
            }
            messages.success(
                request,
                f'Demo payment confirmed! Fine of Rs {issue.fine_amount} settled.',
            )
        return redirect('circulation:pay_fine_demo', pk=issue.pk)

    return render(
        request,
        'circulation/pay_fine_demo.html',
        {
            'issue': issue,
            'upi_qr_uri': _build_upi_demo_qr_uri(issue),
        },
    )


@login_required
def fine_receipt_pdf_view(request, pk):
    """Generate a printable PDF fine receipt for an issue."""
    issue = get_object_or_404(Issue.objects.select_related('book', 'member'), pk=pk)
    if not _can_access_issue_billing(request.user, issue):
        raise PermissionDenied

    buf = BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    page_w, page_h = A4
    margin = 20 * mm

    pdf.setTitle(f'LibraryHub Fine Receipt #{issue.pk}')
    pdf.setFillColor(colors.HexColor('#171A21'))
    pdf.rect(margin, page_h - 46 * mm, page_w - 2 * margin, 26 * mm, stroke=0, fill=1)

    pdf.setFillColor(colors.HexColor('#FFB020'))
    pdf.setFont('Helvetica-Bold', 16)
    pdf.drawString(margin + 8 * mm, page_h - 30 * mm, 'LibraryHub — Fine Payment Receipt')
    pdf.setFillColor(colors.HexColor('#ECE7DD'))
    pdf.setFont('Helvetica', 9)
    pdf.drawString(
        margin + 8 * mm,
        page_h - 38 * mm,
        f'Receipt #LH-DEMO-{issue.pk} · Generated {timezone.localtime():%b %d, %Y %H:%M} · DEMO MODE RECEIPT',
    )

    y = page_h - 62 * mm
    status_text = 'WAIVED' if issue.fine_waived else ('PAID (DEMO UPI)' if issue.fine_paid else 'UNPAID (PRO-FORMA)')
    rows = [
        ('Member Name', issue.member.get_full_name() or issue.member.username),
        ('Member Code', issue.member.member_code or issue.member.username),
        ('Book Title', issue.book.title),
        ('ISBN', issue.book.isbn),
        ('Issue Date', issue.issue_date.strftime('%b %d, %Y')),
        ('Due Date', issue.due_date.strftime('%b %d, %Y')),
        ('Return Date', issue.return_date.strftime('%b %d, %Y') if issue.return_date else 'Active Loan'),
        ('Fine Amount', f'Rs {issue.fine_amount:.2f}'),
        ('Payment Status', status_text),
    ]
    for label, val in rows:
        pdf.setFont('Helvetica-Bold', 10)
        pdf.setFillColor(colors.HexColor('#444444'))
        pdf.drawString(margin, y, f'{label}:')
        pdf.setFont('Helvetica', 10)
        pdf.setFillColor(colors.HexColor('#111111'))
        pdf.drawString(margin + 48 * mm, y, str(val)[:68])
        y -= 9 * mm

    pdf.setStrokeColor(colors.HexColor('#CCCCCC'))
    pdf.line(margin, y - 4 * mm, page_w - margin, y - 4 * mm)
    pdf.setFont('Helvetica-Oblique', 8.5)
    pdf.setFillColor(colors.HexColor('#666666'))
    pdf.drawString(
        margin,
        y - 12 * mm,
        'Note: This receipt was generated by LibraryHub Demo Mode. No real financial transaction occurred.',
    )
    pdf.save()

    resp = HttpResponse(buf.getvalue(), content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="fine_receipt_{issue.pk}.pdf"'
    return resp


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
        request.session['lms_stamp_slip'] = {
            'label': f'RESERVED #{pos}',
            'meta': f'{reservation.book.title[:34]}'.upper(),
            'variant': 'reserved',
        }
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
    past_list = [
        r for r in reservations
        if r.status in (Reservation.Status.FULFILLED, Reservation.Status.CANCELLED)
    ]
    past_paginator = Paginator(past_list, 12)
    past_page_obj = past_paginator.get_page(request.GET.get('page'))
    return render(
        request,
        'circulation/my_reservations.html',
        {
            'active_reservations': active_reservations,
            'past_reservations': past_page_obj,
            'past_page_obj': past_page_obj,
        },
    )


@login_required
def wishlist_view(request):
    """Display the logged-in member's paginated wishlisted books."""
    items_qs = (
        Wishlist.objects.filter(member=request.user)
        .select_related('book', 'book__category')
        .order_by('-created_at', '-id')
    )
    paginator = Paginator(items_qs, 12)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(
        request,
        'circulation/wishlist.html',
        {'wishlist_items': page_obj, 'page_obj': page_obj},
    )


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


@login_required
def blind_date_view(request):
    """Mystery Pick Blind Date page: draw a wrapped pick, confirm, unwrap/reveal, and rate."""
    categories = Category.objects.order_by('name')
    if request.method == 'POST':
        form = BlindDateRequestForm(request.POST, categories=categories)
        if form.is_valid():
            genre_id = form.cleaned_data.get('genre')
            category = (
                Category.objects.filter(pk=int(genre_id)).first()
                if genre_id and str(genre_id).isdigit()
                else None
            )
            mood = form.cleaned_data['mood']
            try:
                services.pick_blind_date_book(
                    member=request.user,
                    category=category,
                    mood=mood,
                )
            except CirculationError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(
                    request,
                    'We wrapped a mystery volume for you! Review the 3 hints and confirm to send it to the desk.',
                )
                return redirect('circulation:blind_date')
    else:
        form = BlindDateRequestForm(categories=categories)

    picks = list(
        BlindDatePick.objects.filter(member=request.user)
        .exclude(status=BlindDatePick.Status.CANCELLED)
        .select_related('book', 'genre', 'issue')
        .order_by('-created_at', '-id')
    )
    current_picks = [
        p
        for p in picks
        if p.status in (
            BlindDatePick.Status.SUGGESTED,
            BlindDatePick.Status.PENDING_PICKUP,
            BlindDatePick.Status.ISSUED,
        )
    ]
    needs_rating_picks = [
        p
        for p in picks
        if p.status == BlindDatePick.Status.RETURNED and p.surprise_rating is None
    ]
    past_picks = [
        p
        for p in picks
        if p.status == BlindDatePick.Status.RETURNED and p.surprise_rating is not None
    ]

    return render(
        request,
        'circulation/blind_date.html',
        {
            'form': form,
            'current_picks': current_picks,
            'needs_rating_picks': needs_rating_picks,
            'past_picks': past_picks,
        },
    )


@login_required
@require_POST
def blind_date_confirm_view(request, pk):
    """Confirm a suggested Blind Date pick and route it to the librarian issue desk."""
    try:
        services.confirm_blind_date_pick(pk, request.user)
    except CirculationError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            'Confirmed! Visit the circulation desk — a librarian has your Blind Date request ready.',
        )
    return redirect('circulation:blind_date')


@login_required
@require_POST
def blind_date_cancel_view(request, pk):
    """Cancel an unissued Blind Date suggestion or pickup request."""
    try:
        services.cancel_blind_date_pick(pk, request.user)
    except CirculationError as exc:
        messages.error(request, str(exc))
    else:
        messages.info(request, 'Blind Date pick cleared. Feel free to draw a fresh mystery!')
    return redirect('circulation:blind_date')


@login_required
@require_POST
def blind_date_reveal_view(request, pk):
    """Unwrap an issued Blind Date book so the member sees its title, author, and cover."""
    try:
        pick = services.reveal_blind_date_pick(pk, request.user)
    except CirculationError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            f'Surprise unwrapped! Your Mystery Pick is "{pick.book.title}" by {pick.book.author}.',
        )
    return redirect('circulation:blind_date')


@login_required
@require_POST
def blind_date_rate_view(request, pk):
    """Save a 1-5 surprise rating after returning a Blind Date book."""
    raw_rating = request.POST.get('surprise_rating', '')
    if not str(raw_rating).isdigit():
        messages.error(request, 'Please select a rating between 1 and 5.')
        return redirect('circulation:blind_date')
    try:
        services.rate_blind_date_pick(pk, request.user, int(raw_rating))
    except CirculationError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, 'Thanks for rating your Blind Date surprise!')
    return redirect('circulation:blind_date')


@login_required
def my_capsules_view(request):
    """Show sealed and opened Time Capsules, and allow sealing a capsule for returned books."""
    returned_book_ids = list(
        Issue.objects.filter(member=request.user, return_date__isnull=False)
        .values_list('book_id', flat=True)
        .distinct()
    )
    returned_books = Book.objects.filter(pk__in=returned_book_ids).order_by('title')

    if request.method == 'POST':
        book_id = request.POST.get('book_id', '')
        raw_message = request.POST.get('message', '')
        target_book = (
            returned_books.filter(pk=int(book_id)).first()
            if str(book_id).isdigit()
            else None
        )
        if target_book is None:
            messages.error(request, 'Select a book you have finished returning.')
        else:
            try:
                capsule = services.create_time_capsule(
                    member=request.user,
                    book=target_book,
                    raw_message=raw_message,
                )
            except CirculationError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(
                    request,
                    f'Time Capsule sealed for "{target_book.title}"! Unlocks on {capsule.deliver_on:%b %d, %Y}.',
                )
                return redirect('circulation:my_capsules')

    capsules = list(
        TimeCapsule.objects.filter(member=request.user)
        .select_related('book')
        .order_by('-delivered', 'deliver_on', '-created_at')
    )
    today = timezone.localdate()
    opened_list = [c for c in capsules if c.delivered]
    sealed_list = []
    for c in capsules:
        if not c.delivered:
            c.days_until_open = max(0, (c.deliver_on - today).days)
            sealed_list.append(c)

    opened_page_obj = Paginator(opened_list, 12).get_page(request.GET.get('opened_page'))
    sealed_page_obj = Paginator(sealed_list, 12).get_page(request.GET.get('sealed_page'))

    return render(
        request,
        'circulation/my_capsules.html',
        {
            'opened_capsules': opened_page_obj,
            'opened_page_obj': opened_page_obj,
            'sealed_capsules': sealed_page_obj,
            'sealed_page_obj': sealed_page_obj,
            'sealed_total': len(sealed_list),
            'returned_books': returned_books,
            'default_deliver_on': services.add_six_months(today),
        },
    )

