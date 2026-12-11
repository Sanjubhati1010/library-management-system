import re
from dataclasses import dataclass
from typing import Any

from django.contrib.auth.models import AbstractBaseUser
from django.core.exceptions import ValidationError
from django.db.models import Count, QuerySet
from django.utils import timezone

from circulation.models import Issue
from config.security import sanitize_plain_text

from .models import Book, BookNote

SMART_STOPWORDS = frozenset({
    'a', 'an', 'the', 'book', 'books', 'novel', 'novels', 'story', 'stories',
    'read', 'reads', 'reading', 'about', 'for', 'of', 'in', 'on', 'with',
    'by', 'and', 'or', 'to', 'me', 'my', 'find', 'show', 'want', 'looking',
    'something', 'good', 'great', 'best', 'recommend', 'similar', 'like',
})

PHRASE_REPLACEMENTS = (
    (r'\bsci[\s-]+fi\b', 'scifi'),
    (r'\bscience\s+fiction\b', 'scifi'),
    (r'\beconomics\s*(?:&|and)\s*business\b', 'economics business'),
    (r'\bmystery\s*(?:&|and)\s*thriller\b', 'mystery thriller'),
    (r'\bcomputer\s+science\b', 'computerscience'),
)

LENGTH_MODIFIERS = {
    'short': ('Short', lambda b: b.pages is not None and b.pages < 250),
    'quick': ('Short', lambda b: b.pages is not None and b.pages < 250),
    'brief': ('Short', lambda b: b.pages is not None and b.pages < 250),
    'novella': ('Short', lambda b: b.pages is not None and b.pages < 250),
    'compact': ('Short', lambda b: b.pages is not None and b.pages < 250),
    'medium': ('Medium', lambda b: b.pages is not None and 250 <= b.pages <= 500),
    'long': ('Long', lambda b: b.pages is not None and b.pages > 500),
    'epic': ('Long', lambda b: b.pages is not None and b.pages > 500),
    'thick': ('Long', lambda b: b.pages is not None and b.pages > 500),
    'lengthy': ('Long', lambda b: b.pages is not None and b.pages > 500),
    'comprehensive': ('Long', lambda b: b.pages is not None and b.pages > 500),
}

EXTRA_MODIFIERS = {
    'available': ('Available', lambda b: b.available_copies > 0),
    'classic': ('Classic', lambda b: b.publication_year is not None and b.publication_year < 1980),
    'vintage': ('Classic', lambda b: b.publication_year is not None and b.publication_year < 1980),
    'modern': ('Recent', lambda b: b.publication_year is not None and b.publication_year >= 2010),
    'recent': ('Recent', lambda b: b.publication_year is not None and b.publication_year >= 2010),
    'newest': ('Recent', lambda b: b.publication_year is not None and b.publication_year >= 2010),
}

