from rest_framework import serializers

from catalog.models import Book
from circulation.models import Issue, Reservation


class BookSerializer(serializers.ModelSerializer):
    """Serializer for catalog book listings and detail endpoints."""

    category_name = serializers.CharField(
        source='category.name',
        read_only=True,
        default=None,
    )
    cover_image_url = serializers.CharField(read_only=True)
    is_available = serializers.BooleanField(read_only=True)
    avg_rating = serializers.FloatField(read_only=True, default=None)
    review_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Book
        fields = (
            'id',
            'title',
            'author',
            'isbn',
            'category',
            'category_name',
            'publisher',
            'publication_year',
            'pages',
            'language',
            'description',
            'cover_image_url',
            'shelf_location',
            'total_copies',
            'available_copies',
            'is_available',
            'avg_rating',
            'review_count',
            'created_at',
        )


class MyIssueSerializer(serializers.ModelSerializer):
    """Serializer for an authenticated user's own issued books."""

    book_title = serializers.CharField(source='book.title', read_only=True)
    book_author = serializers.CharField(source='book.author', read_only=True)
    book_isbn = serializers.CharField(source='book.isbn', read_only=True)
    is_returned = serializers.BooleanField(read_only=True)
    is_overdue = serializers.BooleanField(read_only=True)
    days_overdue = serializers.IntegerField(read_only=True)
    current_fine_preview = serializers.DecimalField(
        max_digits=8,
        decimal_places=2,
        read_only=True,
    )

    class Meta:
        model = Issue
        fields = (
            'id',
            'book',
            'book_title',
            'book_author',
            'book_isbn',
            'issue_date',
            'due_date',
            'return_date',
            'is_returned',
            'is_overdue',
            'days_overdue',
            'renewed',
            'condition_status',
            'fine_amount',
            'current_fine_preview',
            'fine_paid',
            'fine_waived',
        )


class MyReservationSerializer(serializers.ModelSerializer):
    """Serializer for an authenticated user's own book reservations."""

    book_title = serializers.CharField(source='book.title', read_only=True)
    book_author = serializers.CharField(source='book.author', read_only=True)
    book_isbn = serializers.CharField(source='book.isbn', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    queue_position = serializers.IntegerField(read_only=True, default=None)

    class Meta:
        model = Reservation
        fields = (
            'id',
            'book',
            'book_title',
            'book_author',
            'book_isbn',
            'reserved_on',
            'status',
            'status_display',
            'queue_position',
            'notified_at',
            'expires_at',
        )
