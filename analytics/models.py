from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class AuditLog(models.Model):
    """Records sensitive staff/system actions for administrative auditing."""

    class Action(models.TextChoices):
        ISSUE = 'issue', 'Book Issued'
        RETURN = 'return', 'Book Returned'
        RENEW = 'renew', 'Loan Renewed'
        BOOK_DELETE = 'book_delete', 'Book Deleted'
        FINE_WAIVE = 'fine_waive', 'Fine Waived'
        BOOK_LOST = 'book_lost', 'Book Marked Lost'
        BOOK_DAMAGED = 'book_damaged', 'Book Marked Damaged'
        DONATION_APPROVED = 'donation_approved', 'Donation Approved'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='audit_logs',
    )
    action = models.CharField(max_length=32, choices=Action.choices)
    target = models.CharField(max_length=255, blank=True)
    details = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-timestamp', '-id']

    def __str__(self) -> str:
        actor = self.user.username if self.user else 'system'
        return f'[{self.timestamp:%Y-%m-%d %H:%M}] {actor} - {self.get_action_display()}'


class CommunityGoal(models.Model):
    """Library-wide monthly reading target configured by an administrator."""

    DEFAULT_MONTHLY_TARGET = 300

    year = models.PositiveIntegerField()
    month = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(12)]
    )
    target_books = models.PositiveIntegerField(
        default=DEFAULT_MONTHLY_TARGET,
        validators=[MinValueValidator(1), MaxValueValidator(50000)],
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_community_goals',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-year', '-month']
        constraints = [
            models.UniqueConstraint(
                fields=['year', 'month'],
                name='unique_community_goal_year_month',
            )
        ]

    def __str__(self) -> str:
        return f'{self.year}-{self.month:02d} Community Target: {self.target_books}'