SYNONYM_MAP = {
    'scifi': {
        'categories': ('Science', 'Fiction'),
        'keywords': ('science fiction', 'space', 'future', 'galaxy', 'planet', 'mars', 'universe', 'cosmos', 'artificial intelligence'),
    },
    'computerscience': {
        'categories': ('Computer Science',),
        'keywords': ('software', 'code', 'programming', 'algorithm', 'computer', 'system', 'data'),
    },
    'tech': {
        'categories': ('Computer Science',),
        'keywords': ('software', 'code', 'programming', 'algorithm', 'computer', 'system', 'technology'),
    },
    'coding': {
        'categories': ('Computer Science',),
        'keywords': ('code', 'programming', 'software', 'algorithm', 'developer', 'clean'),
    },
    'programming': {
        'categories': ('Computer Science',),
        'keywords': ('programming', 'code', 'software', 'algorithm', 'design'),
    },
    'software': {
        'categories': ('Computer Science',),
        'keywords': ('software', 'code', 'architecture', 'engineering', 'design'),
    },
    'cs': {
        'categories': ('Computer Science',),
        'keywords': ('computer', 'algorithm', 'software', 'code'),
    },
    'space': {
        'categories': ('Science', 'Fiction'),
        'keywords': ('space', 'cosmos', 'astronomy', 'universe', 'planet', 'stars', 'physics'),
    },
    'physics': {
        'categories': ('Science',),
        'keywords': ('physics', 'quantum', 'relativity', 'cosmos', 'universe', 'energy'),
    },
    'biology': {
        'categories': ('Science',),
        'keywords': ('biology', 'gene', 'evolution', 'life', 'dna', 'nature'),
    },
    'science': {
        'categories': ('Science',),
        'keywords': ('science', 'scientific', 'physics', 'biology', 'cosmos', 'research'),
    },
    'history': {
        'categories': ('History',),
        'keywords': ('history', 'historical', 'century', 'empire', 'war', 'civilization', 'past'),
    },
    'war': {
        'categories': ('History',),
        'keywords': ('war', 'battle', 'world', 'empire', 'revolution'),
    },
    'biography': {
        'categories': ('Biography',),
        'keywords': ('biography', 'life', 'memoir', 'portrait', 'autobiography'),
    },
    'memoir': {
        'categories': ('Biography',),
        'keywords': ('memoir', 'autobiography', 'biography', 'life', 'journey'),
    },
    'philosophy': {
        'categories': ('Philosophy',),
        'keywords': ('philosophy', 'ethics', 'stoic', 'meaning', 'reason', 'mind', 'thought'),
    },
    'stoic': {
        'categories': ('Philosophy',),
        'keywords': ('stoic', 'stoicism', 'meditations', 'virtue', 'discipline'),
    },
    'business': {
        'categories': ('Economics & Business',),
        'keywords': ('business', 'company', 'strategy', 'management', 'leadership', 'market'),
    },
    'finance': {
        'categories': ('Economics & Business',),
        'keywords': ('finance', 'money', 'wealth', 'investing', 'market', 'economics'),
    },
    'economics': {
        'categories': ('Economics & Business',),
        'keywords': ('economics', 'economy', 'market', 'money', 'wealth', 'trade'),
    },
    'mystery': {
        'categories': ('Mystery & Thriller',),
        'keywords': ('mystery', 'detective', 'murder', 'clue', 'crime', 'secret'),
    },
    'thriller': {
        'categories': ('Mystery & Thriller',),
        'keywords': ('thriller', 'suspense', 'crime', 'mystery', 'chase', 'murder'),
    },
    'detective': {
        'categories': ('Mystery & Thriller',),
        'keywords': ('detective', 'mystery', 'investigation', 'crime', 'murder'),
    },
    'crime': {
        'categories': ('Mystery & Thriller',),
        'keywords': ('crime', 'detective', 'murder', 'mystery', 'thriller'),
    },
    'fantasy': {
        'categories': ('Fiction',),
        'keywords': ('fantasy', 'magic', 'kingdom', 'quest', 'world'),
    },
    'fiction': {
        'categories': ('Fiction',),
        'keywords': ('fiction', 'story', 'character', 'tale', 'world'),
    },
}


@dataclass(frozen=True)
class ParsedSmartQuery:
    raw: str
    clean_isbn: str
    keywords: list[str]
    modifiers: list[str]
    interpreted_labels: list[str]


def get_readers_also_borrowed(book: Book, limit: int = 6) -> list[Book]:
    """
    Recommend up to `limit` books based on Issue co-occurrence (members who borrowed
    `book` also borrowed X). Falls back to same-category books when co-occurrence data
    is sparse. Uses `select_related('category')` to prevent N+1 queries.
    """
    borrower_ids = Issue.objects.filter(book=book).values('member_id')
    co_rows = list(
        Issue.objects.filter(member_id__in=borrower_ids)
        .exclude(book_id=book.pk)
        .values('book_id')
        .annotate(co_count=Count('member_id', distinct=True))
        .order_by('-co_count', 'book_id')[:limit]
    )

    recommended: list[Book] = []
    if co_rows:
        ordered_ids = [row['book_id'] for row in co_rows]
        books_by_id = Book.objects.select_related('category').in_bulk(ordered_ids)
        for book_id in ordered_ids:
            candidate = books_by_id.get(book_id)
            if candidate is not None:
                recommended.append(candidate)

    if len(recommended) < limit and book.category_id:
        exclude_ids = [book.pk, *(item.pk for item in recommended)]
        fallback = list(
            Book.objects.select_related('category')
            .filter(category_id=book.category_id)
            .exclude(pk__in=exclude_ids)
            .order_by('-created_at', 'title')[: limit - len(recommended)]
        )
        recommended.extend(fallback)

    return recommended


