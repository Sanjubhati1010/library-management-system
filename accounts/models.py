import hashlib
import hmac
import re
import secrets

import pyotp
from django.conf import settings
from django.contrib.auth.hashers import identify_hasher, is_password_usable, make_password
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

    class MembershipPlan(models.TextChoices):
        BASIC = 'basic', 'Basic'
        PREMIUM = 'premium', 'Premium'

    PLAN_LIMITS = {
        MembershipPlan.BASIC: (3, 14),
        MembershipPlan.PREMIUM: (7, 30),
    }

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
    membership_plan = models.CharField(
        max_length=16,
        choices=MembershipPlan.choices,
        default=MembershipPlan.BASIC,
    )
    membership_expires_at = models.DateField(null=True, blank=True)
    is_2fa_enabled = models.BooleanField(default=False)
    totp_secret = models.CharField(max_length=64, blank=True)
    backup_codes = models.JSONField(default=list, blank=True)
    reward_points = models.PositiveIntegerField(default=0)
    reading_twin_opt_in = models.BooleanField(default=False)
    reading_twin_nickname = models.CharField(max_length=40, blank=True)

    def is_membership_expired(self, ref_date=None) -> bool:
        """Return True if a membership expiry date is set and strictly before today."""
        if not self.membership_expires_at:
            return False
        today = ref_date or timezone.localdate()
        return self.membership_expires_at < today

    def max_borrowing_limit(self, ref_date=None) -> int:
        """Return max concurrent active loans (7 for active Premium, 3 for Basic)."""
        if self.membership_plan == self.MembershipPlan.PREMIUM and not self.is_membership_expired(ref_date):
            return self.PLAN_LIMITS[self.MembershipPlan.PREMIUM][0]
        return self.PLAN_LIMITS[self.MembershipPlan.BASIC][0]

    def loan_duration_days(self, ref_date=None) -> int:
        """Return loan duration in days (30 for active Premium, 14 for Basic)."""
        if self.membership_plan == self.MembershipPlan.PREMIUM and not self.is_membership_expired(ref_date):
            return self.PLAN_LIMITS[self.MembershipPlan.PREMIUM][1]
        return self.PLAN_LIMITS[self.MembershipPlan.BASIC][1]

    def requires_two_factor(self) -> bool:
        """Return True when TOTP two-factor authentication is active on this account."""
        return bool(self.is_2fa_enabled and self.totp_secret)

    def verify_totp(self, code: str) -> bool:
        """Verify a 6-digit authenticator TOTP code against the stored secret."""
        if not self.totp_secret:
            return False
        cleaned = re.sub(r'[\s-]+', '', code or '')
        if not cleaned.isdigit():
            return False
        totp = pyotp.TOTP(self.totp_secret)
        return bool(totp.verify(cleaned, valid_window=1))

    @staticmethod
    def _hash_backup_code(normalized_code: str, salt: str | None = None) -> str:
        salt = salt or secrets.token_hex(8)
        digest = hashlib.sha256(
            f'{settings.SECRET_KEY}:{salt}:{normalized_code}'.encode()
        ).hexdigest()
        return f'{salt}${digest}'

    @classmethod
    def _verify_hashed_backup_code(cls, stored_entry: str, normalized_code: str) -> bool:
        if '$' not in stored_entry:
            return False
        salt, expected_digest = stored_entry.split('$', 1)
        candidate = hashlib.sha256(
            f'{settings.SECRET_KEY}:{salt}:{normalized_code}'.encode()
        ).hexdigest()
        return hmac.compare_digest(candidate, expected_digest)

    def generate_backup_codes(self, count: int = 8) -> list[str]:
        """Generate `count` single-use backup codes, store their hashes, and return plaintext once."""
        alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
        plaintext_codes: list[str] = []
        hashed_codes: list[str] = []
        for _ in range(count):
            raw = ''.join(secrets.choice(alphabet) for _ in range(8))
            formatted = f'{raw[:4]}-{raw[4:]}'
            plaintext_codes.append(formatted)
            hashed_codes.append(self._hash_backup_code(raw))
        self.backup_codes = hashed_codes
        self.save(update_fields=['backup_codes'])
        return plaintext_codes

    def consume_backup_code(self, code: str) -> bool:
        """Verify and consume a single-use backup code; return True if matched."""
        normalized = re.sub(r'[\s-]+', '', (code or '').upper())
        if not normalized or not self.backup_codes:
            return False
        for idx, stored in enumerate(self.backup_codes):
            if self._verify_hashed_backup_code(stored, normalized):
                remaining = list(self.backup_codes)
                remaining.pop(idx)
                self.backup_codes = remaining
                self.save(update_fields=['backup_codes'])
                return True
        return False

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

    def save(self, *args, **kwargs):
        if self.password and is_password_usable(self.password):
            try:
                identify_hasher(self.password)
            except ValueError:
                self.password = make_password(self.password)
        return super().save(*args, **kwargs)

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
