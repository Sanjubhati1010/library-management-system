import json
import re
from datetime import timedelta

import requests
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Avg, Count, F, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from accounts.permissions import admin_required, safe_redirect, staff_required
from analytics.models import AuditLog
from analytics.services import get_book_mini_map_context
from circulation.models import Issue, Notification, Reservation, Wishlist
from circulation.services import (
    notify_next_waiting_reservation,
    notify_wishlist_available,
)
from config.cache_utils import get_or_set_library_cache
from config.security import check_rate_limit, get_rate_limit_identity

from .ai_services import (
    DAILY_BOOK_QUESTION_LIMIT,
    BookAIError,
    ask_about_book,
    get_or_generate_book_insight,
    get_remaining_questions_today,
    is_book_ai_enabled,
)
from .bulk_and_labels import (
    build_sample_csv_bytes,
    build_sample_xlsx_bytes,
    execute_bulk_import,
    parse_and_validate_bulk_import,
    render_barcode_labels_pdf,
)
from .forms import (
    BookDonationForm,
    BookForm,
    BookNoteForm,
    BookRequestForm,
    BookRequestReviewForm,
    BookReviewForm,
    CategoryForm,
)
from .models import Book, BookDonation, BookInsight, BookNote, BookRequest, BookReview, Category
from .services import (
    _format_passport_reader,
    create_book_note,
    get_book_passport,
    get_latest_reader_notes,
    get_readers_also_borrowed,
    smart_search_books,
)

OPEN_LIBRARY_BOOKS_URL = 'https://openlibrary.org/api/books'


@login_required
def book_list_view(request):
    """Display paginated catalog books with search, filtering, sorting, and curated shelves."""
    books = (
        Book.objects.select_related('category')
        .annotate(
            avg_rating=Avg('reviews__rating'),
            review_count=Count('reviews', distinct=True),
            borrow_count=Count('issues', distinct=True),
        )
    )

    query = request.GET.get('q', '').strip()
    title_filter = request.GET.get('title', '').strip()
    author_filter = request.GET.get('author', '').strip()
    isbn_filter = request.GET.get('isbn', '').strip()
    if query or title_filter or author_filter or isbn_filter:
        allowed, _ = check_rate_limit(
            'catalog_search',
            get_rate_limit_identity(request),
            limit=45,
            window_seconds=60,
        )
        if not allowed:
            return HttpResponse(
                'Too many search requests. Please wait a minute and try again.',
                status=429,
            )
    category_id = request.GET.get('category', '').strip()
    available_only = request.GET.get('available_only') in ('1', 'true', 'on')
    raw_sort = request.GET.get('sort', '').strip()
    sort_by = raw_sort or ('relevance' if query else 'newest')

    if title_filter:
        books = books.filter(title__icontains=title_filter)
    if author_filter:
        books = books.filter(author__icontains=author_filter)
    if isbn_filter:
        clean_isbn = re.sub(r'[\s-]+', '', isbn_filter)
        books = books.filter(isbn__icontains=clean_isbn)
    if category_id:
        books = books.filter(category_id=category_id)
    if available_only:
        books = books.filter(available_copies__gt=0)

    if sort_by == 'title':
        books = books.order_by('title', '-created_at')
    elif sort_by == 'top_rated':
        books = books.order_by(F('avg_rating').desc(nulls_last=True), '-review_count', 'title')
    elif sort_by == 'most_borrowed':
        books = books.order_by('-borrow_count', 'title')
    elif sort_by == 'newest':
        books = books.order_by('-created_at', 'title')

    parsed_query = None
    if query:
        scored_books, parsed_query = smart_search_books(books, query)
        # If user explicitly picked a non-relevance sort alongside a search query, preserve ORM ordering
        if raw_sort in ('title', 'top_rated', 'most_borrowed', 'newest'):
            order_lookup = {obj.pk: idx for idx, obj in enumerate(books)}
            scored_books.sort(key=lambda obj: order_lookup.get(obj.pk, 0))
        else:
            sort_by = 'relevance'
        book_results = scored_books
    else:
        if sort_by == 'relevance':
            sort_by = 'newest'
            books = books.order_by('-created_at', 'title')
        book_results = books

    paginator = Paginator(book_results, 12)
    page_obj = paginator.get_page(request.GET.get('page'))

    query_params = request.GET.copy()
    query_params.pop('page', None)

    chip_base_params = request.GET.copy()
    chip_base_params.pop('page', None)
    chip_base_params.pop('category', None)

    show_shelves = (
        not query
        and not title_filter
        and not author_filter
        and not isbn_filter
        and not category_id
        and not available_only
        and page_obj.number == 1
    )
    popular_books = []
    new_arrivals = []
    if show_shelves:
        month_ago = timezone.localdate() - timedelta(days=30)
        popular_books = get_or_set_library_cache(
            f'popular_books_shelf:{month_ago}',
            lambda: list(
                Book.objects.select_related('category')
                .annotate(
                    recent_borrows=Count(
                        'issues',
                        filter=Q(issues__issue_date__gte=month_ago),
                        distinct=True,
                    ),
                    total_borrows=Count('issues', distinct=True),
                )
                .filter(total_borrows__gt=0)
                .order_by('-recent_borrows', '-total_borrows', 'title')[:10]
            ),
            timeout=300,
        )
        new_arrivals = get_or_set_library_cache(
            'new_arrivals_shelf',
            lambda: list(
                Book.objects.select_related('category')
                .order_by('-created_at', '-id')[:10]
            ),
            timeout=300,
        )

    held_book_ids = set(
        Issue.objects.filter(
            member=request.user,
            return_date__isnull=True,
        ).values_list('book_id', flat=True)
    )
    reserved_book_ids = set(
        Reservation.objects.filter(
            member=request.user,
            status__in=[Reservation.Status.WAITING, Reservation.Status.NOTIFIED],
        ).values_list('book_id', flat=True)
    )

    categories = get_or_set_library_cache(
        'categories_list_all',
        lambda: list(Category.objects.order_by('name')),
        timeout=300,
    )

    context = {
        'page_obj': page_obj,
        'categories': categories,
        'query': query,
        'parsed_query': parsed_query,
        'selected_category': category_id,
        'available_only': available_only,
        'sort_by': sort_by,
        'filter_querystring': query_params.urlencode(),
        'chip_base_querystring': chip_base_params.urlencode(),
        'show_shelves': show_shelves,
        'popular_books': popular_books,
        'new_arrivals': new_arrivals,
        'held_book_ids': held_book_ids,
        'reserved_book_ids': reserved_book_ids,
    }
    return render(request, 'catalog/book_list.html', context)


