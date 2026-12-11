import difflib
import re
from decimal import Decimal
from typing import Any

import requests
from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser
from django.db.models import Q, Sum
from django.urls import reverse
from django.utils import timezone

from catalog.models import Book, Category
from circulation.models import Issue

ANTHROPIC_MESSAGES_URL = 'https://api.anthropic.com/v1/messages'

CATEGORY_SYNONYMS = {
    'sci-fi': ('Science', 'Fiction'),
    'scifi': ('Science', 'Fiction'),
    'tech': ('Computer Science',),
    'coding': ('Computer Science',),
    'programming': ('Computer Science',),
    'software': ('Computer Science',),
    'finance': ('Economics & Business',),
    'business': ('Economics & Business',),
    'economics': ('Economics & Business',),
    'mystery': ('Mystery & Thriller',),
    'thriller': ('Mystery & Thriller',),
    'bio': ('Biography',),
    'memoir': ('Biography',),
}

DEFAULT_QUICK_REPLIES = [
    'My issued books',
    'What is my due date?',
    'My fines',
    'Suggest a Science book',
    'Is Clean Code available?',
]


def _clean_phrase(text: str) -> str:
    """Strip surrounding punctuation and whitespace from a user phrase."""
    return re.sub(r'^[\s"\'.,?!]+|[\s"\'.,?!]+$', '', text).strip()


def _extract_book_candidate(raw: str) -> str:
    """Extract a likely book title candidate from a conversational availability question."""
    text = _clean_phrase(raw)
    patterns = (
        r'^(?:is|are)\s+(?:the\s+book\s+)?(.+?)\s+(?:currently\s+)?(?:available|in\s+stock|checked\s+out)\??$',
        r'^(?:check\s+)?availability\s+(?:of|for)\s+(.+)$',
        r'^do\s+you\s+have\s+(?:a\s+copy\s+of\s+)?(.+?)(?:\s+available)?\??$',
        r'^where\s+is\s+(?:the\s+book\s+)?(.+?)\??$',
        r'^find\s+(?:the\s+book\s+)?(.+)$',
    )
    for pat in patterns:
        m = re.match(pat, text, flags=re.IGNORECASE)
        if m:
            return _clean_phrase(m.group(1))
    stripped = re.sub(
        r'\b(?:is|available|availability|in\s+stock|check|copy|book)\b',
        ' ',
        text,
        flags=re.IGNORECASE,
    )
    return _clean_phrase(re.sub(r'\s+', ' ', stripped))


def _handle_my_issues(user: AbstractBaseUser | None) -> dict[str, Any]:
    """Return the authenticated caller's active loans and due-date status."""
    if not getattr(user, 'is_authenticated', False):
        return {
            'intent': 'my_issues',
            'reply': 'Please sign in to view your active issued books and due dates.',
            'links': [{'label': 'Sign In', 'url': reverse('accounts:login')}],
            'quick_replies': DEFAULT_QUICK_REPLIES,
        }

    active_issues = list(
        Issue.objects.filter(member=user, return_date__isnull=True)
        .select_related('book')
        .order_by('due_date', 'id')
    )
    if not active_issues:
        return {
            'intent': 'my_issues',
            'reply': 'You do not have any issued books right now. Would you like a recommendation?',
            'links': [{'label': 'Browse Catalog', 'url': reverse('catalog:book_list')}],
            'quick_replies': DEFAULT_QUICK_REPLIES,
        }

    lines = [f'You currently have {len(active_issues)} active loan(s):']
    links = []
    for issue in active_issues:
        status = f'OVERDUE by {issue.days_overdue}d' if issue.is_overdue else 'On schedule'
        lines.append(
            f'- "{issue.book.title}" — Due {issue.due_date:%b %d, %Y} ({status})'
        )
        links.append({
            'label': issue.book.title[:32],
            'url': reverse('catalog:book_detail', args=[issue.book.pk]),
        })
    links.append({'label': 'My History', 'url': reverse('accounts:my_history')})

    return {
        'intent': 'my_issues',
        'reply': '\n'.join(lines),
        'links': links[:4],
        'quick_replies': ['My fines', 'Suggest a Science book'],
    }


