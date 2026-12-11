import os
import random
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import ReadingGoal
from analytics.models import AuditLog
from catalog.management.seed_books_data import BOOKS_DATA
from catalog.models import Book, BookReview, Category
from circulation.models import Issue, Notification, Reservation, Wishlist
from circulation.services import calculate_fine

User = get_user_model()

CATEGORIES = [
    'Computer Science',
    'Fiction',
    'Science',
    'History',
    'Biography',
    'Philosophy',
    'Economics & Business',
    'Mystery & Thriller',
]

MEMBER_NAMES = [
    ('Aarav', 'Sharma'),
    ('Diya', 'Patel'),
    ('Liam', 'OConnor'),
    ('Sophia', 'Chen'),
    ('Noah', 'Williams'),
    ('Ananya', 'Iyer'),
    ('Ethan', 'Brooks'),
    ('Mia', 'Rodriguez'),
    ('Rohan', 'Verma'),
    ('Chloe', 'Kim'),
    ('Lucas', 'Bennett'),
    ('Zara', 'Khan'),
    ('Oliver', 'Grant'),
    ('Priya', 'Nair'),
    ('Mason', 'Clark'),
    ('Elena', 'Popov'),
    ('Kabir', 'Mehta'),
    ('Hannah', 'Lee'),
    ('Julian', 'Foster'),
    ('Nisha', 'Rao'),
]

REVIEW_COMMENTS = {
    5: [
        'An unforgettable read from start to finish. Every chapter offered something memorable and well crafted.',
        'One of the best books I have borrowed from this library. Clear, engaging, and deeply rewarding.',
        'Couldn\'t put this down over the weekend. I have already recommended it to two friends.',
        'Exceptional depth and pacing throughout. Easily worth a second read later this year.',
    ],
    4: [
        'Very solid and engaging overall, with only a few slower sections in the middle. Glad I picked it up.',
        'Learned a lot and genuinely enjoyed the author\'s voice. Well worth the loan period.',
        'Thought-provoking and clearly written. A great addition to the library collection.',
        'Strong storytelling and sharp insights kept me hooked right through the closing chapters.',
    ],
    3: [
        'Interesting core ideas, though parts of the book felt a bit repetitive. Still worth skimming through.',
        'A decent read with helpful takeaways, even if the pacing dragged slightly toward the end.',
        'Solid overview of the subject without breaking much new ground. Good for a relaxed weekend.',
    ],
    2: [
        'Had some promising moments early on, but the argument dragged and lost focus halfway through.',
        'Not quite what I expected from the synopsis. Found it a little dry to finish on time.',
    ],
    1: [
        'Struggled to connect with the writing style and ended up returning it early. Not for me.',
    ],
}

# Weighted rating pool: ~45% 5★, 30% 4★, 15% 3★, 7% 2★, 3% 1★
RATING_WEIGHTS = (
    (5, 0.45),
    (4, 0.30),
    (3, 0.15),
    (2, 0.07),
    (1, 0.03),
)