@login_required
def book_detail_view(request, pk):
    """Display book details, metadata, shelf location, availability, and ratings."""
    book = get_object_or_404(Book.objects.select_related('category'), pk=pk)
    active_reservation = Reservation.objects.filter(
        book=book,
        member=request.user,
        status__in=[Reservation.Status.WAITING, Reservation.Status.NOTIFIED],
    ).first()
    holds_book = Issue.objects.filter(
        book=book,
        member=request.user,
        return_date__isnull=True,
    ).exists()
    in_wishlist = Wishlist.objects.filter(book=book, member=request.user).exists()
    waiting_count = Reservation.objects.filter(
        book=book,
        status=Reservation.Status.WAITING,
    ).count()

    reviews = list(book.reviews.select_related('member').all())
    total_reviews = len(reviews)
    avg_rating = (
        sum(r.rating for r in reviews) / total_reviews
        if total_reviews
        else None
    )
    breakdown_counts = {star: 0 for star in range(1, 6)}
    for r in reviews:
        breakdown_counts[r.rating] += 1
    rating_breakdown = [
        {
            'stars': star,
            'count': breakdown_counts[star],
            'percent': round((breakdown_counts[star] / total_reviews) * 100) if total_reviews else 0,
        }
        for star in range(5, 0, -1)
    ]

    has_borrowed_before = Issue.objects.filter(
        book=book,
        member=request.user,
    ).exists()
    has_returned_before = Issue.objects.filter(
        book=book,
        member=request.user,
        return_date__isnull=False,
    ).exists()
    existing_review = next(
        (r for r in reviews if r.member_id == request.user.pk),
        None,
    )
    review_form = BookReviewForm(instance=existing_review)
    note_form = BookNoteForm()

    is_staff_viewer = bool(
        request.user.is_superuser
        or request.user.role in ('admin', 'librarian')
    )
    for rev in reviews:
        initials = _format_passport_reader(rev.member, False)
        rev.public_avatar = initials.replace('.', '')[:2] or 'R'
        if is_staff_viewer:
            rev.public_author = rev.member.get_full_name() or rev.member.username
        elif rev.member_id == request.user.pk:
            rev.public_author = 'You'
            rev.public_avatar = 'ME'
        else:
            rev.public_author = f'Reader {initials}'
    passport = get_book_passport(
        book,
        request.user,
        avg_rating=avg_rating,
        review_count=total_reviews,
    )
    latest_reader_notes = get_latest_reader_notes(book, limit=3)
    moderation_notes = (
        list(book.notes.select_related('author').all()[:20])
        if is_staff_viewer
        else []
    )
    ai_enabled = is_book_ai_enabled()
    requested_tab = (request.GET.get('tab') or 'overview').strip().lower()
    allowed_tabs = {'overview', 'passport', 'reviews', 'notes', 'ask'}
    if requested_tab not in allowed_tabs or (requested_tab == 'ask' and not ai_enabled):
        requested_tab = 'overview'
    active_tab = requested_tab

    availability_percent = (
        round((book.available_copies / book.total_copies) * 100)
        if book.total_copies
        else 0
    )
    more_by_author = get_or_set_library_cache(
        f'book_more_author:{book.pk}',
        lambda: list(
            Book.objects.select_related('category')
            .filter(author__iexact=book.author)
            .exclude(pk=book.pk)[:6]
        ),
        timeout=300,
    )
    readers_also_borrowed = get_or_set_library_cache(
        f'book_also_borrowed:{book.pk}',
        lambda: get_readers_also_borrowed(book, limit=6),
        timeout=300,
    )
    similar_books = []
    if book.category_id:
        similar_books = get_or_set_library_cache(
            f'book_similar:{book.pk}:{book.category_id}',
            lambda: list(
                Book.objects.select_related('category')
                .filter(category_id=book.category_id)
                .exclude(pk=book.pk)
                .order_by('-created_at', 'title')[:6]
            ),
            timeout=300,
        )

    return render(
        request,
        'catalog/book_detail.html',
        {
            'book': book,
            'active_reservation': active_reservation,
            'holds_book': holds_book,
            'in_wishlist': in_wishlist,
            'waiting_count': waiting_count,
            'reviews': reviews,
            'avg_rating': avg_rating,
            'review_count': total_reviews,
            'rating_breakdown': rating_breakdown,
            'has_borrowed_before': has_borrowed_before,
            'has_returned_before': has_returned_before,
            'existing_review': existing_review,
            'review_form': review_form,
            'note_form': note_form,
            'passport': passport,
            'latest_reader_notes': latest_reader_notes,
            'moderation_notes': moderation_notes,
            'is_staff_viewer': is_staff_viewer,
            'active_tab': active_tab,
            'mini_map': get_book_mini_map_context(book),
            'ai_enabled': ai_enabled,
            'ai_insight': BookInsight.objects.filter(book=book).first() if ai_enabled else None,
            'ai_remaining_questions': get_remaining_questions_today(request.user) if ai_enabled else 0,
            'ai_daily_limit': DAILY_BOOK_QUESTION_LIMIT,
            'availability_percent': availability_percent,
            'readers_also_borrowed': readers_also_borrowed,
            'more_by_author': more_by_author,
            'similar_books': similar_books,
        },
    )