def _handle_my_fines(user: AbstractBaseUser | None) -> dict[str, Any]:
    """Return the authenticated caller's stored and estimated accrued unpaid fines."""
    if not getattr(user, 'is_authenticated', False):
        return {
            'intent': 'my_fines',
            'reply': 'Please sign in to view your unpaid fine balance.',
            'links': [{'label': 'Sign In', 'url': reverse('accounts:login')}],
            'quick_replies': DEFAULT_QUICK_REPLIES,
        }

    stored_unpaid = (
        Issue.objects.filter(member=user, fine_amount__gt=0, fine_paid=False)
        .aggregate(total=Sum('fine_amount'))['total']
        or Decimal('0.00')
    )
    active_overdue = list(
        Issue.objects.filter(
            member=user,
            return_date__isnull=True,
            due_date__lt=timezone.localdate(),
        )
    )
    accrued = sum((i.current_fine_preview for i in active_overdue), Decimal('0.00'))
    total_due = (stored_unpaid + accrued).quantize(Decimal('0.01'))

    if total_due <= Decimal('0.00'):
        reply = 'Great news! You have Rs 0.00 in unpaid fines.'
    else:
        parts = [f'Your total unpaid/accrued fine balance is Rs {total_due:.2f}.']
        if stored_unpaid > 0:
            parts.append(f'Unpaid recorded fines: Rs {stored_unpaid:.2f}.')
        if accrued > 0:
            parts.append(f'Estimated overdue fines on active loans: Rs {accrued:.2f}.')
        reply = ' '.join(parts)

    return {
        'intent': 'my_fines',
        'reply': reply,
        'links': [{'label': 'View My History', 'url': reverse('accounts:my_history')}],
        'quick_replies': ['My issued books', 'What is my due date?'],
    }


def _handle_book_availability(query_text: str) -> dict[str, Any]:
    """Look up book availability and shelf location via exact, substring, and fuzzy title matching."""
    candidate = _extract_book_candidate(query_text)
    if not candidate:
        return {
            'intent': 'availability',
            'reply': 'Which book would you like me to check? Try asking "Is Clean Code available?".',
            'links': [{'label': 'Browse Catalog', 'url': reverse('catalog:book_list')}],
            'quick_replies': DEFAULT_QUICK_REPLIES,
        }

    books = list(Book.objects.select_related('category').all())
    if not books:
        return {
            'intent': 'availability',
            'reply': 'The catalog is currently empty.',
            'links': [],
            'quick_replies': DEFAULT_QUICK_REPLIES,
        }

    # Exact, substring, then difflib fuzzy match
    cand_lower = candidate.lower()
    matched = [b for b in books if b.title.lower() == cand_lower]
    if not matched:
        matched = [b for b in books if cand_lower in b.title.lower()]
    if not matched:
        titles_by_lower = {b.title.lower(): b for b in books}
        close = difflib.get_close_matches(cand_lower, list(titles_by_lower.keys()), n=3, cutoff=0.45)
        matched = [titles_by_lower[t] for t in close]

    if not matched:
        return {
            'intent': 'availability',
            'reply': f'I could not find a book matching "{candidate}". Try searching the catalog for keywords or ISBN.',
            'links': [{'label': 'Search Catalog', 'url': f"{reverse('catalog:book_list')}?q={candidate}"}],
            'quick_replies': DEFAULT_QUICK_REPLIES,
        }

    lines = []
    links = []
    for book in matched[:3]:
        shelf = book.shelf_location or 'Ask at circulation desk'
        if book.available_copies > 0:
            avail_text = f'Available ({book.available_copies} of {book.total_copies} copies)'
        else:
            avail_text = f'Currently out of stock (0 of {book.total_copies} copies available — you can place a reservation)'
        lines.append(f'"{book.title}" by {book.author}: {avail_text}. Shelf: {shelf}.')
        links.append({
            'label': f'Open: {book.title[:28]}',
            'url': reverse('catalog:book_detail', args=[book.pk]),
        })

    return {
        'intent': 'availability',
        'reply': '\n'.join(lines),
        'links': links,
        'quick_replies': ['My issued books', 'Suggest a Fiction book'],
    }


