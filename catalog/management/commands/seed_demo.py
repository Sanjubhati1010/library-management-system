import io
import os
from datetime import time, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import BaseCommand, call_command
from django.db import transaction
from django.utils import timezone

from accounts.models import ReadingGoal
from analytics.models import AuditLog, CommunityGoal
from catalog.management.commands.seed_data import BOOKS_DATA
from catalog.models import Book, BookDonation, BookNote, BookRequest, BookReview
from circulation.models import (
    BlindDatePick,
    Issue,
    Notification,
    Reservation,
    Room,
    RoomBooking,
    TimeCapsule,
    Wishlist,
)
from config.cache_utils import invalidate_library_caches

User = get_user_model()


class Command(BaseCommand):
    help = 'Reset and populate complete realistic demo data for every LibraryHub feature.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--if-empty',
            action='store_true',
            help='Seed only when the catalog has no books yet (safe for repeated post-deploy runs).',
        )

    def handle(self, *args, **options):
        if options.get('if_empty') and Book.objects.exists():
            self.stdout.write('Catalog already populated; skipping seed_demo (--if-empty).')
            return

        today = timezone.localdate()
        now = timezone.now()
        seeded_isbns = [row[2] for row in BOOKS_DATA]

        with transaction.atomic():
            # 1. Clean slate for circulation, engagement, and analytics demo tables
            AuditLog.objects.all().delete()
            Notification.objects.all().delete()
            BlindDatePick.objects.all().delete()
            TimeCapsule.objects.all().delete()
            RoomBooking.objects.all().delete()
            Room.objects.all().delete()
            Reservation.objects.all().delete()
            Wishlist.objects.all().delete()
            BookNote.objects.all().delete()
            BookRequest.objects.all().delete()
            BookDonation.objects.all().delete()
            BookReview.objects.all().delete()
            Issue.objects.all().delete()
            ReadingGoal.objects.all().delete()
            CommunityGoal.objects.filter(year=today.year, month=today.month).delete()

            # Remove any stray bulk-imported / test books outside core seeded catalog
            Book.objects.exclude(isbn__in=seeded_isbns).delete()

            # 2. Ensure a ready-to-use Admin account exists
            admin_user, admin_created = User.objects.get_or_create(
                username='admin',
                defaults={
                    'first_name': 'Sanjay',
                    'last_name': 'Bhati',
                    'email': 'admin@libraryhub.local',
                    'role': User.Role.ADMIN,
                    'is_staff': True,
                    'is_superuser': True,
                    'is_active_member': True,
                },
            )
            if admin_created:
                admin_user.set_password(
                    os.environ.get('SEED_ADMIN_PASSWORD', 'admin123')
                )
                admin_user.save()

            # 3. Run base seed_data cleanly (8 categories, 104 books, librarian, 20 members, issues, reviews)
            call_command('seed_data', stdout=io.StringIO())

            admin_user.refresh_from_db()
            librarian = User.objects.filter(username='librarian').first()
            members = list(
                User.objects.filter(role=User.Role.MEMBER).order_by('username')
            )
            books = list(Book.objects.select_related('category').order_by('id'))

            if not members or len(books) < 20:
                self.stdout.write(self.style.WARNING('Base seed did not produce enough data.'))
                return

            # 4. Configure Membership Plans (Basic & Premium + 1 expired) & Reading Twin opt-ins
            nicknames = [
                'MidnightArchivist',
                'InkAndPaper',
                'VelvetSpine',
                'PageWanderer',
                'MarginNotes',
                'BrassLamp',
            ]
            for idx, m in enumerate(members):
                update_fields = ['membership_plan', 'membership_expires_at']
                if idx == len(members) - 1:
                    m.membership_plan = User.MembershipPlan.BASIC
                    m.membership_expires_at = today - timedelta(days=10)
                elif idx in (0, 1, 2, 4, 6, 8):
                    m.membership_plan = User.MembershipPlan.PREMIUM
                    m.membership_expires_at = today + timedelta(days=180)
                else:
                    m.membership_plan = User.MembershipPlan.BASIC
                    m.membership_expires_at = today + timedelta(days=90)

                if idx < len(nicknames):
                    m.reading_twin_opt_in = True
                    m.reading_twin_nickname = nicknames[idx]
                    update_fields.extend(['reading_twin_opt_in', 'reading_twin_nickname'])

                m.save(update_fields=update_fields)

            m1 = members[0]
            m2 = members[1]
            m3 = members[2]

            # Ensure member02 has first name "Riya" for clear demo activity feed & leaderboards
            if not m2.first_name:
                m2.first_name = 'Riya'
                m2.last_name = 'Verma'
                m2.save(update_fields=['first_name', 'last_name'])

            # Give m2 overlapping returned issues so Reading Twin shows strong matches with m1
            for shared_book in books[:6]:
                if not Issue.objects.filter(book=shared_book, member=m2).exists():
                    issue_dt = today - timedelta(days=28)
                    due_dt = issue_dt + timedelta(days=30)
                    ret_dt = due_dt - timedelta(days=4)
                    iss = Issue.objects.create(
                        book=shared_book,
                        member=m2,
                        due_date=due_dt,
                        return_date=ret_dt,
                        fine_amount=Decimal('0.00'),
                    )
                    Issue.objects.filter(pk=iss.pk).update(issue_date=issue_dt)

            # Give m1 an active loan + an unpaid overdue fine for Pay Fine Demo & Year in Review
            if not Issue.objects.filter(member=m1, return_date__isnull=True).exists():
                active_book = next((b for b in books if b.available_copies > 0), books[2])
                act_iss = Issue.objects.create(
                    book=active_book,
                    member=m1,
                    due_date=today + timedelta(days=11),
                )
                Issue.objects.filter(pk=act_iss.pk).update(issue_date=today - timedelta(days=3))
                if active_book.available_copies > 0:
                    active_book.available_copies -= 1
                    active_book.save(update_fields=['available_copies'])

            unpaid_book = books[16]
            unpaid_issue = Issue.objects.create(
                book=unpaid_book,
                member=m1,
                due_date=today - timedelta(days=9),
                return_date=today - timedelta(days=1),
                fine_amount=Decimal('24.00'),
                fine_paid=False,
            )
            Issue.objects.filter(pk=unpaid_issue.pk).update(issue_date=today - timedelta(days=23))

            # 5. Zero-copy book + waiting/notified Reservations so reservation queue demos
            hold_book = books[3]
            if hold_book.available_copies > 0:
                hold_book.available_copies = 0
                hold_book.save(update_fields=['available_copies'])
                Issue.objects.create(
                    book=hold_book,
                    member=members[4],
                    due_date=today + timedelta(days=7),
                )
            Reservation.objects.create(
                book=hold_book,
                member=m2,
                status=Reservation.Status.NOTIFIED,
                notified_at=now - timedelta(hours=3),
                expires_at=now + timedelta(hours=45),
            )
            Reservation.objects.create(
                book=hold_book,
                member=m3,
                status=Reservation.Status.WAITING,
            )
            Wishlist.objects.get_or_create(book=hold_book, member=m1)

            # 6. Pass-It-On Notes
            sample_notes = [
                (books[0], m1, 'Loved the clarity in chapter 4 — worth reading with a pencil nearby.'),
                (books[0], m2, 'Keep an eye on the opening analogy, it ties the whole book together.'),
                (books[14], m1, 'A quiet masterpiece. Finished it on a rainy Sunday afternoon.'),
                (books[28], m3, 'Take your time with the middle chapters; the ending pays it all off.'),
            ]
            for b, author_u, text in sample_notes:
                BookNote.objects.create(book=b, author=author_u, text=text)

            # 7. Blind Date With a Book picks
            bd_book1 = books[18]
            bd_book2 = books[22]
            BlindDatePick.objects.create(
                member=m1,
                book=bd_book1,
                genre=bd_book1.category,
                mood=BlindDatePick.Mood.THOUGHTFUL,
                hint_words='Archive, Memory, Transformation',
                page_range='240-360 pages',
                status=BlindDatePick.Status.PENDING_PICKUP,
                is_revealed=False,
            )
            BlindDatePick.objects.create(
                member=m2,
                book=bd_book2,
                genre=bd_book2.category,
                mood=BlindDatePick.Mood.COZY,
                hint_words='Letters, Harbor, Friendship',
                page_range='180-280 pages',
                status=BlindDatePick.Status.RETURNED,
                is_revealed=True,
                surprise_rating=5,
            )

            # 8. Time Capsules (1 sealed, 1 delivered)
            TimeCapsule.objects.create(
                member=m1,
                book=books[0],
                message='Future me: remember how excited you were to refactor everything after reading this!',
                deliver_on=today + timedelta(days=150),
                delivered=False,
            )
            TimeCapsule.objects.create(
                member=m1,
                book=books[14],
                message='Six months later — did you end up recommending this novel to your book club?',
                deliver_on=today - timedelta(days=2),
                delivered=True,
                delivered_at=now - timedelta(days=2),
            )

            # 9. Book Requests & Donations
            BookRequest.objects.create(
                member=m1,
                title='Designing Data-Intensive Applications',
                author='Martin Kleppmann',
                reason='Essential systems reference for senior CS readers.',
                status=BookRequest.Status.PENDING,
            )
            BookRequest.objects.create(
                member=m2,
                title='The Secret History',
                author='Donna Tartt',
                reason='Frequently requested by campus reading group.',
                status=BookRequest.Status.APPROVED,
                admin_note='Ordered 3 hardcover copies for Aisle 2.',
            )
            BookDonation.objects.create(
                member=m1,
                title='Structure and Interpretation of Computer Programs',
                author='Harold Abelson',
                isbn='9780262510875',
                condition=BookDonation.Condition.NEW,
                notes='Clean paperback edition from personal shelf.',
                status=BookDonation.Status.APPROVED,
                points_awarded=50,
                reviewed_by=admin_user,
                reviewed_at=now - timedelta(days=5),
            )
            BookDonation.objects.create(
                member=m2,
                title='The Left Hand of Darkness',
                author='Ursula K. Le Guin',
                condition=BookDonation.Condition.GOOD,
                status=BookDonation.Status.APPROVED,
                points_awarded=35,
                reviewed_by=admin_user,
                reviewed_at=now - timedelta(days=2),
            )
            BookDonation.objects.create(
                member=m3,
                title='Thinking, Fast and Slow',
                author='Daniel Kahneman',
                condition=BookDonation.Condition.GOOD,
                status=BookDonation.Status.PENDING,
            )

            # 10. Study Rooms & Bookings
            room1 = Room.objects.create(
                name='Quiet Archive Bay 1',
                capacity=4,
                location='Floor 1 · East Wing',
                amenities='Power outlets, Reading lamps, Whiteboard',
                is_active=True,
            )
            room2 = Room.objects.create(
                name='Collaboration Pod A',
                capacity=8,
                location='Floor 2 · North Mezzanine',
                amenities='Display screen, Conference table, Acoustic panels',
                is_active=True,
            )
            Room.objects.create(
                name='Rare Books Reading Desk',
                capacity=2,
                location='Floor 2 · Vault Alcove',
                amenities='Cradle stands, Soft lighting',
                is_active=True,
            )
            RoomBooking.objects.create(
                room=room1,
                member=m1,
                date=today + timedelta(days=1),
                start_time=time(10, 0),
                end_time=time(12, 0),
                purpose='Thesis research & literature review',
                status=RoomBooking.Status.CONFIRMED,
            )
            RoomBooking.objects.create(
                room=room2,
                member=m2,
                date=today + timedelta(days=1),
                start_time=time(14, 0),
                end_time=time(15, 30),
                purpose='Book club discussion prep',
                status=RoomBooking.Status.CONFIRMED,
            )

            # 11. Community Reading Goal
            CommunityGoal.objects.create(
                year=today.year,
                month=today.month,
                target_books=250,
                updated_by=admin_user,
            )

            # 12. Fresh Live Activity Feed entries with natural relative timestamps
            recent_events = [
                (AuditLog.Action.ISSUE, books[0], f'Issued to {m2.username} (due {today + timedelta(days=30):%Y-%m-%d}).', 4),
                (AuditLog.Action.RETURN, books[14], f'Returned by {m1.username} on {today:%Y-%m-%d}; fine Rs 0.00.', 11),
                (AuditLog.Action.RENEW, books[28], f'Extended due date to {today + timedelta(days=21):%Y-%m-%d}.', 23),
                (AuditLog.Action.ISSUE, books[5], f'Issued to {m3.username} (due {today + timedelta(days=30):%Y-%m-%d}).', 39),
                (AuditLog.Action.DONATION_APPROVED, books[12], f'Approved donation from {m1.username} (+50 pts).', 68),
                (AuditLog.Action.RETURN, books[20], f'Returned by {m2.username} on {today:%Y-%m-%d}; fine Rs 0.00.', 105),
                (AuditLog.Action.FINE_WAIVE, unpaid_book, f'Waived courtesy fine for {m3.username}.', 160),
                (AuditLog.Action.ISSUE, books[8], f'Issued to {m1.username} (due {today + timedelta(days=30):%Y-%m-%d}).', 220),
            ]
            for action, bk, details, mins_ago in recent_events:
                entry = AuditLog.objects.create(
                    user=librarian or admin_user,
                    action=action,
                    target=f'{bk.title} ({bk.isbn})',
                    details=details,
                )
                AuditLog.objects.filter(pk=entry.pk).update(
                    timestamp=now - timedelta(minutes=mins_ago)
                )

            Notification.objects.create(
                member=m1,
                message='Welcome to LibraryHub Demo Mode! Explore Year in Review, Study Rooms, and Demo Fine Checkout.',
                link='/accounts/year-in-review/',
            )

        invalidate_library_caches()
        self.stdout.write(
            self.style.SUCCESS(
                f'Demo mode ready: {Book.objects.count()} books, '
                f'{User.objects.filter(role=User.Role.MEMBER).count()} members (Basic & Premium), '
                f'{Issue.objects.count()} issues, {BookReview.objects.count()} reviews, '
                f'{Room.objects.count()} study rooms, {BookDonation.objects.count()} donations.'
            )
        )