@login_required
@require_POST
def add_book_note_view(request, pk):
    """Allow a member who has returned a book to leave an anonymous pass-it-on note."""
    book = get_object_or_404(Book, pk=pk)
    has_returned = Issue.objects.filter(
        book=book,
        member=request.user,
        return_date__isnull=False,
    ).exists()
    if not has_returned:
        raise PermissionDenied(
            'You can only leave a pass-it-on note for books you have returned.'
        )

    raw_text = request.POST.get('text', '')
    try:
        create_book_note(book=book, author=request.user, raw_text=raw_text)
    except ValidationError as exc:
        messages.error(request, exc.messages[0] if exc.messages else str(exc))
    else:
        messages.success(
            request,
            f'Your anonymous note was slipped inside "{book.title}" for the next reader.',
        )
    return safe_redirect(request, reverse('catalog:book_detail', args=[book.pk]))


@staff_required
@require_POST
def toggle_book_note_hide_view(request, pk):
    """Hide or restore an inappropriate anonymous pass-it-on note (staff only)."""
    note = get_object_or_404(BookNote.objects.select_related('book'), pk=pk)
    note.is_hidden = not note.is_hidden
    note.save(update_fields=['is_hidden'])
    state_label = 'hidden' if note.is_hidden else 'restored'
    messages.info(request, f'Pass-it-on note has been {state_label}.')
    return safe_redirect(request, reverse('catalog:book_detail', args=[note.book_id]))


@login_required
@require_POST
def generate_book_insight_view(request, pk):
    """Generate and cache AI summary, target audience, and 3 discussion questions for a book."""
    allowed, _ = check_rate_limit(
        'ask_book_ai',
        get_rate_limit_identity(request),
        limit=15,
        window_seconds=60,
    )
    wants_json = (
        request.headers.get('x-requested-with') == 'XMLHttpRequest'
        or 'application/json' in request.headers.get('accept', '')
    )
    if not allowed:
        msg = 'Too many AI requests. Please wait a minute and try again.'
        if wants_json:
            return JsonResponse({'error': msg}, status=429)
        return HttpResponse(msg, status=429)

    book = get_object_or_404(Book.objects.select_related('category'), pk=pk)

    if not is_book_ai_enabled():
        msg = 'Ask this book is unavailable because no AI key is configured.'
        if wants_json:
            return JsonResponse({'error': msg}, status=503)
        messages.error(request, msg)
        return redirect('catalog:book_detail', pk=book.pk)

    try:
        insight = get_or_generate_book_insight(book)
    except BookAIError as exc:
        if wants_json:
            return JsonResponse({'error': str(exc)}, status=exc.status_code)
        messages.error(request, str(exc))
        return redirect('catalog:book_detail', pk=book.pk)

    if wants_json:
        return JsonResponse({
            'short_summary': insight.short_summary,
            'who_is_this_for': insight.who_is_this_for,
            'questions': insight.discussion_questions,
        })
    messages.success(request, f'Generated AI reader guide for "{book.title}".')
    return redirect('catalog:book_detail', pk=book.pk)