def _handle_by_author(author_raw: str) -> dict[str, Any]:
    """Search matching books by author name with fuzzy spelling fallback."""
    author_q = _clean_phrase(author_raw)
    if not author_q:
        return {
            'intent': 'by_author',
            'reply': 'Which author are you looking for? Try "Find books by George Orwell".',
            'links': [{'label': 'Browse Catalog', 'url': reverse('catalog:book_list')}],
            'quick_replies': DEFAULT_QUICK_REPLIES,
        }

    matches = list(
        Book.objects.select_related('category')
        .filter(author__icontains=author_q)
        .order_by('title')[:5]
    )
    if not matches:
        all_authors = list(Book.objects.values_list('author', flat=True).distinct())
        authors_by_lower = {a.lower(): a for a in all_authors if a}
        close_authors = difflib.get_close_matches(
            author_q.lower(), list(authors_by_lower.keys()), n=2, cutoff=0.55
        )
        if close_authors:
            resolved = [authors_by_lower[a] for a in close_authors]
            matches = list(
                Book.objects.select_related('category')
                .filter(author__in=resolved)
                .order_by('title')[:5]
            )

    if not matches:
        return {
            'intent': 'by_author',
            'reply': f'I found no books by "{author_q}" in the catalog right now.',
            'links': [{'label': 'Search Catalog', 'url': f"{reverse('catalog:book_list')}?q={author_q}"}],
            'quick_replies': DEFAULT_QUICK_REPLIES,
        }

    lines = [f'Books by {matches[0].author}:']
    links = []
    for book in matches:
        avail = f'{book.available_copies}/{book.total_copies} available'
        lines.append(f'- "{book.title}" ({avail}) — Shelf: {book.shelf_location or "Circulation desk"}')
        links.append({
            'label': book.title[:30],
            'url': reverse('catalog:book_detail', args=[book.pk]),
        })

    return {
        'intent': 'by_author',
        'reply': '\n'.join(lines),
        'links': links[:4],
        'quick_replies': DEFAULT_QUICK_REPLIES[:3],
    }


def _handle_by_category(cat_raw: str) -> dict[str, Any]:
    """Recommend available or popular titles for a matched category or synonym."""
    raw_clean = _clean_phrase(cat_raw)
    categories = list(Category.objects.all())
    if not categories:
        return {
            'intent': 'by_category',
            'reply': 'No book categories are configured yet.',
            'links': [],
            'quick_replies': DEFAULT_QUICK_REPLIES,
        }

    target_cats = [c for c in categories if raw_clean.lower() in c.name.lower()]
    if not target_cats:
        for syn_key, syn_names in CATEGORY_SYNONYMS.items():
            if syn_key in raw_clean.lower():
                target_cats = [
                    c for c in categories
                    if any(s.lower() == c.name.lower() for s in syn_names)
                ]
                if target_cats:
                    break
    if not target_cats and raw_clean:
        by_lower = {c.name.lower(): c for c in categories}
        close = difflib.get_close_matches(raw_clean.lower(), list(by_lower.keys()), n=2, cutoff=0.45)
        target_cats = [by_lower[name] for name in close]

    if not target_cats:
        available_names = ', '.join(c.name for c in categories)
        return {
            'intent': 'by_category',
            'reply': f'I could not match "{raw_clean}" to a category. Available categories: {available_names}.',
            'links': [{'label': 'Browse Catalog', 'url': reverse('catalog:book_list')}],
            'quick_replies': [f'Suggest a {c.name} book' for c in categories[:3]],
        }

    books = list(
        Book.objects.select_related('category')
        .filter(category__in=target_cats)
        .order_by('-available_copies', 'title')[:5]
    )
    cat_label = ' / '.join(c.name for c in target_cats)
    if not books:
        return {
            'intent': 'by_category',
            'reply': f'There are currently no books listed under {cat_label}.',
            'links': [{'label': 'Browse Catalog', 'url': reverse('catalog:book_list')}],
            'quick_replies': DEFAULT_QUICK_REPLIES,
        }

    lines = [f'Recommended {cat_label} books:']
    links = []
    for book in books:
        avail = f'{book.available_copies}/{book.total_copies} available'
        lines.append(f'- "{book.title}" by {book.author} ({avail})')
        links.append({
            'label': book.title[:30],
            'url': reverse('catalog:book_detail', args=[book.pk]),
        })

    return {
        'intent': 'by_category',
        'reply': '\n'.join(lines),
        'links': links[:4],
        'quick_replies': ['My issued books', 'My fines'],
    }


