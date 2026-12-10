from django.contrib import admin

from .models import Book, BookDonation, BookInsight, BookNote, BookQuestionLog, BookRequest, BookReview, Category


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    """Admin configuration for book categories."""

    list_display = ('name',)
    search_fields = ('name',)


@admin.register(Book)
class BookAdmin(admin.ModelAdmin):
    """Admin configuration for catalog books."""

    list_display = (
        'title',
        'author',
        'isbn',
        'category',
        'publication_year',
        'pages',
        'language',
        'shelf_location',
        'available_copies',
        'total_copies',
        'created_at',
    )
    list_filter = ('category', 'language', 'created_at')
    search_fields = ('title', 'author', 'isbn', 'publisher', 'shelf_location')
    readonly_fields = ('created_at',)


@admin.register(BookReview)
class BookReviewAdmin(admin.ModelAdmin):
    """Admin configuration for book reviews and ratings."""

    list_display = ('book', 'member', 'rating', 'updated_at')
    list_filter = ('rating', 'updated_at')
    search_fields = ('book__title', 'member__username', 'comment')


@admin.register(BookRequest)
class BookRequestAdmin(admin.ModelAdmin):
    """Admin configuration for member new-book acquisition requests."""

    list_display = ('title', 'author', 'member', 'status', 'created_at')
    list_filter = ('status', 'created_at')
    search_fields = ('title', 'author', 'member__username', 'reason')


@admin.register(BookDonation)
class BookDonationAdmin(admin.ModelAdmin):
    """Admin configuration for member book donations."""

    list_display = ('title', 'author', 'member', 'condition', 'status', 'points_awarded', 'created_at')
    list_filter = ('status', 'condition', 'created_at')
    search_fields = ('title', 'author', 'isbn', 'member__username')


@admin.register(BookNote)
class BookNoteAdmin(admin.ModelAdmin):
    """Admin configuration for anonymous pass-it-on reader notes."""

    list_display = ('book', 'author', 'text', 'is_hidden', 'created_at')
    list_filter = ('is_hidden', 'created_at')
    search_fields = ('book__title', 'author__username', 'text')


@admin.register(BookInsight)
class BookInsightAdmin(admin.ModelAdmin):
    """Admin configuration for cached AI book insights."""

    list_display = ('book', 'model_name', 'updated_at')
    search_fields = ('book__title', 'short_summary')


@admin.register(BookQuestionLog)
class BookQuestionLogAdmin(admin.ModelAdmin):
    """Admin configuration for per-member daily AI book questions."""

    list_display = ('member', 'book', 'asked_on', 'question')
    list_filter = ('asked_on',)
    search_fields = ('member__username', 'book__title', 'question')