@login_required
@require_POST
def ask_book_ai_view(request, pk):
    """Answer a member question about a specific book using Claude metadata-only prompt."""
    allowed, _ = check_rate_limit(
        'ask_book_ai',
        get_rate_limit_identity(request),
        limit=15,
        window_seconds=60,
    )
    if not allowed:
        return JsonResponse(
            {'error': 'Too many AI questions in a short period. Please wait a minute and try again.'},
            status=429,
        )

    book = get_object_or_404(Book.objects.select_related('category'), pk=pk)

    raw_question = ''
    if (request.content_type or '').startswith('application/json'):
        try:
            body = json.loads(request.body.decode('utf-8') or '{}')
            if isinstance(body, dict):
                raw_question = str(body.get('question') or '')
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'error': 'Invalid JSON request payload.'}, status=400)
    else:
        raw_question = request.POST.get('question', '')

    try:
        result = ask_about_book(book, request.user, raw_question)
    except BookAIError as exc:
        return JsonResponse({'error': str(exc)}, status=exc.status_code)

    return JsonResponse(result)


@login_required
@require_POST
def book_review_submit_view(request, pk):
    """Allow members who have borrowed a book to post or update a 1-5 star review."""
    book = get_object_or_404(Book, pk=pk)
    has_borrowed = Issue.objects.filter(book=book, member=request.user).exists()
    if not has_borrowed:
        raise PermissionDenied('Only members who have borrowed this book can review it.')

    existing_review = BookReview.objects.filter(book=book, member=request.user).first()
    form = BookReviewForm(request.POST, instance=existing_review)
    if form.is_valid():
        review = form.save(commit=False)
        review.book = book
        review.member = request.user
        review.save()
        messages.success(request, 'Thank you! Your review has been saved.')
    else:
        messages.error(request, 'Please select a valid rating between 1 and 5.')
    return redirect('catalog:book_detail', pk=book.pk)


@staff_required
def review_list_view(request):
    """Display all member reviews for admin/librarian moderation."""
    query = request.GET.get('q', '').strip()
    rating_filter = request.GET.get('rating', '').strip()

    reviews = BookReview.objects.select_related('book', 'member').all()
    if query:
        reviews = reviews.filter(
            Q(book__title__icontains=query)
            | Q(member__username__icontains=query)
            | Q(comment__icontains=query)
        )
    if rating_filter.isdigit():
        reviews = reviews.filter(rating=int(rating_filter))

    paginator = Paginator(reviews, 20)
    page_obj = paginator.get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)

    return render(
        request,
        'catalog/review_list.html',
        {
            'page_obj': page_obj,
            'query': query,
            'rating_filter': rating_filter,
            'filter_querystring': params.urlencode(),
        },
    )


@staff_required
@require_POST
def review_delete_view(request, pk):
    """Allow admin or librarian to delete an inappropriate review."""
    review = get_object_or_404(BookReview.objects.select_related('book'), pk=pk)
    book_pk = review.book_id
    book_title = review.book.title
    review.delete()
    messages.info(request, f'Removed review on "{book_title}".')
    return safe_redirect(request, reverse('catalog:book_detail', args=[book_pk]))


@staff_required
def book_create_view(request):
    """Create a new catalog book (admin and librarian only)."""
    if request.method == 'POST':
        form = BookForm(request.POST)
        if form.is_valid():
            book = form.save()
            messages.success(request, f'"{book.title}" has been added to the catalog.')
            return redirect('catalog:book_detail', pk=book.pk)
        messages.error(request, 'Please fix the errors below before saving.')
    else:
        form = BookForm()

    return render(
        request,
        'catalog/book_form.html',
        {'form': form, 'is_edit': False},
    )


@staff_required
def book_update_view(request, pk):
    """Update an existing catalog book (admin and librarian only)."""
    book = get_object_or_404(Book, pk=pk)
    previous_available = book.available_copies
    if request.method == 'POST':
        form = BookForm(request.POST, instance=book)
        if form.is_valid():
            book = form.save()
            if previous_available == 0 and book.available_copies > 0:
                notified = notify_next_waiting_reservation(book)
                exclude_ids = {notified.member_id} if notified else set()
                notify_wishlist_available(book, exclude_member_ids=exclude_ids)
            messages.success(request, f'"{book.title}" has been updated.')
            return redirect('catalog:book_detail', pk=book.pk)
        messages.error(request, 'Please fix the errors below before saving.')
    else:
        form = BookForm(instance=book)

    return render(
        request,
        'catalog/book_form.html',
        {'form': form, 'book': book, 'is_edit': True},
    )