def _fallback_response() -> dict[str, Any]:
    """Return a helpful default message listing supported assistant capabilities."""
    return {
        'intent': 'fallback',
        'reply': (
            "I'm your Reading Room Assistant! Here is what I can help with:\n"
            '- Book availability & shelf locations ("Is Clean Code available?")\n'
            '- Your active loans & due dates ("What is my due date?" or "My issued books")\n'
            '- Your unpaid fine balance ("My fines")\n'
            '- Searching by author ("Find books by George Orwell")\n'
            '- Category suggestions ("Suggest a Science book")'
        ),
        'links': [{'label': 'Browse Catalog', 'url': reverse('catalog:book_list')}],
        'quick_replies': DEFAULT_QUICK_REPLIES,
    }


def _build_safe_claude_context(user: AbstractBaseUser | None, query: str) -> str:
    """Build strictly user-scoped context (only public catalog + caller's own loans/fines)."""
    cat_names = list(Category.objects.values_list('name', flat=True))
    tokens = [t for t in re.findall(r'[a-z0-9]{3,}', query.lower())]
    q_filter = Q()
    for tok in tokens[:4]:
        q_filter |= Q(title__icontains=tok) | Q(author__icontains=tok) | Q(category__name__icontains=tok)
    catalog_qs = Book.objects.select_related('category')
    sample_books = list((catalog_qs.filter(q_filter) if tokens else catalog_qs).order_by('title')[:12])
    if not sample_books:
        sample_books = list(catalog_qs.order_by('-available_copies', 'title')[:10])

    book_lines = [
        f'- "{b.title}" by {b.author} ({b.category.name if b.category else "General"}): '
        f'{b.available_copies}/{b.total_copies} available, shelf: {b.shelf_location or "desk"}'
        for b in sample_books
    ]

    user_lines = ['User is unauthenticated (no personal loan/fine data accessible).']
    if getattr(user, 'is_authenticated', False):
        my_issues = list(
            Issue.objects.filter(member=user, return_date__isnull=True).select_related('book')
        )
        unpaid = (
            Issue.objects.filter(member=user, fine_amount__gt=0, fine_paid=False)
            .aggregate(total=Sum('fine_amount'))['total']
            or Decimal('0.00')
        )
        loans_txt = ', '.join(
            f'"{i.book.title}" (due {i.due_date:%Y-%m-%d})' for i in my_issues
        ) or 'None'
        user_lines = [
            f'Caller username: {user.username}',
            f'Caller active loans: {loans_txt}',
            f'Caller unpaid recorded fines: Rs {unpaid:.2f}',
        ]

    return (
        'Categories: ' + ', '.join(cat_names) + '\n'
        + 'Sample Catalog Books:\n' + '\n'.join(book_lines) + '\n'
        + '\n'.join(user_lines)
    )


