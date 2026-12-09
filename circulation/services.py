from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from analytics.models import AuditLog
from catalog.models import Book

from .models import Issue, Notification, Reservation, Wishlist

User = get_user_model()

MAX_ACTIVE_ISSUES = 3
DEFAULT_LOAN_DAYS = 14
RENEWAL_DAYS = 7
RESERVATION_HOLD_HOURS = 48
MAX_FINE_CAP = Decimal('200.00')


class CirculationError(Exception):
    """Domain validation error raised by circulation service operations."""


def calculate_fine(due_date: date, return_date: date | None = None) -> Decimal:
    """
    Calculate overdue fine from due_date to return_date (or today).

    Rate: Rs 2/day for the first 7 days, Rs 5/day thereafter, capped at Rs 200.
    """
    effective_date = return_date or timezone.localdate()
    days_late = (effective_date - due_date).days
    if days_late <= 0:
        return Decimal('0.00')

    if days_late <= 7:
        amount = Decimal(days_late * 2)
    else:
        amount = Decimal(7 * 2 + (days_late - 7) * 5)

    return min(amount, MAX_FINE_CAP).quantize(Decimal('0.01'))


def notify_next_waiting_reservation(book: Book) -> Reservation | None:
    """
    Promote the earliest waiting reservation for `book` to 'notified' if an
    unallocated available copy exists, and create an in-app notification.
    """
    notified_count = Reservation.objects.filter(
        book=book,
        status=Reservation.Status.NOTIFIED,
    ).count()
    if book.available_copies <= notified_count:
        return None

    next_res = (
        Reservation.objects.select_for_update()
        .select_related('member')
        .filter(book=book, status=Reservation.Status.WAITING)
        .order_by('reserved_on', 'id')
        .first()
    )
    if next_res is None:
        return None

    now = timezone.now()
    next_res.status = Reservation.Status.NOTIFIED
    next_res.notified_at = now
    next_res.expires_at = now + timedelta(hours=RESERVATION_HOLD_HOURS)
    next_res.save(update_fields=['status', 'notified_at', 'expires_at'])

    Notification.objects.create(
        member=next_res.member,
        message=(
            f'"{book.title}" is now available for pickup! '
            f'Please collect it within {RESERVATION_HOLD_HOURS} hours.'
        ),
        link=reverse('circulation:my_reservations'),
    )
    return next_res


def notify_wishlist_available(book: Book, exclude_member_ids=None) -> int:
    """Notify members who wishlisted `book` when copies become available."""
    if book.available_copies <= 0:
        return 0

    exclude_ids = set(exclude_member_ids or ())
    wishlist_entries = Wishlist.objects.filter(book=book).select_related('member')
    notified = 0
    for entry in wishlist_entries:
        if entry.member_id in exclude_ids:
            continue
        Notification.objects.create(
            member=entry.member,
            message=f'Good news! Your wishlisted book "{book.title}" is now available.',
            link=reverse('catalog:book_detail', args=[book.pk]),
        )
        notified += 1
    return notified


def issue_book(book_id: int, member_id: int, actor=None) -> Issue:
    """
    Issue a book to an active member inside an atomic transaction.

    Enforces stock availability, active membership, max 3 active issues,
    no duplicate active loan of the same book, and reservation holds.
    """
    with transaction.atomic():
        try:
            book = Book.objects.select_for_update().get(pk=book_id)
        except Book.DoesNotExist as exc:
            raise CirculationError('Selected book does not exist.') from exc

        try:
            member = User.objects.select_for_update().get(pk=member_id)
        except User.DoesNotExist as exc:
            raise CirculationError('Selected member does not exist.') from exc

        if not member.is_active_member:
            raise CirculationError(
                f'Member "{member.username}" is inactive and cannot borrow books.'
            )

        if book.available_copies <= 0:
            raise CirculationError(
                f'"{book.title}" has no available copies right now.'
            )

        member_reservation = (
            Reservation.objects.select_for_update()
            .filter(
                book=book,
                member=member,
                status__in=[Reservation.Status.NOTIFIED, Reservation.Status.WAITING],
            )
            .order_by('reserved_on', 'id')
            .first()
        )

        other_notified_count = (
            Reservation.objects.filter(
                book=book,
                status=Reservation.Status.NOTIFIED,
            )
            .exclude(member=member)
            .count()
        )
        if member_reservation is None or member_reservation.status != Reservation.Status.NOTIFIED:
            if book.available_copies <= other_notified_count:
                raise CirculationError(
                    f'"{book.title}" is currently held for a notified reservation.'
                )

        active_issues = Issue.objects.filter(
            member=member,
            return_date__isnull=True,
        )
        if active_issues.count() >= MAX_ACTIVE_ISSUES:
            raise CirculationError(
                f'Borrowing limit reached: "{member.username}" already has '
                f'{MAX_ACTIVE_ISSUES} active issues.'
            )

        if active_issues.filter(book=book).exists():
            raise CirculationError(
                f'"{member.username}" already holds an active copy of "{book.title}".'
            )

        due_date = timezone.localdate() + timedelta(days=DEFAULT_LOAN_DAYS)
        issue = Issue.objects.create(
            book=book,
            member=member,
            due_date=due_date,
        )
        book.available_copies -= 1
        book.save(update_fields=['available_copies'])

        if member_reservation is not None:
            member_reservation.status = Reservation.Status.FULFILLED
            member_reservation.save(update_fields=['status'])

        AuditLog.objects.create(
            user=actor if (actor is not None and getattr(actor, 'is_authenticated', False)) else None,
            action=AuditLog.Action.ISSUE,
            target=f'{book.title} ({book.isbn})',
            details=f'Issued to {member.username} (due {due_date:%Y-%m-%d}).',
        )

        return issue


