from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

from catalog.models import Book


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
    return_date = models.DateField(null=True, blank=True)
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
    )
    notified_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['reserved_on', 'id']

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
