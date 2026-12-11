from datetime import datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from catalog.models import Book, Category


class Issue(models.Model):
    """Tracks a book checkout, due date, return date, renewal, and fine status."""

    class ConditionStatus(models.TextChoices):
        GOOD = 'good', 'Good'
        LOST = 'lost', 'Lost'
        DAMAGED = 'damaged', 'Damaged'

    book = models.ForeignKey(
        Book,
        on_delete=models.PROTECT,
        related_name='issues',
    )
    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='issues',
    )
    issue_date = models.DateField(auto_now_add=True)
    due_date = models.DateField()
    return_date = models.DateField(null=True, blank=True, db_index=True)
    fine_amount = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    fine_paid = models.BooleanField(default=False)
    fine_waived = models.BooleanField(default=False)
    renewed = models.BooleanField(default=False)
    condition_status = models.CharField(
        max_length=16,
        choices=ConditionStatus.choices,
        default=ConditionStatus.GOOD,
    )
    replacement_cost = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ['-issue_date', '-id']
        indexes = [
            models.Index(fields=['member'], name='circ_issue_member_idx'),
            models.Index(fields=['book'], name='circ_issue_book_idx'),
            models.Index(fields=['return_date'], name='circ_issue_ret_idx'),
            models.Index(fields=['member', 'return_date'], name='circ_issue_mem_ret_idx'),
        ]

    @property
    def is_returned(self) -> bool:
        return self.return_date is not None

    @property
    def is_overdue(self) -> bool:
        if self.return_date is not None:
            return self.return_date > self.due_date
        return timezone.localdate() > self.due_date

    @property
    def days_overdue(self) -> int:
        ref_date = self.return_date or timezone.localdate()
        return max(0, (ref_date - self.due_date).days)

    @property
    def current_fine_preview(self) -> Decimal:
        """Return stored fine if returned, or live accrued fine if still active."""
        if self.return_date is not None:
            return self.fine_amount
        from .services import calculate_fine

        return calculate_fine(self.due_date)

    def __str__(self) -> str:
        status = 'Returned' if self.is_returned else 'Issued'
        return f'{self.book.title} -> {self.member.username} ({status})'


class Reservation(models.Model):
    """Tracks member reservation queues, pickup notifications, and expiration."""

    class Status(models.TextChoices):
        WAITING = 'waiting', 'Waiting'
        NOTIFIED = 'notified', 'Notified'
        FULFILLED = 'fulfilled', 'Fulfilled'
        CANCELLED = 'cancelled', 'Cancelled'

    book = models.ForeignKey(
        Book,
        on_delete=models.CASCADE,
        related_name='reservations',
    )
    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reservations',
    )
    reserved_on = models.DateTimeField(auto_now_add=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.WAITING,
        db_index=True,
    )
    notified_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['reserved_on', 'id']
        indexes = [
            models.Index(fields=['status'], name='circ_res_status_idx'),
            models.Index(fields=['book', 'status'], name='circ_res_book_status_idx'),
        ]

    @property
    def queue_position(self) -> int | None:
        """Return 1-based queue position for waiting reservations."""
        if self.status != self.Status.WAITING:
            return None
        if hasattr(self, '_prefetched_queue_position'):
            return self._prefetched_queue_position
        ahead = Reservation.objects.filter(
            book=self.book,
            status=self.Status.WAITING,
        ).filter(
            models.Q(reserved_on__lt=self.reserved_on)
            | models.Q(reserved_on=self.reserved_on, pk__lte=self.pk)
        ).count()
        return ahead

    def __str__(self) -> str:
        return f'{self.book.title} reserved by {self.member.username} ({self.status})'


class Notification(models.Model):
    """In-app notification for reservation availability, expiry, and wishlists."""

    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='notifications',
    )
    message = models.CharField(max_length=500)
    link = models.CharField(max_length=255, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self) -> str:
        return f'Notification for {self.member.username}: {self.message[:40]}'


class Wishlist(models.Model):
    """Books saved by members to receive availability notifications."""

    book = models.ForeignKey(
        Book,
        on_delete=models.CASCADE,
        related_name='wishlisted_by',
    )
    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='wishlist_items',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['book', 'member'],
                name='unique_book_member_wishlist',
            )
        ]

    def __str__(self) -> str:
        return f'{self.member.username} wishlisted {self.book.title}'