def _try_claude_fallback(user: AbstractBaseUser | None, message: str) -> dict[str, Any] | None:
    """Optionally call Claude API if ANTHROPIC_API_KEY is configured."""
    api_key = getattr(settings, 'ANTHROPIC_API_KEY', '').strip()
    if not api_key:
        return None

    context_block = _build_safe_claude_context(user, message)
    try:
        resp = requests.post(
            ANTHROPIC_MESSAGES_URL,
            headers={
                'x-api-key': api_key,
                'anthropic-version': '2023-06-01',
                'content-type': 'application/json',
            },
            json={
                'model': getattr(settings, 'ANTHROPIC_MODEL', 'claude-3-5-haiku-latest'),
                'max_tokens': 250,
                'system': (
                    'You are the concise, helpful LibraryHub Reading Room assistant. '
                    'Answer strictly using the provided library context and never invent data.'
                ),
                'messages': [
                    {
                        'role': 'user',
                        'content': f'Library context:\n{context_block}\n\nQuestion: {message}',
                    }
                ],
            },
            timeout=8,
        )
        resp.raise_for_status()
        data = resp.json()
        content_blocks = data.get('content', [])
        text = ''.join(
            blk.get('text', '') for blk in content_blocks if blk.get('type') == 'text'
        ).strip()
        if not text:
            return None
        return {
            'intent': 'ai_assistant',
            'reply': text,
            'links': [{'label': 'Browse Catalog', 'url': reverse('catalog:book_list')}],
            'quick_replies': DEFAULT_QUICK_REPLIES[:3],
        }
    except (requests.RequestException, ValueError, KeyError):
        return None


def generate_chatbot_reply(user: AbstractBaseUser | None, message: str) -> dict[str, Any]:
    """Match a library user query to a rule-based intent (with optional Claude API fallback)."""
    text = (message or '').strip()
    if not text:
        return _fallback_response()

    lower = text.lower()

    # 1. Active issued books / due dates (member-scoped)
    if re.search(
        r'\b(due\s+dates?|when\s+(?:is|are)\s+.*due|my\s+(?:issued|borrowed|active)\s+books?|my\s+loans?|issued\s+books)\b',
        lower,
    ):
        return _handle_my_issues(user)

    # 2. Unpaid fines (member-scoped)
    if re.search(r'\b(my\s+fines?|fines?|how\s+much\s+do\s+i\s+owe|unpaid|penalty|penalties)\b', lower):
        return _handle_my_fines(user)

    # 3. Availability / shelf location check (must run before generic category words)
    if re.search(
        r'^(?:is|are)\s+.+\s+(?:available|in\s+stock)\b|\bavailability\b|\bavailable\b|\bdo\s+you\s+have\b|\bwhere\s+is\b',
        lower,
    ):
        return _handle_book_availability(text)

    # 4. Find books by author
    author_match = re.match(
        r'^(?:find\s+)?books?\s+(?:written\s+)?by\s+(.+)$|^author[:\s]+(.+)$',
        lower,
    )
    if author_match:
        author_part = author_match.group(1) or author_match.group(2)
        return _handle_by_author(author_part)

    # 5. Suggest / find category book
    cat_match = re.match(
        r'^(?:suggest|recommend|show|find)(?:\s+me)?(?:\s+(?:a|an|some))?\s+(.+?)\s+(?:books?|reads?|novels?|titles?)\b'
        r'|^(?:suggest|recommend)\s+(?:a|an|some)?\s*(.+)$'
        r'|^books?\s+(?:in|under|about)\s+(.+)$',
        lower,
    )
    if cat_match:
        cat_part = next((g for g in cat_match.groups() if g), '')
        return _handle_by_category(cat_part)

    # Also match direct category keyword queries like "Fiction books" or "Science book"
    direct_cat = re.match(r'^(.+?)\s+books?$', lower)
    if direct_cat:
        return _handle_by_category(direct_cat.group(1))

    # 6. Optional Claude fallback if ANTHROPIC_API_KEY is set; else rule-based fallback
    ai_reply = _try_claude_fallback(user, text)
    if ai_reply is not None:
        return ai_reply

    return _fallback_response()
