import re
from decimal import Decimal

from django.db.models import Avg, Count, Q, Sum
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics

from catalog.models import Book
from circulation.models import Issue, Reservation

from .permissions import IsAuthenticatedReadOnly
from .serializers import BookSerializer, MyIssueSerializer, MyReservationSerializer


@extend_schema(
    parameters=[
        OpenApiParameter('q', OpenApiTypes.STR, description='Search title, author, ISBN, category, or description'),
        OpenApiParameter('category', OpenApiTypes.STR, description='Filter by category ID or name'),
        OpenApiParameter('available_only', OpenApiTypes.BOOL, description='Set true/1 for available books only'),
    ]
)
class BookListAPIView(generics.ListAPIView):
    """Paginated read-only list of catalog books with search and category filtering."""

    serializer_class = BookSerializer
    permission_classes = [IsAuthenticatedReadOnly]
    throttle_scope = 'search'

    def get_queryset(self):
        qs = (
            Book.objects.select_related('category')
            .annotate(
                avg_rating=Avg('reviews__rating'),
                review_count=Count('reviews', distinct=True),
            )
            .order_by('-created_at', 'title')
        )
        query = self.request.query_params.get('q', '').strip()
        if query:
            clean_isbn = re.sub(r'[\s-]+', '', query)
            qs = qs.filter(
                Q(title__icontains=query)
                | Q(author__icontains=query)
                | Q(isbn__icontains=clean_isbn)
                | Q(category__name__icontains=query)
                | Q(description__icontains=query)
            )
        cat = self.request.query_params.get('category', '').strip()
        if cat:
            if cat.isdigit():
                qs = qs.filter(category_id=int(cat))
            else:
                qs = qs.filter(category__name__iexact=cat)
        avail = self.request.query_params.get('available_only', '').strip().lower()
        if avail in ('1', 'true', 'yes'):
            qs = qs.filter(available_copies__gt=0)
        return qs


class BookDetailAPIView(generics.RetrieveAPIView):
    """Retrieve details for a single catalog book."""

    serializer_class = BookSerializer
    permission_classes = [IsAuthenticatedReadOnly]
    queryset = Book.objects.select_related('category').annotate(
        avg_rating=Avg('reviews__rating'),
        review_count=Count('reviews', distinct=True),
    )


@extend_schema(
    parameters=[
        OpenApiParameter('active_only', OpenApiTypes.BOOL, description='Set true/1 for unreturned loans only'),
    ]
)
class MyIssuesListAPIView(generics.ListAPIView):
    """Paginated list of the authenticated user's own book loans."""

    serializer_class = MyIssueSerializer
    permission_classes = [IsAuthenticatedReadOnly]

    def get_queryset(self):
        qs = (
            Issue.objects.filter(member=self.request.user)
            .select_related('book')
            .order_by('-issue_date', '-id')
        )
        active_only = self.request.query_params.get('active_only', '').strip().lower()
        if active_only in ('1', 'true', 'yes'):
            qs = qs.filter(return_date__isnull=True)
        return qs


class MyReservationsListAPIView(generics.ListAPIView):
    """Paginated list of the authenticated user's own reservations."""

    serializer_class = MyReservationSerializer
    permission_classes = [IsAuthenticatedReadOnly]

    def get_queryset(self):
        return (
            Reservation.objects.filter(member=self.request.user)
            .select_related('book')
            .order_by('-reserved_on', '-id')
        )


class MyFinesListAPIView(generics.ListAPIView):
    """Paginated list of the authenticated user's fines alongside summary totals."""

    serializer_class = MyIssueSerializer
    permission_classes = [IsAuthenticatedReadOnly]

    def get_queryset(self):
        today = timezone.localdate()
        return (
            Issue.objects.filter(member=self.request.user)
            .filter(Q(fine_amount__gt=0) | Q(return_date__isnull=True, due_date__lt=today))
            .select_related('book')
            .order_by('-issue_date', '-id')
        )

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        today = timezone.localdate()
        stored_unpaid = (
            Issue.objects.filter(member=request.user, fine_amount__gt=0, fine_paid=False)
            .aggregate(total=Sum('fine_amount'))['total']
            or Decimal('0.00')
        )
        active_overdue = list(
            Issue.objects.filter(
                member=request.user,
                return_date__isnull=True,
                due_date__lt=today,
            )
        )
        accrued = sum((i.current_fine_preview for i in active_overdue), Decimal('0.00'))
        total_unpaid = (stored_unpaid + accrued).quantize(Decimal('0.01'))
        response.data['summary'] = {
            'stored_unpaid': f'{stored_unpaid:.2f}',
            'accrued_overdue': f'{accrued:.2f}',
            'total_unpaid': f'{total_unpaid:.2f}',
        }
        return response