class Command(BaseCommand):
    """Re-runnable command populating categories, 104 books, 20 members, issues, and 150+ reviews."""

    help = 'Seed database with realistic books, covers, descriptions, members, issues, and reviews.'

    def handle(self, *args, **options):
        rng = random.Random(42)
        today = timezone.localdate()
        now = timezone.now()

        seeded_isbns = [row[2] for row in BOOKS_DATA]
        seeded_usernames = [f'member{idx:02d}' for idx in range(1, len(MEMBER_NAMES) + 1)]

        with transaction.atomic():
            # 0. Clear prior seeded circulation & review data so re-runs stay clean and consistent
            BookReview.objects.filter(book__isbn__in=seeded_isbns).delete()
            Reservation.objects.filter(book__isbn__in=seeded_isbns).delete()
            Wishlist.objects.filter(book__isbn__in=seeded_isbns).delete()
            Issue.objects.filter(book__isbn__in=seeded_isbns).delete()
            AuditLog.objects.filter(user__username='librarian').delete()
            Notification.objects.filter(member__username__in=seeded_usernames).delete()

            # 1. Categories (8)
            categories = {}
            for name in CATEGORIES:
                cat, _ = Category.objects.get_or_create(name=name)
                categories[name] = cat

            # 2. Librarian account
            librarian, lib_created = User.objects.get_or_create(
                username='librarian',
                defaults={
                    'first_name': 'Clara',
                    'last_name': 'Oswald',
                    'email': 'librarian@libraryhub.local',
                    'role': User.Role.LIBRARIAN,
                    'is_active_member': True,
                },
            )
            if lib_created:
                librarian.set_password(
                    os.environ.get('SEED_LIBRARIAN_PASSWORD', 'librarian123')
                )
                librarian.save()

            # 3. Books (104 realistic titles with Open Library cover_url, descriptions, year, pages, language)
            books = []
            for idx, (
                title,
                author,
                isbn,
                cat_name,
                publisher,
                pub_year,
                pages,
                language,
                description,
            ) in enumerate(BOOKS_DATA, start=1):
                copies = rng.randint(2, 5)
                cover_url = f'https://covers.openlibrary.org/b/isbn/{isbn}-L.jpg?default=false'
                # PositiveIntegerField requires >= 0; clamp BCE dates cleanly or handle BC -> historical positive if needed
                stored_year = pub_year if pub_year > 0 else None
                book, _ = Book.objects.update_or_create(
                    isbn=isbn,
                    defaults={
                        'title': title,
                        'author': author,
                        'category': categories[cat_name],
                        'publisher': publisher,
                        'publication_year': stored_year,
                        'pages': pages,
                        'language': language,
                        'cover_url': cover_url,
                        'shelf_location': f'Aisle {(idx % 8) + 1} - Shelf {chr(65 + (idx % 5))}',
                        'total_copies': copies,
                        'available_copies': copies,
                        'description': description,
                    },
                )
                books.append(book)

            # 4. Members (20)
            members = []
            for idx, (first_name, last_name) in enumerate(MEMBER_NAMES, start=1):
                username = f'member{idx:02d}'
                member, created = User.objects.get_or_create(
                    username=username,
                    defaults={
                        'first_name': first_name,
                        'last_name': last_name,
                        'email': f'{username}@libraryhub.local',
                        'phone': f'+91 98000 {10000 + idx}',
                        'role': User.Role.MEMBER,
                        'member_code': User.generate_member_code(),
                        'is_active_member': True,
                    },
                )
                if created:
                    member.set_password(
                        os.environ.get('SEED_MEMBER_PASSWORD', 'member123')
                    )
                    member.save()
                elif not member.member_code:
                    member.member_code = User.generate_member_code()
                    member.save(update_fields=['member_code'])
                members.append(member)

            # Track unique (book_id, member_id) pairs backed by real Issue records
            borrowers_by_book: dict[int, list[User]] = {}
            issue_counts_by_book: dict[int, int] = {}
            seen_pairs: set[tuple[int, int]] = set()

            def _record_pair(book_obj: Book, member_obj: User):
                issue_counts_by_book[book_obj.pk] = issue_counts_by_book.get(book_obj.pk, 0) + 1
                if (book_obj.pk, member_obj.pk) not in seen_pairs:
                    seen_pairs.add((book_obj.pk, member_obj.pk))
                    borrowers_by_book.setdefault(book_obj.pk, []).append(member_obj)

            # 5a. Give member01 10 completed on-time issues across 6 categories so all 3 badges unlock
            m1 = members[0]
            badge_books = [
                books[0], books[14], books[28], books[41], books[54],
                books[66], books[78], books[91], books[1], books[15],
            ]
            for idx, book in enumerate(badge_books):
                issue_dt = today - timedelta(days=30 + idx * 18)
                due_dt = issue_dt + timedelta(days=14)
                ret_dt = due_dt - timedelta(days=1)
                issue = Issue.objects.create(
                    book=book,
                    member=m1,
                    due_date=due_dt,
                    return_date=ret_dt,
                    fine_amount=0,
                )
                Issue.objects.filter(pk=issue.pk).update(issue_date=issue_dt)
                _record_pair(book, m1)
                AuditLog.objects.create(
                    user=librarian,
                    action=AuditLog.Action.RETURN,
                    target=f'{book.title} ({book.isbn})',
                    details=f'Returned on time by {m1.username}.',
                )

            ReadingGoal.objects.update_or_create(
                member=m1,
                year=today.year,
                defaults={'target_books': 15},
            )

            # 5b. Create active overdue + active on-time issues (keep last 10 books unborrowed for inventory report)
            borrowable_books = books[:-10]
            for idx in range(22):
                member = members[(idx % (len(members) - 1)) + 1]
                book = borrowable_books[(idx * 4) % len(borrowable_books)]
                active_for_member = Issue.objects.filter(member=member, return_date__isnull=True)
                if (
                    book.available_copies <= 0
                    or active_for_member.count() >= 3
                    or active_for_member.filter(book=book).exists()
                ):
                    continue

                is_overdue_slot = idx < 10
                days_ago = rng.randint(17, 32) if is_overdue_slot else rng.randint(1, 10)
                issue_dt = today - timedelta(days=days_ago)
                due_dt = issue_dt + timedelta(days=14)
                issue = Issue.objects.create(book=book, member=member, due_date=due_dt)
                Issue.objects.filter(pk=issue.pk).update(issue_date=issue_dt)
                book.available_copies -= 1
                book.save(update_fields=['available_copies'])

                _record_pair(book, member)

                AuditLog.objects.create(
                    user=librarian,
                    action=AuditLog.Action.ISSUE,
                    target=f'{book.title} ({book.isbn})',
                    details=(
                        f'Seeded active {"overdue " if is_overdue_slot else ""}loan for {member.username}.'
                    ),
                )

            # 5c. Historical returned issues with a natural long-tail distribution:
            # 8 popular titles borrowed 8-15 times, remaining borrowable books 1-4 times.
            popular_targets = {
                borrowable_books[0].pk: 15,
                borrowable_books[14].pk: 13,
                borrowable_books[28].pk: 12,
                borrowable_books[41].pk: 11,
                borrowable_books[54].pk: 10,
                borrowable_books[66].pk: 9,
                borrowable_books[78].pk: 8,
                borrowable_books[85].pk: 8,
            }

            hist_idx = 0
            for book in borrowable_books:
                current_count = issue_counts_by_book.get(book.pk, 0)
                if book.pk in popular_targets:
                    target_total = popular_targets[book.pk]
                else:
                    target_total = max(current_count, rng.choices([1, 2, 3, 4], weights=[35, 35, 20, 10])[0])

                needed = max(0, target_total - current_count)
                if needed == 0:
                    continue

                available_members = [m for m in members if (book.pk, m.pk) not in seen_pairs]
                rng.shuffle(available_members)
                for member in available_members[:needed]:
                    # Bias popular books toward recent months too so heatmap shows organic activity
                    days_back = rng.randint(1, 120) if (hist_idx % 3 == 0) else rng.randint(18, 330)
                    issue_dt = today - timedelta(days=days_back)
                    due_dt = issue_dt + timedelta(days=14)
                    if hist_idx % 4 == 0:
                        ret_dt = min(today, due_dt + timedelta(days=rng.randint(2, 10)))
                    else:
                        ret_dt = min(today, due_dt - timedelta(days=rng.randint(0, 4)))
                    fine = calculate_fine(due_dt, ret_dt)
                    issue = Issue.objects.create(
                        book=book,
                        member=member,
                        due_date=due_dt,
                        return_date=ret_dt,
                        fine_amount=fine,
                        fine_paid=(fine > 0 and hist_idx % 2 == 0),
                    )
                    Issue.objects.filter(pk=issue.pk).update(issue_date=issue_dt)
                    _record_pair(book, member)
                    hist_idx += 1

            # 6. Realistic reviews: every book with issues gets 1 to 4 reviews,
            # strictly from members who borrowed it (~45% 5★, 30% 4★, 15% 3★, 7% 2★, 3% 1★).
            selected_review_pairs: list[tuple[Book, User]] = []
            for book in borrowable_books:
                book_borrowers = list(borrowers_by_book.get(book.pk, []))
                if not book_borrowers:
                    continue
                rng.shuffle(book_borrowers)
                review_count = min(len(book_borrowers), rng.randint(1, 4))
                for member in book_borrowers[:review_count]:
                    selected_review_pairs.append((book, member))

            total_reviews = len(selected_review_pairs)
            rating_pool: list[int] = []
            for stars, share in RATING_WEIGHTS[:-1]:
                rating_pool.extend([stars] * round(total_reviews * share))
            while len(rating_pool) < total_reviews:
                rating_pool.append(RATING_WEIGHTS[-1][0])
            rating_pool = rating_pool[:total_reviews]
            rng.shuffle(rating_pool)

            for (book, member), rating in zip(selected_review_pairs, rating_pool, strict=True):
                comment = rng.choice(REVIEW_COMMENTS[rating])
                review = BookReview.objects.create(
                    book=book,
                    member=member,
                    rating=rating,
                    comment=comment,
                )
                review_dt = now - timedelta(days=rng.randint(1, 240), hours=rng.randint(0, 23))
                BookReview.objects.filter(pk=review.pk).update(
                    created_at=review_dt,
                    updated_at=review_dt,
                )

            Wishlist.objects.get_or_create(book=books[2], member=m1)
            Notification.objects.create(
                member=m1,
                message='Welcome to LibraryHub! Check out your reading goal and badges.',
            )

        self.stdout.write(
            self.style.SUCCESS(
                f'Seed complete: {Category.objects.count()} categories, '
                f'{Book.objects.count()} books, '
                f'{User.objects.filter(role=User.Role.MEMBER).count()} members, '
                f'{Issue.objects.count()} issues, '
                f'{BookReview.objects.count()} reviews.'
            )
        )
