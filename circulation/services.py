import calendar
import random
import re
from collections.abc import Collection
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractBaseUser
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from analytics.models import AuditLog
from catalog.models import Book, Category
from config.cache_utils import invalidate_library_caches
from config.security import sanitize_plain_text

from .models import BlindDatePick, Issue, Notification, Reservation, TimeCapsule, Wishlist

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


def notify_wishlist_available(
    book: Book,
    exclude_member_ids: Collection[int] | None = None,
) -> int:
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


def issue_book(
    book_id: int,
    member_id: int,
    actor: AbstractBaseUser | None = None,
) -> Issue:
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

        if member.is_membership_expired():
            raise CirculationError(
                f'Member "{member.username}" membership plan expired on '
                f'{member.membership_expires_at:%b %d, %Y}. Ask an admin to renew or update it.'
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

        max_books = member.max_borrowing_limit()
        active_issues = Issue.objects.filter(
            member=member,
            return_date__isnull=True,
        )
        if active_issues.count() >= max_books:
            raise CirculationError(
                f'Borrowing limit reached: "{member.username}" already has '
                f'{max_books} active issues ({member.get_membership_plan_display()} plan).'
            )

        if active_issues.filter(book=book).exists():
            raise CirculationError(
                f'"{member.username}" already holds an active copy of "{book.title}".'
            )

        due_date = timezone.localdate() + timedelta(days=member.loan_duration_days())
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

        pending_blind_date = (
            BlindDatePick.objects.select_for_update()
            .filter(
                member=member,
                book=book,
                status=BlindDatePick.Status.PENDING_PICKUP,
            )
            .order_by('-created_at', '-id')
            .first()
        )
        if pending_blind_date is not None:
            pending_blind_date.issue = issue
            pending_blind_date.status = BlindDatePick.Status.ISSUED
            pending_blind_date.save(update_fields=['issue', 'status'])

        AuditLog.objects.create(
            user=actor if (actor is not None and getattr(actor, 'is_authenticated', False)) else None,
            action=AuditLog.Action.ISSUE,
            target=f'{book.title} ({book.isbn})',
            details=f'Issued to {member.username} (due {due_date:%Y-%m-%d}).',
        )
        invalidate_library_caches()

        return issue


def return_book(
    issue_id: int,
    return_date: date | None = None,
    actor: AbstractBaseUser | None = None,
) -> Issue:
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

        BlindDatePick.objects.filter(issue=issue).update(
            status=BlindDatePick.Status.RETURNED
        )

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
        invalidate_library_caches()

        return issue


def renew_issue(
    issue_id: int,
    actor: AbstractBaseUser | None = None,
) -> Issue:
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
        invalidate_library_caches()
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
        invalidate_library_caches()
        return issue


def waive_fine(issue_id: int, actor: AbstractBaseUser) -> Issue:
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
        invalidate_library_caches()
        return issue


def report_lost_or_damaged(
    issue_id: int,
    condition_status: str,
    cost: Decimal | float | int,
    notes: str = '',
    reduce_copies: bool = False,
    actor: AbstractBaseUser | None = None,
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
        invalidate_library_caches()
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


def cancel_reservation(reservation_id: int, actor: AbstractBaseUser) -> Reservation:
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


def expire_overdue_reservations(now: datetime | None = None) -> tuple[int, int]:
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


def toggle_wishlist(book_id: int, member: AbstractBaseUser) -> bool:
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


MOOD_PROFILES = {
    BlindDatePick.Mood.COZY: {
        'keywords': ('warm', 'home', 'quiet', 'life', 'friendship', 'family', 'heart', 'gentle', 'village'),
        'fallback_hints': ('Warm', 'Gentle', 'Fireside'),
    },
    BlindDatePick.Mood.THRILLING: {
        'keywords': ('murder', 'mystery', 'secret', 'dark', 'shadow', 'chase', 'detective', 'danger', 'crime'),
        'fallback_hints': ('Shadow', 'Pulse', 'Suspense'),
    },
    BlindDatePick.Mood.THOUGHTFUL: {
        'keywords': ('mind', 'human', 'history', 'philosophy', 'science', 'meaning', 'society', 'idea', 'truth'),
        'fallback_hints': ('Reflective', 'Layered', 'Deep'),
    },
    BlindDatePick.Mood.FUNNY: {
        'keywords': ('humor', 'humour', 'wit', 'absurd', 'satire', 'comedy', 'quirky', 'charming', 'laugh'),
        'fallback_hints': ('Witty', 'Playful', 'Clever'),
    },
    BlindDatePick.Mood.ADVENTUROUS: {
        'keywords': ('journey', 'quest', 'space', 'voyage', 'ocean', 'expedition', 'empire', 'island', 'explore'),
        'fallback_hints': ('Horizon', 'Quest', 'Odyssey'),
    },
}

_HINT_STOPWORDS = frozenset({
    'about', 'after', 'along', 'always', 'among', 'around', 'author', 'before',
    'being', 'between', 'book', 'books', 'could', 'during', 'every', 'first',
    'found', 'from', 'great', 'have', 'into', 'just', 'later', 'life', 'little',
    'looks', 'many', 'more', 'most', 'much', 'must', 'never', 'novel', 'other',
    'over', 'own', 'pages', 'read', 'reader', 'readers', 'said', 'some', 'story',
    'such', 'than', 'that', 'their', 'them', 'then', 'there', 'these', 'they',
    'this', 'those', 'through', 'time', 'under', 'until', 'very', 'what', 'when',
    'where', 'which', 'while', 'with', 'without', 'world', 'would', 'years',
})


def format_page_range(pages: int | None) -> str:
    """Return an approximate page-count bucket without revealing exact metadata."""
    if not pages:
        return '~250-350 pages'
    if pages < 200:
        return 'Under 200 pages'
    if pages >= 500:
        return '500+ pages'
    low = (pages // 100) * 100
    return f'{low}-{low + 100} pages'


def generate_hint_words(book: Book, mood: str) -> str:
    """Pick 3 safe hint words from the book's vibe/description, excluding title/author words."""
    forbidden = {
        tok.lower()
        for tok in re.findall(r'[a-zA-Z]+', f'{book.title} {book.author}')
    }
    profile = MOOD_PROFILES.get(mood, MOOD_PROFILES[BlindDatePick.Mood.COZY])
    candidates = re.findall(r'[a-zA-Z]{4,}', book.description or '')

    chosen: list[str] = []
    seen_lower: set[str] = set()
    for word in candidates:
        low = word.lower()
        if (
            low in _HINT_STOPWORDS
            or low in forbidden
            or low in seen_lower
        ):
            continue
        seen_lower.add(low)
        chosen.append(word.capitalize())
        if len(chosen) >= 2:
            break

    for fallback in profile['fallback_hints']:
        low = fallback.lower()
        if low not in seen_lower and low not in forbidden:
            seen_lower.add(low)
            chosen.append(fallback)
        if len(chosen) >= 3:
            break

    return ', '.join(chosen[:3])


def pick_blind_date_book(
    member: User,
    category: Category | None = None,
    mood: str = BlindDatePick.Mood.COZY,
) -> BlindDatePick:
    """Select an unborrowed, available book matching genre & mood for a Blind Date Mystery Pick."""
    if mood not in MOOD_PROFILES:
        raise CirculationError('Choose a valid reading mood.')
    if not member.is_active_member:
        raise CirculationError('Only active members can request a Mystery Pick.')

    pool = (
        Book.objects.filter(available_copies__gt=0)
        .exclude(issues__member=member)
        .select_related('category')
    )
    if category is not None:
        pool = pool.filter(category=category)

    candidates = list(pool)
    if not candidates:
        raise CirculationError(
            'No unborrowed available books match that genre right now. Try another genre!'
        )

    # Prefer books not already pending/suggested for this member
    already_picked_ids = set(
        BlindDatePick.objects.filter(
            member=member,
            status__in=[
                BlindDatePick.Status.SUGGESTED,
                BlindDatePick.Status.PENDING_PICKUP,
                BlindDatePick.Status.ISSUED,
            ],
        ).values_list('book_id', flat=True)
    )
    fresh_candidates = [b for b in candidates if b.pk not in already_picked_ids]
    if fresh_candidates:
        candidates = fresh_candidates

    keywords = MOOD_PROFILES[mood]['keywords']
    scored: list[tuple[int, Book]] = []
    for book in candidates:
        hay = f'{book.description} {book.category.name if book.category else ""}'.lower()
        score = sum(2 for kw in keywords if kw in hay)
        if mood == BlindDatePick.Mood.COZY and book.pages and 150 <= book.pages <= 360:
            score += 1
        elif mood == BlindDatePick.Mood.THOUGHTFUL and book.pages and book.pages >= 250:
            score += 1
        scored.append((score, book))

    best_score = max(item[0] for item in scored)
    top_books = [item[1] for item in scored if item[0] == best_score]
    chosen_book = random.choice(top_books)

    return BlindDatePick.objects.create(
        member=member,
        book=chosen_book,
        genre=category or chosen_book.category,
        mood=mood,
        hint_words=generate_hint_words(chosen_book, mood),
        page_range=format_page_range(chosen_book.pages),
        status=BlindDatePick.Status.SUGGESTED,
        is_revealed=False,
    )


def confirm_blind_date_pick(pick_id: int, member: User) -> BlindDatePick:
    """Confirm a suggested Blind Date pick so librarians receive the wrapped issue request."""
    pick = BlindDatePick.objects.select_related('book').filter(pk=pick_id, member=member).first()
    if pick is None:
        raise CirculationError('Blind Date pick not found.')
    if pick.status != BlindDatePick.Status.SUGGESTED:
        raise CirculationError('This Blind Date has already been confirmed.')
    if pick.book.available_copies <= 0:
        raise CirculationError('That mystery book was just checked out — please draw another!')
    if member.is_membership_expired():
        raise CirculationError('Your membership plan has expired. Please ask an admin to renew it.')
    max_books = member.max_borrowing_limit()
    active_count = Issue.objects.filter(member=member, return_date__isnull=True).count()
    if active_count >= max_books:
        raise CirculationError(
            f'You already have {max_books} active books checked out.'
        )

    pick.status = BlindDatePick.Status.PENDING_PICKUP
    pick.save(update_fields=['status'])
    return pick


def cancel_blind_date_pick(pick_id: int, member: User) -> BlindDatePick:
    """Cancel a suggested or pending-pickup Blind Date pick."""
    pick = BlindDatePick.objects.filter(pk=pick_id, member=member).first()
    if pick is None:
        raise CirculationError('Blind Date pick not found.')
    if pick.status not in (
        BlindDatePick.Status.SUGGESTED,
        BlindDatePick.Status.PENDING_PICKUP,
    ):
        raise CirculationError('Cannot cancel an issued Blind Date.')
    pick.status = BlindDatePick.Status.CANCELLED
    pick.save(update_fields=['status'])
    return pick


def reveal_blind_date_pick(pick_id: int, member: User) -> BlindDatePick:
    """Unwrap an issued Blind Date pick so the member discovers the book title and cover."""
    pick = BlindDatePick.objects.select_related('book').filter(pk=pick_id, member=member).first()
    if pick is None:
        raise CirculationError('Blind Date pick not found.')
    if pick.status not in (BlindDatePick.Status.ISSUED, BlindDatePick.Status.RETURNED):
        raise CirculationError('You can reveal your book only after the librarian issues it!')
    if not pick.is_revealed:
        pick.is_revealed = True
        pick.save(update_fields=['is_revealed'])
    return pick


def rate_blind_date_pick(pick_id: int, member: User, rating: int) -> BlindDatePick:
    """Store a 1-5 'Did the surprise work?' rating after the Blind Date book is returned."""
    pick = BlindDatePick.objects.filter(pk=pick_id, member=member).first()
    if pick is None:
        raise CirculationError('Blind Date pick not found.')
    if pick.status != BlindDatePick.Status.RETURNED:
        raise CirculationError('You can rate the surprise after returning the book.')
    if not (1 <= int(rating) <= 5):
        raise CirculationError('Surprise rating must be between 1 and 5.')
    pick.surprise_rating = int(rating)
    pick.save(update_fields=['surprise_rating'])
    return pick


def add_six_months(start_date: date | None = None) -> date:
    """Return a date 6 calendar months after start_date (or today)."""
    ref = start_date or timezone.localdate()
    total_months = ref.month - 1 + 6
    target_year = ref.year + (total_months // 12)
    target_month = (total_months % 12) + 1
    last_day = calendar.monthrange(target_year, target_month)[1]
    return date(target_year, target_month, min(ref.day, last_day))


def create_time_capsule(
    member: User,
    book: Book,
    raw_message: str,
    deliver_on: date | None = None,
) -> TimeCapsule:
    """Save a sanitized sealed Time Capsule message to the member's future self (+6 months)."""
    cleaned = sanitize_plain_text(raw_message)
    if not cleaned:
        raise CirculationError('Time capsule message cannot be empty.')
    if len(cleaned) > 1000:
        raise CirculationError('Time capsule message must be 1000 characters or fewer.')
    return TimeCapsule.objects.create(
        member=member,
        book=book,
        message=cleaned,
        deliver_on=deliver_on or add_six_months(),
        delivered=False,
    )
