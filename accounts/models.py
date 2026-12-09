from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


class User(AbstractUser):
    """Custom user model supporting library roles and membership metadata."""

    class Role(models.TextChoices):
        ADMIN = 'admin', 'Admin'
        LIBRARIAN = 'librarian', 'Librarian'
        MEMBER = 'member', 'Member'

    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.MEMBER,
    )
    phone = models.CharField(max_length=20, blank=True)
    member_code = models.CharField(
        max_length=32,
        unique=True,
        null=True,
        blank=True,
    )
    is_active_member = models.BooleanField(default=True)

    @classmethod
    def generate_member_code(cls) -> str:
        """Generate a sequential yearly member code like LIB-2026-0001."""
        year = timezone.now().year
        prefix = f'LIB-{year}-'
        existing_codes = cls.objects.filter(
            member_code__startswith=prefix
        ).values_list('member_code', flat=True)
        max_seq = 0
        for code in existing_codes:
            suffix = code[len(prefix):]
            if suffix.isdigit():
                max_seq = max(max_seq, int(suffix))
        next_seq = max_seq + 1
        while True:
            candidate = f'{prefix}{next_seq:04d}'
            if not cls.objects.filter(member_code=candidate).exists():
                return candidate
            next_seq += 1

    def __str__(self) -> str:
        return f'{self.username} ({self.get_role_display()})'


class ReadingGoal(models.Model):
    """Yearly reading target configured by a library member."""

    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reading_goals',
    )
    year = models.PositiveIntegerField()
    target_books = models.PositiveIntegerField(
        default=12,
        validators=[MinValueValidator(1), MaxValueValidator(500)],
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-year']
        constraints = [
            models.UniqueConstraint(
                fields=['member', 'year'],
                name='unique_member_year_reading_goal',
            )
        ]

    def __str__(self) -> str:
        return f'{self.member.username} - {self.year} Goal: {self.target_books}'