def return_book(issue_id: int, return_date: date | None = None, actor=None) -> Issue:
    """
    Return an active issue inside an atomic transaction, calculating any fine,
    restoring book availability, and notifying queued/wishlist members.
    """
    with transaction.atomic():
        try:
            issue = (
                Issue.objects.select_for_update()
                .select_related('book', 'member')
                .get(pk=issue_id)
            )
        except Issue.DoesNotExist as exc:
            raise CirculationError('Issue record not found.') from exc

        if issue.return_date is not None:
            raise CirculationError('This book has already been returned.')

        effective_return_date = return_date or timezone.localdate()
        if effective_return_date < issue.issue_date:
            raise CirculationError('Return date cannot be earlier than the issue date.')

        issue.return_date = effective_return_date
        issue.fine_amount = calculate_fine(issue.due_date, effective_return_date)
        issue.save(update_fields=['return_date', 'fine_amount'])

        book = Book.objects.select_for_update().get(pk=issue.book_id)
        was_unavailable = book.available_copies == 0
        book.available_copies = min(book.total_copies, book.available_copies + 1)
        book.save(update_fields=['available_copies'])

        notified_res = notify_next_waiting_reservation(book)
        if was_unavailable and book.available_copies > 0:
            exclude_ids = {issue.member_id}
            if notified_res is not None:
                exclude_ids.add(notified_res.member_id)
            notify_wishlist_available(book, exclude_member_ids=exclude_ids)

        AuditLog.objects.create(
            user=actor if (actor is not None and getattr(actor, 'is_authenticated', False)) else None,
            action=AuditLog.Action.RETURN,
            target=f'{book.title} ({book.isbn})',
            details=(
                f'Returned by {issue.member.username} on {effective_return_date:%Y-%m-%d}; '
                f'fine Rs {issue.fine_amount}.'
            ),
        )

        return issue


def renew_issue(issue_id: int, actor=None) -> Issue:
    """
    Extend an active issue's due date by 7 days, allowed once and only if
    the book has no waiting or notified reservations.
    """
    with transaction.atomic():
        try:
            issue = (
                Issue.objects.select_for_update()
                .select_related('book')
                .get(pk=issue_id)
            )
        except Issue.DoesNotExist as exc:
            raise CirculationError('Issue record not found.') from exc

        if issue.return_date is not None:
            raise CirculationError('Cannot renew an issue that has already been returned.')

        if issue.renewed:
            raise CirculationError('This loan has already been renewed once.')

        if Reservation.objects.filter(
            book=issue.book,
            status__in=[Reservation.Status.WAITING, Reservation.Status.NOTIFIED],
        ).exists():
            raise CirculationError(
                f'Cannot renew "{issue.book.title}" because it has an active reservation.'
            )

        issue.due_date = issue.due_date + timedelta(days=RENEWAL_DAYS)
        issue.renewed = True
        issue.save(update_fields=['due_date', 'renewed'])

        AuditLog.objects.create(
            user=actor if (actor is not None and getattr(actor, 'is_authenticated', False)) else None,
            action=AuditLog.Action.RENEW,
            target=f'{issue.book.title} ({issue.book.isbn})',
            details=f'Extended due date to {issue.due_date:%Y-%m-%d}.',
        )
        return issue


def mark_fine_paid(issue_id: int) -> Issue:
    """Mark an unpaid fine as paid."""
    with transaction.atomic():
        try:
            issue = Issue.objects.select_for_update().get(pk=issue_id)
        except Issue.DoesNotExist as exc:
            raise CirculationError('Issue record not found.') from exc

        if issue.fine_amount <= Decimal('0.00'):
            raise CirculationError('This issue has no fine to pay.')

        if issue.fine_paid:
            raise CirculationError('This fine has already been settled.')

        issue.fine_paid = True
        issue.save(update_fields=['fine_paid'])
        return issue


