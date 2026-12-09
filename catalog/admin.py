from django.contrib import admin

from .models import Book, BookRequest, BookReview, Category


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