@staff_required
def book_delete_view(request, pk):
    """Delete a book if it has no active issues (admin and librarian only)."""
    book = get_object_or_404(Book, pk=pk)
    if book.has_active_issues():
        messages.error(
            request,
            f'Cannot delete "{book.title}" because it currently has active issued copies.',
        )
        return redirect('catalog:book_detail', pk=book.pk)

    if request.method == 'POST':
        title = book.title
        isbn = book.isbn
        book_pk = book.pk
        book.delete()
        AuditLog.objects.create(
            user=request.user,
            action=AuditLog.Action.BOOK_DELETE,
            target=f'{title} ({isbn})',
            details=f'Deleted book record #{book_pk}.',
        )
        messages.success(request, f'"{title}" has been removed from the catalog.')
        return redirect('catalog:book_list')

    return render(request, 'catalog/book_confirm_delete.html', {'book': book})


@staff_required
def category_list_view(request):
    """List paginated categories with book counts."""
    categories_qs = Category.objects.annotate(book_count=Count('books')).order_by('name')
    paginator = Paginator(categories_qs, 24)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(
        request,
        'catalog/category_list.html',
        {'categories': page_obj, 'page_obj': page_obj},
    )


@staff_required
def category_create_view(request):
    """Create a new category."""
    if request.method == 'POST':
        form = CategoryForm(request.POST)
        if form.is_valid():
            category = form.save()
            messages.success(request, f'Category "{category.name}" created.')
            return redirect('catalog:category_list')
        messages.error(request, 'Please correct the errors below.')
    else:
        form = CategoryForm()

    return render(
        request,
        'catalog/category_form.html',
        {'form': form, 'is_edit': False},
    )


@staff_required
def category_update_view(request, pk):
    """Update an existing category."""
    category = get_object_or_404(Category, pk=pk)
    if request.method == 'POST':
        form = CategoryForm(request.POST, instance=category)
        if form.is_valid():
            category = form.save()
            messages.success(request, f'Category "{category.name}" updated.')
            return redirect('catalog:category_list')
        messages.error(request, 'Please correct the errors below.')
    else:
        form = CategoryForm(instance=category)

    return render(
        request,
        'catalog/category_form.html',
        {'form': form, 'category': category, 'is_edit': True},
    )


@staff_required
def category_delete_view(request, pk):
    """Delete a category after confirmation."""
    category = get_object_or_404(Category, pk=pk)
    if request.method == 'POST':
        name = category.name
        category.delete()
        messages.success(request, f'Category "{name}" deleted.')
        return redirect('catalog:category_list')

    return render(
        request,
        'catalog/category_confirm_delete.html',
        {'category': category, 'book_count': category.books.count()},
    )


@staff_required
@require_GET
def isbn_lookup_view(request):
    """Query Open Library API by ISBN and return normalized book metadata JSON."""
    raw_isbn = request.GET.get('isbn', '').strip()
    clean_isbn = re.sub(r'[\s-]+', '', raw_isbn).upper()

    if not re.fullmatch(r'(\d{9}[\dX]|\d{13})', clean_isbn):
        return JsonResponse(
            {'error': 'Please enter a valid 10- or 13-digit ISBN.'},
            status=400,
        )

    bibkey = f'ISBN:{clean_isbn}'
    try:
        response = requests.get(
            OPEN_LIBRARY_BOOKS_URL,
            params={'bibkeys': bibkey, 'format': 'json', 'jscmd': 'data'},
            timeout=8,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException:
        return JsonResponse(
            {
                'error': (
                    'Unable to reach Open Library right now. '
                    'Please check your internet connection or fill details manually.'
                )
            },
            status=503,
        )
    except ValueError:
        return JsonResponse(
            {'error': 'Received an invalid response from Open Library.'},
            status=502,
        )

    book_data = payload.get(bibkey)
    if not book_data:
        return JsonResponse(
            {'error': f'No book details found for ISBN {clean_isbn}.'},
            status=404,
        )

    authors = ', '.join(
        author.get('name', '').strip()
        for author in book_data.get('authors', [])
        if author.get('name')
    )
    publishers = ', '.join(
        pub.get('name', '').strip()
        for pub in book_data.get('publishers', [])
        if pub.get('name')
    )
    cover = book_data.get('cover') or {}
    cover_url = (
        cover.get('large')
        or cover.get('medium')
        or cover.get('small')
        or ''
    )

    return JsonResponse({
        'isbn': clean_isbn,
        'title': book_data.get('title', ''),
        'author': authors,
        'publisher': publishers,
        'cover_url': cover_url,
    })


@login_required
def book_request_list_create_view(request):
    """Allow members to submit a request for a new book and view their request statuses."""
    if request.method == 'POST':
        form = BookRequestForm(request.POST)
        if form.is_valid():
            book_req = form.save(commit=False)
            book_req.member = request.user
            book_req.save()
            messages.success(
                request,
                f'Submitted your request for "{book_req.title}". We will notify you once reviewed.',
            )
            return redirect('catalog:book_request_list')
        messages.error(request, 'Please provide both the book title and author.')
    else:
        form = BookRequestForm()

    my_requests_qs = BookRequest.objects.filter(member=request.user)
    paginator = Paginator(my_requests_qs, 12)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(
        request,
        'catalog/book_request_list.html',
        {
            'form': form,
            'my_requests': page_obj,
            'my_requests_total': paginator.count,
            'page_obj': page_obj,
        },
    )


@staff_required
def book_request_manage_view(request):
    """Staff review queue for member book acquisition requests."""
    status_filter = request.GET.get('status', '').strip()
    requests_qs = BookRequest.objects.select_related('member').all()
    if status_filter in (
        BookRequest.Status.PENDING,
        BookRequest.Status.APPROVED,
        BookRequest.Status.REJECTED,
    ):
        requests_qs = requests_qs.filter(status=status_filter)
    else:
        status_filter = ''

    counts_qs = BookRequest.objects.aggregate(
        pending=Count('id', filter=Q(status=BookRequest.Status.PENDING)),
        approved=Count('id', filter=Q(status=BookRequest.Status.APPROVED)),
        rejected=Count('id', filter=Q(status=BookRequest.Status.REJECTED)),
    )

    paginator = Paginator(requests_qs, 15)
    page_obj = paginator.get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)

    return render(
        request,
        'catalog/book_request_manage.html',
        {
            'page_obj': page_obj,
            'status_filter': status_filter,
            'filter_querystring': params.urlencode(),
            'counts': counts_qs,
            'status_choices': BookRequest.Status.choices,
        },
    )