def waive_fine(issue_id: int, actor) -> Issue:
    """Allow an administrator to waive an unpaid fine."""
    if not (actor.is_authenticated and (actor.is_superuser or actor.role == User.Role.ADMIN)):
        raise PermissionDenied('Only administrators can waive fines.')

    with transaction.atomic():
        try:
            issue = Issue.objects.select_for_update().get(pk=issue_id)
        except Issue.DoesNotExist as exc:
            raise CirculationError('Issue record not found.') from exc

        if issue.fine_amount <= Decimal('0.00'):
            raise CirculationError('This issue has no fine to waive.')

        if issue.fine_paid:
            raise CirculationError('This fine has already been settled.')

        issue.fine_waived = True
        issue.fine_paid = True
        issue.save(update_fields=['fine_waived', 'fine_paid'])

        AuditLog.objects.create(
            user=actor,
            action=AuditLog.Action.FINE_WAIVE,
            target=f'Issue #{issue.pk}',
            details=f'Waived fine of Rs {issue.fine_amount}.',
        )
        return issue


def report_lost_or_damaged(
    issue_id: int,
    condition_status: str,
    cost: Decimal | float | int,
    notes: str = '',
    reduce_copies: bool = False,
    actor=None,
) -> Issue:
    """
    Mark an active issue as Lost or Damaged inside an atomic transaction.

    - Lost: reduces Book.total_copies by 1, closes the issue, and adds replacement_cost as fine.
    - Damaged: closes the issue, adds damage fine (replacement_cost), and optionally reduces
      total_copies (or returns the repaired copy to available_copies if not withdrawn).
    - Records an AuditLog entry in both cases.
    """
    if condition_status not in (Issue.ConditionStatus.LOST, Issue.ConditionStatus.DAMAGED):
        raise CirculationError('Condition must be either Lost or Damaged.')

    charge = Decimal(str(cost or '0.00')).quantize(Decimal('0.01'))
    if charge < Decimal('0.00'):
        raise CirculationError('Replacement or damage cost cannot be negative.')

    with transaction.atomic():
        try:
            issue = (
                Issue.objects.select_for_update()
                .select_related('book', 'member')
                .get(pk=issue_id)
            )
        except Issue.DoesNotExist as exc:
            raise CirculationError('Issue record not found.') from exc

        if issue.return_date is not None:
            raise CirculationError('This issue is already closed.')

        book = Book.objects.select_for_update().get(pk=issue.book_id)
        today = timezone.localdate()

        issue.condition_status = condition_status
        issue.replacement_cost = charge
        issue.notes = notes.strip()
        issue.return_date = today
        issue.fine_amount = (issue.fine_amount or Decimal('0.00')) + charge
        if issue.fine_amount > Decimal('0.00'):
            issue.fine_paid = False
            issue.fine_waived = False
        issue.save(
            update_fields=[
                'condition_status',
                'replacement_cost',
                'notes',
                'return_date',
                'fine_amount',
                'fine_paid',
                'fine_waived',
            ]
        )

        stock_removed = condition_status == Issue.ConditionStatus.LOST or reduce_copies
        if stock_removed:
            if book.total_copies > 0:
                book.total_copies -= 1
            book.available_copies = min(book.available_copies, book.total_copies)
            book.save(update_fields=['total_copies', 'available_copies'])
        else:
            was_unavailable = book.available_copies == 0
            book.available_copies = min(book.total_copies, book.available_copies + 1)
            book.save(update_fields=['available_copies'])
            notified_res = notify_next_waiting_reservation(book)
            if was_unavailable and book.available_copies > 0:
                exclude_ids = {issue.member_id}
                if notified_res is not None:
                    exclude_ids.add(notified_res.member_id)
                notify_wishlist_available(book, exclude_member_ids=exclude_ids)

        audit_action = (
            AuditLog.Action.BOOK_LOST
            if condition_status == Issue.ConditionStatus.LOST
            else AuditLog.Action.BOOK_DAMAGED
        )
        AuditLog.objects.create(
            user=actor if (actor is not None and getattr(actor, 'is_authenticated', False)) else None,
            action=audit_action,
            target=f'{book.title} ({book.isbn})',
            details=(
                f'Marked {condition_status} for {issue.member.username}; '
                f'charge Rs {charge}; total_copies={book.total_copies}.'
                + (f' Notes: {issue.notes}' if issue.notes else '')
            ),
        )
        return issue