class Room(models.Model):
    """Quiet or collaborative library study room available for timed slot bookings."""

    name = models.CharField(max_length=100, unique=True)
    capacity = models.PositiveIntegerField(default=4, validators=[MinValueValidator(1)])
    location = models.CharField(max_length=120, blank=True)
    amenities = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self) -> str:
        return f'{self.name} (Cap: {self.capacity})'


class RoomBooking(models.Model):
    """Member booking for a study room with max 2-hour duration and no overlaps."""

    class Status(models.TextChoices):
        CONFIRMED = 'confirmed', 'Confirmed'
        CANCELLED = 'cancelled', 'Cancelled'

    MAX_DURATION = timedelta(hours=2)

    room = models.ForeignKey(
        Room,
        on_delete=models.CASCADE,
        related_name='bookings',
    )
    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='room_bookings',
    )
    date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField()
    purpose = models.CharField(max_length=200, blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.CONFIRMED,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['date', 'start_time', 'id']

    @property
    def duration_minutes(self) -> int:
        delta = datetime.combine(self.date, self.end_time) - datetime.combine(
            self.date, self.start_time
        )
        return int(delta.total_seconds() // 60)

    def clean(self):
        super().clean()
        if self.date and self.start_time and self.end_time:
            if self.end_time <= self.start_time:
                raise ValidationError({'end_time': 'End time must be after start time.'})
            duration = datetime.combine(self.date, self.end_time) - datetime.combine(
                self.date, self.start_time
            )
            if duration > self.MAX_DURATION:
                raise ValidationError('Study room bookings cannot exceed 2 hours.')

        if (
            self.room_id
            and self.date
            and self.start_time
            and self.end_time
            and self.status == self.Status.CONFIRMED
        ):
            conflict = RoomBooking.objects.filter(
                room_id=self.room_id,
                date=self.date,
                status=self.Status.CONFIRMED,
                start_time__lt=self.end_time,
                end_time__gt=self.start_time,
            )
            if self.pk:
                conflict = conflict.exclude(pk=self.pk)
            if conflict.exists():
                raise ValidationError('This room is already booked during that time slot.')

    def __str__(self) -> str:
        return (
            f'{self.room.name} - {self.date} {self.start_time:%H:%M}-{self.end_time:%H:%M} '
            f'({self.member.username})'
        )


class BlindDatePick(models.Model):
    """Mystery book selection wrapped in brown paper until confirmed, issued, and revealed."""

    class Mood(models.TextChoices):
        COZY = 'cozy', 'Cozy'
        THRILLING = 'thrilling', 'Thrilling'
        THOUGHTFUL = 'thoughtful', 'Thoughtful'
        FUNNY = 'funny', 'Funny'
        ADVENTUROUS = 'adventurous', 'Adventurous'

    class Status(models.TextChoices):
        SUGGESTED = 'suggested', 'Suggested'
        PENDING_PICKUP = 'pending_pickup', 'Pending Pickup'
        ISSUED = 'issued', 'Issued'
        RETURNED = 'returned', 'Returned'
        CANCELLED = 'cancelled', 'Cancelled'

    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='blind_date_picks',
    )
    book = models.ForeignKey(
        Book,
        on_delete=models.CASCADE,
        related_name='blind_date_picks',
    )
    genre = models.ForeignKey(
        Category,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='blind_date_picks',
    )
    mood = models.CharField(
        max_length=20,
        choices=Mood.choices,
        default=Mood.COZY,
    )
    hint_words = models.CharField(max_length=120)
    page_range = models.CharField(max_length=40)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.SUGGESTED,
    )
    is_revealed = models.BooleanField(default=False)
    issue = models.OneToOneField(
        Issue,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='blind_date_pick',
    )
    surprise_rating = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(5)],
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    @property
    def hint_list(self) -> list[str]:
        return [w.strip() for w in (self.hint_words or '').split(',') if w.strip()]

    def __str__(self) -> str:
        return f'Blind Date ({self.get_mood_display()}) for {self.member.username} [{self.status}]'


class TimeCapsule(models.Model):
    """Message written by a member on returning a book, sealed for 6 months."""

    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='time_capsules',
    )
    book = models.ForeignKey(
        Book,
        on_delete=models.CASCADE,
        related_name='time_capsules',
    )
    message = models.TextField(max_length=1000)
    deliver_on = models.DateField()
    delivered = models.BooleanField(default=False)
    delivered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['deliver_on', '-created_at', '-id']

    def __str__(self) -> str:
        state = 'Opened' if self.delivered else f'Sealed until {self.deliver_on:%Y-%m-%d}'
        return f'TimeCapsule by {self.member.username} for {self.book.title} ({state})'