@staff_required
@require_POST
def book_request_review_view(request, pk):
    """Approve or reject a book request with an optional admin note and notify the member."""
    book_req = get_object_or_404(BookRequest.objects.select_related('member'), pk=pk)
    previous_status = book_req.status
    form = BookRequestReviewForm(request.POST, instance=book_req)
    if form.is_valid():
        updated = form.save()
        if updated.status != previous_status:
            note_suffix = f' Note: {updated.admin_note}' if updated.admin_note else ''
            Notification.objects.create(
                member=updated.member,
                message=(
                    f'Your book request "{updated.title}" has been '
                    f'{updated.get_status_display().lower()}.{note_suffix}'
                ),
                link=reverse('catalog:book_request_list'),
            )
        messages.success(
            request,
            f'Updated "{updated.title}" to {updated.get_status_display()}.',
        )
    else:
        messages.error(request, 'Invalid review status selected.')
    return safe_redirect(request, 'catalog:book_request_manage')


def _generate_donation_isbn(donation_id: int) -> str:
    """Generate a unique 13-digit synthetic ISBN when a donated book omits one."""
    seq = donation_id
    while True:
        candidate = f'979{seq % 10_000_000_000:010d}'
        if not Book.objects.filter(isbn=candidate).exists():
            return candidate
        seq += 1


@login_required
def donation_list_create_view(request):
    """Allow members to submit book donations, track approvals, and see Top Donors."""
    UserModel = get_user_model()
    if request.method == 'POST':
        form = BookDonationForm(request.POST)
        if form.is_valid():
            donation = form.save(commit=False)
            donation.member = request.user
            donation.save()
            messages.success(
                request,
                f'Thank you! Your donation "{donation.title}" has been submitted for admin approval.',
            )
            return redirect('catalog:donation_list')
        messages.error(request, 'Please correct the donation form errors below.')
    else:
        form = BookDonationForm()

    my_donations_qs = BookDonation.objects.filter(member=request.user).select_related('catalog_book')
    paginator = Paginator(my_donations_qs, 12)
    page_obj = paginator.get_page(request.GET.get('page'))
    top_donors = list(
        UserModel.objects.filter(reward_points__gt=0)
        .annotate(
            approved_donations=Count(
                'book_donations',
                filter=Q(book_donations__status=BookDonation.Status.APPROVED),
            )
        )
        .order_by('-reward_points', '-approved_donations', 'username')[:10]
    )
    is_staff_viewer = bool(
        request.user.is_superuser or request.user.role in ('admin', 'librarian')
    )
    for donor in top_donors:
        initials = _format_passport_reader(donor, False)
        donor.public_avatar = initials.replace('.', '')[:2] or 'D'
        if is_staff_viewer:
            donor.public_name = donor.get_full_name() or donor.username
        elif donor.pk == request.user.pk:
            donor.public_name = 'You'
            donor.public_avatar = 'ME'
        else:
            donor.public_name = f'Donor {initials}'

    return render(
        request,
        'catalog/donation_list.html',
        {
            'form': form,
            'my_donations': page_obj,
            'page_obj': page_obj,
            'top_donors': top_donors,
            'condition_points': BookDonation.CONDITION_POINTS,
        },
    )