def parse_smart_query(query: str) -> ParsedSmartQuery:
    """Parse a natural-language catalog query into keywords, length/attribute modifiers, and labels."""
    raw = query.strip()
    clean_isbn = re.sub(r'[\s-]+', '', raw)

    normalized = raw.lower()
    for pattern, replacement in PHRASE_REPLACEMENTS:
        normalized = re.sub(pattern, replacement, normalized)

    tokens = [tok for tok in re.findall(r'[a-z0-9]+', normalized) if tok]
    modifiers: list[str] = []
    keywords: list[str] = []
    interpreted_labels: list[str] = []

    def _add_label(label: str):
        if label not in interpreted_labels:
            interpreted_labels.append(label)

    for tok in tokens:
        if tok in LENGTH_MODIFIERS:
            if tok not in modifiers:
                modifiers.append(tok)
            _add_label(LENGTH_MODIFIERS[tok][0])
            continue
        if tok in EXTRA_MODIFIERS:
            if tok not in modifiers:
                modifiers.append(tok)
            _add_label(EXTRA_MODIFIERS[tok][0])
            continue
        if tok in SMART_STOPWORDS:
            continue
        if tok not in keywords:
            keywords.append(tok)
        if tok in SYNONYM_MAP:
            for cat in SYNONYM_MAP[tok]['categories']:
                _add_label(cat)
        elif len(tok) >= 3:
            _add_label(tok.capitalize())

    # If everything was stripped as stopwords, retain original tokens so single-word searches work
    if not keywords and not modifiers and tokens:
        keywords = list(dict.fromkeys(tokens))
        for tok in keywords:
            _add_label(tok.capitalize())

    return ParsedSmartQuery(
        raw=raw,
        clean_isbn=clean_isbn,
        keywords=keywords,
        modifiers=modifiers,
        interpreted_labels=interpreted_labels[:6],
    )


def _score_book(book: Book, parsed: ParsedSmartQuery) -> tuple[int, list[str]]:
    """Compute a relevance score and explanation chips for a single Book."""
    score = 0
    chips: list[str] = []

    def _add_chip(text: str):
        if text not in chips:
            chips.append(text)

    title_l = book.title.lower()
    author_l = book.author.lower()
    category_name = book.category.name if book.category else ''
    category_l = category_name.lower()
    desc_l = (book.description or '').lower()

    content_hits = 0
    # Exact ISBN or full-phrase boosts
    if parsed.clean_isbn and len(parsed.clean_isbn) >= 5 and parsed.clean_isbn.isdigit():
        if parsed.clean_isbn in book.isbn:
            score += 90
            _add_chip('ISBN match')
            content_hits += 1

    raw_l = parsed.raw.lower()
    if len(parsed.keywords) >= 1 and raw_l in title_l:
        score += 45
        _add_chip('Title match')
        content_hits += 1
    if len(parsed.keywords) >= 1 and raw_l in author_l:
        score += 40
        _add_chip(f'Author: {book.author}')
        content_hits += 1

    for kw in parsed.keywords:
        kw_prefix = re.compile(rf'\b{re.escape(kw)}')
        kw_exact = re.compile(rf'\b{re.escape(kw)}\b')
        matched_kw = False

        if kw in title_l:
            score += 24 if kw_prefix.search(title_l) else 16
            _add_chip('Title match')
            matched_kw = True
        if kw in author_l:
            score += 20 if kw_prefix.search(author_l) else 14
            _add_chip(f'Author: {book.author}')
            matched_kw = True
        if category_l and kw in category_l:
            score += 18
            _add_chip(f'Category: {category_name}')
            matched_kw = True
        if kw_exact.search(desc_l) or (len(kw) >= 4 and kw_prefix.search(desc_l)):
            score += 12 if kw_exact.search(desc_l) else 8
            _add_chip(f'Topic: {kw}')
            matched_kw = True
        if kw.isdigit() and len(kw) >= 4 and kw in book.isbn:
            score += 30
            _add_chip('ISBN match')
            matched_kw = True

        # Synonym category & expanded keyword matches (word-boundary guarded)
        syn = SYNONYM_MAP.get(kw)
        if syn:
            if any(cat.lower() == category_l for cat in syn['categories']):
                score += 24
                _add_chip(f'Category: {category_name}')
                matched_kw = True
            for exp in syn['keywords']:
                if exp == kw:
                    continue
                exp_re = re.compile(rf'\b{re.escape(exp)}\b')
                if exp_re.search(title_l) or exp_re.search(desc_l):
                    score += 8
                    if f'Topic: {kw}' not in chips and category_name:
                        _add_chip(f'Related: {exp}')
                    matched_kw = True
                    break

        if matched_kw:
            content_hits += 1

    # When content keywords are present, require at least one content match
    if parsed.keywords and content_hits == 0:
        return 0, []

    # Modifier scoring ("short", "long", "available", "classic", "modern")
    modifier_hits = 0
    for mod in parsed.modifiers:
        if mod in LENGTH_MODIFIERS:
            label, pred = LENGTH_MODIFIERS[mod]
            if pred(book):
                score += 25
                _add_chip(label)
                modifier_hits += 1
        elif mod in EXTRA_MODIFIERS:
            label, pred = EXTRA_MODIFIERS[mod]
            if pred(book):
                score += 15
                _add_chip(label)
                modifier_hits += 1

    if not parsed.keywords and parsed.modifiers and modifier_hits == 0:
        return 0, []

    if score <= 0:
        return 0, []

    return score, chips[:4]


