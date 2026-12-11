import hashlib

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

COVER_PALETTE = (
    '#14213D',  # Deep Archive Navy
    '#7F2920',  # Stamp Brick
    '#0F4C45',  # Deep Archive Teal
    '#1F2430',  # Archive Charcoal Slate
    '#7C3B14',  # Burnt Sienna
    '#184E59',  # Steel Petrol
    '#3F3222',  # Espresso Cardstock
    '#5C4310',  # Dark Ochre
)


class Category(models.Model):
    """Book category for organizing catalog items."""

    name = models.CharField(max_length=120, unique=True)

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'Categories'

    def __str__(self) -> str:
        return self.name


class Book(models.Model):
    """Library catalog book record with inventory counts and shelf metadata."""

    title = models.CharField(max_length=255)
    author = models.CharField(max_length=255)
    isbn = models.CharField(max_length=13, unique=True, db_index=True)
    category = models.ForeignKey(
        Category,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='books',
    )
    publisher = models.CharField(max_length=255, blank=True)
    publication_year = models.PositiveIntegerField(null=True, blank=True)
    pages = models.PositiveIntegerField(null=True, blank=True)
    language = models.CharField(max_length=64, default='English', blank=True)
    description = models.TextField(blank=True)
    cover_url = models.URLField(blank=True)
    shelf_location = models.CharField(max_length=100, blank=True)
    total_copies = models.PositiveIntegerField(default=1)
    available_copies = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', 'title']
        indexes = [
            models.Index(fields=['isbn'], name='catalog_book_isbn_idx'),
        ]

    def clean(self):
        super().clean()
        if (
            self.available_copies is not None
            and self.total_copies is not None
            and self.available_copies > self.total_copies
        ):
            raise ValidationError({
                'available_copies': 'Available copies cannot exceed total copies.',
            })

    @property
    def is_available(self) -> bool:
        return self.available_copies > 0

    @property
    def cover_image_url(self) -> str:
        """Return configured cover_url or fallback Open Library ISBN cover URL."""
        if self.cover_url:
            return self.cover_url
        return f'https://covers.openlibrary.org/b/isbn/{self.isbn}-L.jpg?default=false'

    @property
    def cover_palette_color(self) -> str:
        """Pick a consistent color from the 8-color palette based on title hash."""
        digest = hashlib.md5(self.title.encode('utf-8')).hexdigest()
        return COVER_PALETTE[int(digest, 16) % len(COVER_PALETTE)]

    def has_active_issues(self) -> bool:
        """Return True if copies are currently issued or active circulation records exist."""
        try:
            issue_model = apps.get_model('circulation', 'Issue')
        except LookupError:
            issue_model = None

        if issue_model is not None:
            has_open_issue = issue_model.objects.filter(
                book=self,
                return_date__isnull=True,
            ).exists()
            if has_open_issue:
                return True

        return self.available_copies < self.total_copies

    def __str__(self) -> str:
        return f'{self.title} ({self.isbn})'


class BookReview(models.Model):
    """Member rating (1-5 stars) and review for a borrowed book."""

    book = models.ForeignKey(
        Book,
        on_delete=models.CASCADE,
        related_name='reviews',
    )
    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='book_reviews',
    )
    rating = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)]
    )
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['book', 'member'],
                name='unique_book_member_review',
            )
        ]

    def __str__(self) -> str:
        return f'{self.book.title} - {self.member.username} ({self.rating}/5)'


class BookRequest(models.Model):
    """Member request asking the library to acquire a new book."""

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'

    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='book_requests',
    )
    title = models.CharField(max_length=255)
    author = models.CharField(max_length=255)
    reason = models.TextField(blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
    )
    admin_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self) -> str:
        return f'{self.title} by {self.author} ({self.get_status_display()})'


class BookDonation(models.Model):
    """Member book donation submission reviewed by admin to grow catalog & award points."""

    class Condition(models.TextChoices):
        NEW = 'new', 'Like New'
        GOOD = 'good', 'Good'
        FAIR = 'fair', 'Fair'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'

    CONDITION_POINTS = {
        Condition.NEW: 50,
        Condition.GOOD: 35,
        Condition.FAIR: 20,
    }

    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='book_donations',
    )
    title = models.CharField(max_length=255)
    author = models.CharField(max_length=255)
    isbn = models.CharField(max_length=13, blank=True)
    condition = models.CharField(
        max_length=16,
        choices=Condition.choices,
        default=Condition.GOOD,
    )
    notes = models.TextField(blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
    )
    points_awarded = models.PositiveIntegerField(default=0)
    catalog_book = models.ForeignKey(
        Book,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='donations',
    )
    admin_note = models.CharField(max_length=255, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_donations',
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self) -> str:
        return f'{self.title} donated by {self.member.username} ({self.get_status_display()})'


class BookNote(models.Model):
    """Anonymous pass-it-on note left by a reader after returning a book."""

    book = models.ForeignKey(
        Book,
        on_delete=models.CASCADE,
        related_name='notes',
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='book_notes',
    )
    text = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)
    is_hidden = models.BooleanField(default=False)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self) -> str:
        state = 'Hidden' if self.is_hidden else 'Visible'
        return f'Note on {self.book.title} ({state})'


class BookInsight(models.Model):
    """Cached Claude AI reader guide generated strictly from book metadata."""

    book = models.OneToOneField(
        Book,
        on_delete=models.CASCADE,
        related_name='ai_insight',
    )
    short_summary = models.TextField(blank=True)
    who_is_this_for = models.TextField(blank=True)
    discussion_questions = models.JSONField(default=list, blank=True)
    model_name = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f'AI Insight for {self.book.title}'


class BookQuestionLog(models.Model):
    """Tracks per-member daily 'Ask about this book' questions for rate limiting."""

    book = models.ForeignKey(
        Book,
        on_delete=models.CASCADE,
        related_name='ai_questions',
    )
    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='book_ai_questions',
    )
    question = models.CharField(max_length=300)
    asked_on = models.DateField(default=timezone.localdate)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self) -> str:
        return f'{self.member.username} asked about {self.book.title} ({self.asked_on})'