@admin_required
def donation_manage_view(request):
    """Admin review queue for member book donations."""
    status_filter = request.GET.get('status', '').strip()
    donations_qs = BookDonation.objects.select_related('member', 'catalog_book', 'reviewed_by').all()
    if status_filter in (
        BookDonation.Status.PENDING,
        BookDonation.Status.APPROVED,
        BookDonation.Status.REJECTED,
    ):
        donations_qs = donations_qs.filter(status=status_filter)
    else:
        status_filter = ''

    counts = BookDonation.objects.aggregate(
        pending=Count('id', filter=Q(status=BookDonation.Status.PENDING)),
        approved=Count('id', filter=Q(status=BookDonation.Status.APPROVED)),
        rejected=Count('id', filter=Q(status=BookDonation.Status.REJECTED)),
    )

    paginator = Paginator(donations_qs, 15)
    page_obj = paginator.get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)

    return render(
        request,
        'catalog/donation_manage.html',
        {
            'page_obj': page_obj,
            'status_filter': status_filter,
            'filter_querystring': params.urlencode(),
            'counts': counts,
            'categories': Category.objects.order_by('name'),
        },
    )


@admin_required
@require_POST
def donation_review_view(request, pk):
    """Approve or reject a member book donation; approval adds/increments catalog and awards points."""
    decision = request.POST.get('decision', '').strip().lower()
    admin_note = request.POST.get('admin_note', '').strip()[:255]
    category_id = request.POST.get('category', '').strip()

    if decision not in (BookDonation.Status.APPROVED, BookDonation.Status.REJECTED):
        messages.error(request, 'Invalid donation decision.')
        return safe_redirect(request, 'catalog:donation_manage')

    with transaction.atomic():
        donation = (
            BookDonation.objects.select_for_update()
            .select_related('member')
            .filter(pk=pk)
            .first()
        )
        if donation is None:
            messages.error(request, 'Donation record not found.')
            return safe_redirect(request, 'catalog:donation_manage')

        if donation.status != BookDonation.Status.PENDING:
            messages.warning(
                request,
                f'Donation "{donation.title}" has already been {donation.get_status_display().lower()}.',
            )
            return safe_redirect(request, 'catalog:donation_manage')

        donation.reviewed_by = request.user
        donation.reviewed_at = timezone.now()
        donation.admin_note = admin_note

        if decision == BookDonation.Status.REJECTED:
            donation.status = BookDonation.Status.REJECTED
            donation.save(
                update_fields=['status', 'reviewed_by', 'reviewed_at', 'admin_note']
            )
            note_suffix = f' Note: {admin_note}' if admin_note else ''
            Notification.objects.create(
                member=donation.member,
                message=f'Your book donation "{donation.title}" was declined.{note_suffix}',
                link=reverse('catalog:donation_list'),
            )
            messages.info(request, f'Rejected donation "{donation.title}".')
            return safe_redirect(request, 'catalog:donation_manage')

        # Approve donation: match existing book by ISBN or exact title+author, else create new book
        existing_book = None
        if donation.isbn:
            existing_book = Book.objects.select_for_update().filter(isbn=donation.isbn).first()
        if existing_book is None:
            existing_book = (
                Book.objects.select_for_update()
                .filter(
                    title__iexact=donation.title.strip(),
                    author__iexact=donation.author.strip(),
                )
                .first()
            )

        if existing_book is not None:
            was_unavailable = existing_book.available_copies == 0
            existing_book.total_copies += 1
            existing_book.available_copies += 1
            existing_book.save(update_fields=['total_copies', 'available_copies'])
            catalog_book = existing_book
            action_note = f'Added +1 copy to existing book #{catalog_book.pk}.'
            if was_unavailable:
                notify_next_waiting_reservation(catalog_book)
                notify_wishlist_available(catalog_book)
        else:
            category = None
            if category_id.isdigit():
                category = Category.objects.filter(pk=int(category_id)).first()
            isbn_value = donation.isbn or _generate_donation_isbn(donation.pk)
            if Book.objects.filter(isbn=isbn_value).exists():
                isbn_value = _generate_donation_isbn(donation.pk)
            catalog_book = Book.objects.create(
                title=donation.title.strip(),
                author=donation.author.strip(),
                isbn=isbn_value,
                category=category,
                description=donation.notes.strip()
                or f'Generously donated to LibraryHub by {donation.member.get_full_name() or donation.member.username}.',
                total_copies=1,
                available_copies=1,
            )
            action_note = f'Created new catalog book #{catalog_book.pk}.'

        points = BookDonation.CONDITION_POINTS.get(donation.condition, 25)
        donation.status = BookDonation.Status.APPROVED
        donation.points_awarded = points
        donation.catalog_book = catalog_book
        donation.save(
            update_fields=[
                'status',
                'points_awarded',
                'catalog_book',
                'reviewed_by',
                'reviewed_at',
                'admin_note',
            ]
        )

        UserModel = get_user_model()
        UserModel.objects.filter(pk=donation.member_id).update(
            reward_points=F('reward_points') + points
        )

        Notification.objects.create(
            member=donation.member,
            message=(
                f'Your donation "{donation.title}" was approved! '
                f'+{points} reward points added to your profile.'
            ),
            link=reverse('catalog:book_detail', args=[catalog_book.pk]),
        )
        AuditLog.objects.create(
            user=request.user,
            action=AuditLog.Action.DONATION_APPROVED,
            target=f'{catalog_book.title} ({donation.member.username})',
            details=f'{action_note} Awarded {points} reward points.',
        )

    messages.success(
        request,
        (
            f'Approved donation "{donation.title}" (+{points} pts to '
            f'{donation.member.username}) and updated the catalog.'
        ),
    )
    return safe_redirect(request, 'catalog:donation_manage')


