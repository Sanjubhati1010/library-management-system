from django.core.management.base import BaseCommand

from catalog.ai_services import BookAIError, get_or_generate_book_insight, is_book_ai_enabled
from catalog.models import Book, BookInsight


class Command(BaseCommand):
    """Prefill cached AI BookInsight summaries, audiences, and discussion questions."""

    help = 'Generate and cache AI summaries, target audience notes, and 3 pre-reading questions per book.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--limit',
            type=int,
            default=0,
            help='Optional maximum number of books to process in this run.',
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Regenerate insights even for books that already have a cached insight.',
        )

    def handle(self, *args, **options):
        if not is_book_ai_enabled():
            self.stderr.write(
                self.style.WARNING(
                    'ANTHROPIC_API_KEY is not configured in .env; skipping insight generation.'
                )
            )
            return

        limit = options.get('limit') or 0
        force = bool(options.get('force'))

        books_qs = Book.objects.select_related('category').order_by('pk')
        existing_ids = set(BookInsight.objects.values_list('book_id', flat=True))
        if not force:
            books_qs = books_qs.exclude(pk__in=existing_ids)

        if limit > 0:
            books_qs = books_qs[:limit]

        generated = 0
        failed = 0
        skipped = len(existing_ids) if not force else 0

        for book in books_qs:
            try:
                get_or_generate_book_insight(book, force_refresh=force)
                generated += 1
            except BookAIError as exc:
                failed += 1
                self.stderr.write(
                    self.style.WARNING(f'Failed for "{book.title}": {exc}')
                )

        self.stdout.write(
            self.style.SUCCESS(
                f'Book insights complete: {generated} generated, {skipped} already cached, {failed} failed.'
            )
        )