def smart_search_books(queryset: QuerySet[Book], query: str) -> tuple[list[Book], ParsedSmartQuery]:
    """
    Filter and rank `queryset` using natural-language keyword, synonym, and attribute scoring.
    Each matching Book receives `book.match_chips` and `book.search_score`.
    Expects `queryset` to already include `select_related('category')`.
    """
    parsed = parse_smart_query(query)
    if not parsed.raw:
        return list(queryset), parsed

    scored: list[tuple[int, Book]] = []
    for book in queryset:
        score, chips = _score_book(book, parsed)
        if score > 0:
            book.search_score = score
            book.match_chips = chips
            scored.append((score, book))

    scored.sort(
        key=lambda item: (
            -item[0],
            -(getattr(item[1], 'borrow_count', 0) or 0),
            item[1].title.lower(),
        )
    )
    return [item[1] for item in scored], parsed


def _format_passport_reader(member: AbstractBaseUser, can_see_full_names: bool) -> str:
    """Return full reader name for staff, or privacy-preserving initials like 'R.V.' for members."""
    if can_see_full_names:
        return member.get_full_name() or member.username

    first = (member.first_name or '').strip()
    last = (member.last_name or '').strip()
    if first and last:
        return f'{first[0].upper()}.{last[0].upper()}.'
    if first:
        return f'{first[0].upper()}.'

    parts = [p for p in re.split(r'[\s._-]+', (member.username or '').strip()) if p]
    if len(parts) >= 2:
        return f'{parts[0][0].upper()}.{parts[1][0].upper()}.'
    if parts:
        return f'{parts[0][0].upper()}.'
    return 'R.'