@admin_required
def bulk_import_sample_view(request):
    """Download a sample CSV or XLSX file for catalog bulk book import."""
    fmt = (request.GET.get('format') or 'csv').strip().lower()
    if fmt == 'xlsx':
        resp = HttpResponse(
            build_sample_xlsx_bytes(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        resp['Content-Disposition'] = 'attachment; filename="libraryhub_sample_books.xlsx"'
        return resp
    resp = HttpResponse(build_sample_csv_bytes(), content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = 'attachment; filename="libraryhub_sample_books.csv"'
    return resp


@admin_required
def bulk_import_books_view(request):
    """Two-step CSV/Excel bulk import for admins with per-row validation preview."""
    preview = None

    if request.method == 'POST':
        action = (request.POST.get('action') or 'preview').strip().lower()
        if action == 'confirm':
            valid_rows = request.session.pop('_bulk_import_rows', None)
            if not valid_rows:
                messages.error(request, 'No validated import batch found. Please upload and preview your file first.')
                return redirect('catalog:bulk_import')
            created, updated = execute_bulk_import(valid_rows, actor=request.user)
            messages.success(
                request,
                f'Bulk import finished: {created} new book(s) added, {updated} existing book(s) restocked.',
            )
            return redirect('catalog:book_list')

        uploaded_file = request.FILES.get('file')
        if uploaded_file is None:
            messages.error(request, 'Please choose a .csv or .xlsx file to preview.')
        else:
            try:
                preview = parse_and_validate_bulk_import(uploaded_file)
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                if preview['valid_count'] > 0:
                    request.session['_bulk_import_rows'] = preview['valid_rows']
                else:
                    request.session.pop('_bulk_import_rows', None)
                if preview['error_count']:
                    messages.warning(
                        request,
                        f"Preview ready: {preview['valid_count']} valid row(s), {preview['error_count']} row(s) have errors.",
                    )
                else:
                    messages.success(
                        request,
                        f"All {preview['valid_count']} row(s) passed validation and are ready to import.",
                    )

    return render(
        request,
        'catalog/bulk_import.html',
        {'preview': preview},
    )


@staff_required
def barcode_labels_view(request):
    """Select books and generate a printable A4 PDF sheet of QR/ISBN shelf labels."""
    if request.method == 'POST':
        selected_ids = [
            int(pk) for pk in request.POST.getlist('book_ids') if str(pk).isdigit()
        ]
        if not selected_ids:
            messages.error(request, 'Select at least one book to generate labels.')
        else:
            selected_books = list(
                Book.objects.filter(pk__in=selected_ids).order_by('shelf_location', 'title')
            )
            if not selected_books:
                messages.error(request, 'No matching books found for label generation.')
            else:
                pdf_bytes = render_barcode_labels_pdf(selected_books)
                resp = HttpResponse(pdf_bytes, content_type='application/pdf')
                resp['Content-Disposition'] = 'inline; filename="libraryhub_book_labels.pdf"'
                return resp

    query = request.GET.get('q', '').strip()
    books_qs = Book.objects.select_related('category').order_by('shelf_location', 'title')
    if query:
        clean_isbn = re.sub(r'[\s-]+', '', query)
        books_qs = books_qs.filter(
            Q(title__icontains=query)
            | Q(author__icontains=query)
            | Q(isbn__icontains=clean_isbn)
            | Q(shelf_location__icontains=query)
        )
    paginator = Paginator(books_qs, 36)
    page_obj = paginator.get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)

    return render(
        request,
        'catalog/barcode_labels.html',
        {
            'page_obj': page_obj,
            'query': query,
            'filter_querystring': params.urlencode(),
        },
    )