def reserve_book(book_id: int, member_id: int) -> Reservation:
    """
    Place a waiting reservation on a book with 0 available copies, provided the
    member is active and does not already hold or reserve the book.
    """
    with transaction.atomic():
        try:
            book = Book.objects.select_for_update().get(pk=book_id)
        except Book.DoesNotExist as exc:
            raise CirculationError('Selected book does not exist.') from exc

        try:
            member = User.objects.select_for_update().get(pk=member_id)
        except User.DoesNotExist as exc:
            raise CirculationError('Selected member does not exist.') from exc

        if not member.is_active_member:
            raise CirculationError('Inactive members cannot reserve books.')

        if book.available_copies > 0:
            raise CirculationError(
                'This book currently has available copies and does not need a reservation.'
            )

        if Issue.objects.filter(
            book=book,
            member=member,
            return_date__isnull=True,
        ).exists():
            raise CirculationError(
                f'You already hold an active copy of "{book.title}".'
            )

        if Reservation.objects.filter(
            book=book,
            member=member,
            status__in=[Reservation.Status.WAITING, Reservation.Status.NOTIFIED],
        ).exists():
            raise CirculationError(
                f'You already have an active reservation for "{book.title}".'
            )

        return Reservation.objects.create(
            book=book,
            member=member,
            status=Reservation.Status.WAITING,
        )


def cancel_reservation(reservation_id: int, actor) -> Reservation:
    """Cancel a waiting or notified reservation and advance the queue if needed."""
    with transaction.atomic():
        try:
            reservation = (
                Reservation.objects.select_for_update()
                .select_related('book', 'member')
                .get(pk=reservation_id)
            )
        except Reservation.DoesNotExist as exc:
            raise CirculationError('Reservation not found.') from exc

        is_staff = actor.is_superuser or actor.role in (
            User.Role.ADMIN,
            User.Role.LIBRARIAN,
        )
        if reservation.member_id != actor.pk and not is_staff:
            raise PermissionDenied('You can only cancel your own reservations.')

        if reservation.status not in (
            Reservation.Status.WAITING,
            Reservation.Status.NOTIFIED,
        ):
            raise CirculationError('Only active reservations can be cancelled.')

        was_notified = reservation.status == Reservation.Status.NOTIFIED
        reservation.status = Reservation.Status.CANCELLED
        reservation.save(update_fields=['status'])

        if was_notified:
            book = Book.objects.select_for_update().get(pk=reservation.book_id)
            notify_next_waiting_reservation(book)

        return reservation


def expire_overdue_reservations(now=None) -> tuple[int, int]:
    """
    Expire notified reservations past their 48-hour window and promote the next
    waiting member in line. Returns (expired_count, promoted_count).
    """
    effective_now = now or timezone.now()
    expired_count = 0
    promoted_count = 0

    with transaction.atomic():
        overdue_holds = list(
            Reservation.objects.select_for_update()
            .select_related('book', 'member')
            .filter(
                status=Reservation.Status.NOTIFIED,
                expires_at__lte=effective_now,
            )
            .order_by('expires_at', 'id')
        )

        for hold in overdue_holds:
            hold.status = Reservation.Status.CANCELLED
            hold.save(update_fields=['status'])
            expired_count += 1

            Notification.objects.create(
                member=hold.member,
                message=(
                    f'Your 48-hour reservation hold for "{hold.book.title}" has expired.'
                ),
                link=reverse('catalog:book_detail', args=[hold.book_id]),
            )

            book = Book.objects.select_for_update().get(pk=hold.book_id)
            if notify_next_waiting_reservation(book) is not None:
                promoted_count += 1

    return expired_count, promoted_count


def toggle_wishlist(book_id: int, member) -> bool:
    """Add or remove a book from the member's wishlist. Returns True if added."""
    try:
        book = Book.objects.get(pk=book_id)
    except Book.DoesNotExist as exc:
        raise CirculationError('Book not found.') from exc

    existing = Wishlist.objects.filter(book=book, member=member)
    if existing.exists():
        existing.delete()
        return False

    Wishlist.objects.create(book=book, member=member)
    return True


def attach_queue_positions(reservations: list[Reservation]) -> list[Reservation]:
    """Precompute 1-based queue positions in a single query to avoid N+1 counts."""
    waiting_book_ids = {
        r.book_id for r in reservations if r.status == Reservation.Status.WAITING
    }
    if not waiting_book_ids:
        return reservations

    all_waiting = (
        Reservation.objects.filter(
            book_id__in=waiting_book_ids,
            status=Reservation.Status.WAITING,
        )
        .order_by('book_id', 'reserved_on', 'id')
        .values_list('pk', 'book_id')
    )
    pos_map: dict[int, int] = {}
    book_counters: dict[int, int] = {}
    for pk, book_id in all_waiting:
        book_counters[book_id] = book_counters.get(book_id, 0) + 1
        pos_map[pk] = book_counters[book_id]

    for r in reservations:
        if r.status == Reservation.Status.WAITING:
            r._prefetched_queue_position = pos_map.get(r.pk)
    return reservations
