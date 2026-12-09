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

WEIGHTED_RATINGS = [1, 2, 3, 3, 4, 4, 4, 5, 5, 5, 5]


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
                librarian.set_password('librarian123')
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
                    member.set_password('member123')
                    member.save()
                elif not member.member_code:
                    member.member_code = User.generate_member_code()
                    member.save(update_fields=['member_code'])
                members.append(member)

            # Track unique (book_id, member_id) pairs backed by real Issue records
            issued_pairs: list[tuple[Book, User, object]] = []
            seen_pairs: set[tuple[int, int]] = set()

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
                if (book.pk, m1.pk) not in seen_pairs:
                    seen_pairs.add((book.pk, m1.pk))
                    issued_pairs.append((book, m1, ret_dt))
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

            # 5b. Create ~200 more realistic issues (keep last 10 books unborrowed for inventory report)
            borrowable_books = books[:-10]
            # First create 10 active overdue issues + 12 active on-time issues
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

                if (book.pk, member.pk) not in seen_pairs:
                    seen_pairs.add((book.pk, member.pk))
                    issued_pairs.append((book, member, issue_dt))

                AuditLog.objects.create(
                    user=librarian,
                    action=AuditLog.Action.ISSUE,
                    target=f'{book.title} ({book.isbn})',
                    details=(
                        f'Seeded active {"overdue " if is_overdue_slot else ""}loan for {member.username}.'
                    ),
                )

            # 5c. Create 185 historical returned issues (spread across 11 months) so we have 180+ distinct borrower pairs
            candidate_pairs = [
                (b, m)
                for b in borrowable_books
                for m in members
                if (b.pk, m.pk) not in seen_pairs
            ]
            rng.shuffle(candidate_pairs)

            for idx, (book, member) in enumerate(candidate_pairs[:185]):
                issue_dt = today - timedelta(days=rng.randint(18, 330))
                due_dt = issue_dt + timedelta(days=14)
                if idx % 3 == 0:
                    ret_dt = min(today, due_dt + timedelta(days=rng.randint(2, 12)))
                else:
                    ret_dt = min(today, due_dt - timedelta(days=rng.randint(0, 4)))
                fine = calculate_fine(due_dt, ret_dt)
                issue = Issue.objects.create(
                    book=book,
                    member=member,
                    due_date=due_dt,
                    return_date=ret_dt,
                    fine_amount=fine,
                    fine_paid=(fine > 0 and idx % 2 == 0),
                )
                Issue.objects.filter(pk=issue.pk).update(issue_date=issue_dt)
                seen_pairs.add((book.pk, member.pk))
                issued_pairs.append((book, member, ret_dt))

            # 6. Create 165 realistic reviews strictly from members who actually borrowed each book
            rng.shuffle(issued_pairs)
            target_review_count = min(168, len(issued_pairs))
            for idx, (book, member, ref_date) in enumerate(issued_pairs[:target_review_count]):
                rating = rng.choice(WEIGHTED_RATINGS)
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