def get_book_passport(
    book: Book,
    viewer_user: AbstractBaseUser | None,
    avg_rating: float | None = None,
    review_count: int = 0,
) -> dict[str, Any]:
    """Build Book Passport statistics, auto-generated story lines, and privacy-scoped journey timeline."""
    today = timezone.localdate()
    can_see_full_names = bool(
        viewer_user
        and viewer_user.is_authenticated
        and (viewer_user.is_superuser or viewer_user.role in ('admin', 'librarian'))
    )
    issues = list(
        Issue.objects.filter(book=book)
        .select_related('member')
        .order_by('-issue_date', '-id')
    )

    total_borrowed = len(issues)
    unique_readers = len({issue.member_id for issue in issues})
    returned_issues = [issue for issue in issues if issue.return_date is not None]

    if returned_issues:
        total_kept = sum(
            max(0, (issue.return_date - issue.issue_date).days)
            for issue in returned_issues
        )
        avg_days_kept = round(total_kept / len(returned_issues), 1)
    elif issues:
        total_active_days = sum(
            max(0, (today - issue.issue_date).days) for issue in issues
        )
        avg_days_kept = round(total_active_days / len(issues), 1)
    else:
        avg_days_kept = None

    times_late = sum(
        1 for issue in returned_issues if issue.return_date > issue.due_date
    )

    start_year = book.created_at.year if book.created_at else today.year
    tagline_lines: list[str] = []
    if total_borrowed == 0:
        tagline_lines.append(
            f'Freshly stamped and awaiting its first reader since {start_year}.'
        )
    else:
        tagline_lines.append(
            f"Travelled to {unique_readers} reader{'s' if unique_readers != 1 else ''} since {start_year}"
        )
        if returned_issues and times_late == 0:
            tagline_lines.append('Never been late')
        elif times_late == 1:
            tagline_lines.append('Returned late just once')
        elif times_late > 1:
            tagline_lines.append(f'Returned late {times_late} times')

        if total_borrowed >= 5:
            tagline_lines.append('A frequent traveller')
        elif avg_rating is not None and avg_rating >= 4.2 and review_count >= 2:
            tagline_lines.append('A favourite stop for readers')
        elif avg_days_kept is not None:
            rounded_days = round(avg_days_kept)
            tagline_lines.append(
                f"Average stay: {rounded_days} day{'s' if rounded_days != 1 else ''}"
            )

    journey_entries = []
    for idx, issue in enumerate(issues):
        stamp_number = total_borrowed - idx
        if issue.return_date is not None:
            days_kept = max(0, (issue.return_date - issue.issue_date).days)
            if issue.return_date > issue.due_date:
                status_kind = 'late'
                status_label = 'Late'
            else:
                status_kind = 'on_time'
                status_label = 'On-time'
        else:
            days_kept = max(0, (today - issue.issue_date).days)
            if issue.due_date < today:
                status_kind = 'overdue'
                status_label = 'Overdue now'
            else:
                status_kind = 'active'
                status_label = 'Reading now'

        journey_entries.append({
            'stamp_number': stamp_number,
            'month_year': issue.issue_date.strftime('%b %Y'),
            'reader_label': _format_passport_reader(issue.member, can_see_full_names),
            'days_kept': days_kept,
            'status_kind': status_kind,
            'status_label': status_label,
            'is_returned': issue.return_date is not None,
        })

    return {
        'added_date': book.created_at,
        'total_borrowed': total_borrowed,
        'unique_readers': unique_readers,
        'avg_days_kept': avg_days_kept,
        'times_late': times_late,
        'avg_rating': avg_rating,
        'review_count': review_count,
        'tagline_lines': tagline_lines,
        'journey_entries': journey_entries,
        'can_see_full_names': can_see_full_names,
    }


BASIC_PROFANITY_WORDS = frozenset({
    'damn', 'hell', 'shit', 'fuck', 'fucking', 'bitch', 'bastard',
    'asshole', 'crap', 'dick', 'piss', 'slut', 'whore', 'idiot',
    'moron', 'stupid', 'dumbass',
})
_PROFANITY_RE = re.compile(
    r'\b(' + '|'.join(sorted(BASIC_PROFANITY_WORDS)) + r')\b',
    re.IGNORECASE,
)


def validate_book_note_text(raw_text: str) -> str:
    """Validate and sanitize Pass-It-On note text (1-200 chars, plain text only, basic profanity rules)."""
    sanitized = sanitize_plain_text(raw_text, allow_newlines=False)
    cleaned = ' '.join(sanitized.strip().split())
    if not cleaned:
        raise ValidationError('Please enter a short note for the next reader.')
    if len(cleaned) > 200:
        raise ValidationError('Pass-it-on notes must be 200 characters or fewer.')
    if _PROFANITY_RE.search(cleaned):
        raise ValidationError(
            'Please keep your pass-it-on note friendly and free of inappropriate language.'
        )
    return cleaned


def create_book_note(book: Book, author: AbstractBaseUser, raw_text: str) -> BookNote:
    """Validate and quietly save an anonymous Pass-It-On note without notifying anyone."""
    cleaned = validate_book_note_text(raw_text)
    return BookNote.objects.create(
        book=book,
        author=author,
        text=cleaned,
        is_hidden=False,
    )


def get_latest_reader_notes(book: Book, limit: int = 3) -> list[BookNote]:
    """Return the latest visible anonymous pass-it-on notes for a book."""
    return list(
        BookNote.objects.filter(book=book, is_hidden=False)
        .order_by('-created_at', '-id')[:limit]
    )
