from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from catalog.models import Book

from . import services
from .models import Issue, Notification, Reservation, Wishlist
from .services import CirculationError, calculate_fine

User = get_user_model()


class CirculationServiceAndViewTests(TestCase):
    """Unit and view tests for issuing, returning, fines, renewals, and permissions."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username='circ_admin',
            password='Password123!',
            role=User.Role.ADMIN,
        )
        self.librarian = User.objects.create_user(
            username='circ_lib',
            password='Password123!',
            role=User.Role.LIBRARIAN,
        )
        self.member = User.objects.create_user(
            username='circ_member',
            password='Password123!',
            first_name='Jane',
            last_name='Doe',
            role=User.Role.MEMBER,
            member_code='LIB-2026-0101',
            is_active_member=True,
        )
        self.other_member = User.objects.create_user(
            username='circ_member2',
            password='Password123!',
            role=User.Role.MEMBER,
            member_code='LIB-2026-0102',
            is_active_member=True,
        )
        self.book1 = Book.objects.create(
            title='Clean Architecture',
            author='Robert C. Martin',
            isbn='9780134494166',
            total_copies=2,
            available_copies=2,
        )
        self.book2 = Book.objects.create(
            title='Refactoring',
            author='Martin Fowler',
            isbn='9780134757599',
            total_copies=1,
            available_copies=1,
        )
        self.book3 = Book.objects.create(
            title='Design Patterns',
            author='Gamma et al.',
            isbn='9780201633610',
            total_copies=1,
            available_copies=1,
        )
        self.book4 = Book.objects.create(
            title='Pragmatic Programmer',
            author='Hunt & Thomas',
            isbn='9780135957059',
            total_copies=1,
            available_copies=1,
        )
        self.empty_book = Book.objects.create(
            title='Out of Stock Book',
            author='Anon',
            isbn='9780000000999',
            total_copies=1,
            available_copies=0,
        )

    def test_issue_with_zero_copies_raises_error(self):
        with self.assertRaises(CirculationError):
            services.issue_book(self.empty_book.pk, self.member.pk)
        self.empty_book.refresh_from_db()
        self.assertEqual(self.empty_book.available_copies, 0)

    def test_borrowing_limit_reached_and_duplicate_book_blocked(self):
        services.issue_book(self.book1.pk, self.member.pk)

        # Cannot hold two active copies of the same book
        with self.assertRaises(CirculationError):
            services.issue_book(self.book1.pk, self.member.pk)

        services.issue_book(self.book2.pk, self.member.pk)
        services.issue_book(self.book3.pk, self.member.pk)

        # 4th active issue is blocked (max 3)
        with self.assertRaises(CirculationError):
            services.issue_book(self.book4.pk, self.member.pk)

        self.assertEqual(
            Issue.objects.filter(member=self.member, return_date__isnull=True).count(),
            3,
        )

    def test_returning_twice_raises_error_and_preserves_stock(self):
        issue = services.issue_book(self.book1.pk, self.member.pk)
        self.book1.refresh_from_db()
        self.assertEqual(self.book1.available_copies, 1)
        self.assertEqual(issue.due_date, timezone.localdate() + timedelta(days=14))

        returned = services.return_book(issue.pk)
        self.book1.refresh_from_db()
        self.assertEqual(self.book1.available_copies, 2)
        self.assertEqual(returned.fine_amount, Decimal('0.00'))

        with self.assertRaises(CirculationError):
            services.return_book(issue.pk)

        self.book1.refresh_from_db()
        self.assertEqual(self.book1.available_copies, 2)

    def test_calculate_fine_for_0_5_10_and_100_days_late(self):
        due = timezone.localdate()
        self.assertEqual(calculate_fine(due, due), Decimal('0.00'))
        self.assertEqual(calculate_fine(due, due + timedelta(days=5)), Decimal('10.00'))
        self.assertEqual(calculate_fine(due, due + timedelta(days=10)), Decimal('29.00'))
        self.assertEqual(calculate_fine(due, due + timedelta(days=100)), Decimal('200.00'))

    def test_renew_once_and_block_reserved_book(self):
        issue1 = services.issue_book(self.book1.pk, self.member.pk)
        original_due = issue1.due_date

        renewed = services.renew_issue(issue1.pk)
        self.assertEqual(renewed.due_date, original_due + timedelta(days=7))
        self.assertTrue(renewed.renewed)

        # Second renewal blocked
        with self.assertRaises(CirculationError):
            services.renew_issue(issue1.pk)

        # Renewing a reserved book blocked
        issue2 = services.issue_book(self.book2.pk, self.member.pk)
        Reservation.objects.create(
            book=self.book2,
            member=self.other_member,
            status=Reservation.Status.WAITING,
        )
        with self.assertRaises(CirculationError):
            services.renew_issue(issue2.pk)

    def test_fine_payment_and_admin_waive(self):
        issue = services.issue_book(self.book1.pk, self.member.pk)
        # Backdate due_date by 5 days to produce Rs 10 fine on return
        issue.due_date = timezone.localdate() - timedelta(days=5)
        issue.save(update_fields=['due_date'])

        returned = services.return_book(issue.pk)
        self.assertEqual(returned.fine_amount, Decimal('10.00'))
        self.assertFalse(returned.fine_paid)

        # Librarian cannot waive fine
        with self.assertRaises(PermissionDenied):
            services.waive_fine(returned.pk, self.librarian)

        # Admin can waive fine
        waived = services.waive_fine(returned.pk, self.admin)
        self.assertTrue(waived.fine_waived)
        self.assertTrue(waived.fine_paid)

        # Another issue paid normally
        issue2 = services.issue_book(self.book2.pk, self.other_member.pk)
        issue2.due_date = timezone.localdate() - timedelta(days=10)
        issue2.save(update_fields=['due_date'])
        returned2 = services.return_book(issue2.pk)
        self.assertEqual(returned2.fine_amount, Decimal('29.00'))
        paid = services.mark_fine_paid(returned2.pk)
        self.assertTrue(paid.fine_paid)
        self.assertFalse(paid.fine_waived)

    def test_circulation_views_and_permissions(self):
        # Member cannot access staff circulation views
        self.client.force_login(self.member)
        for url_name in (
            'circulation:issue_book',
            'circulation:return_book',
            'circulation:active_issues',
            'circulation:overdue_issues',
            'circulation:issue_history',
        ):
            self.assertEqual(self.client.get(reverse(url_name)).status_code, 403, url_name)

        # Librarian can issue, view active/overdue/history, and return
        self.client.force_login(self.librarian)
        issue_resp = self.client.post(
            reverse('circulation:issue_book'),
            {'member': self.member.pk, 'book': self.book1.pk},
            follow=True,
        )
        self.assertRedirects(issue_resp, reverse('circulation:active_issues'))

        issue = Issue.objects.get(book=self.book1, member=self.member)
        issue.due_date = timezone.localdate() - timedelta(days=3)
        issue.save(update_fields=['due_date'])

        overdue_resp = self.client.get(reverse('circulation:overdue_issues'))
        self.assertEqual(overdue_resp.status_code, 200)
        self.assertContains(overdue_resp, 'table-danger')
        self.assertContains(overdue_resp, self.book1.title)

        return_resp = self.client.post(
            reverse('circulation:return_book'),
            {'issue_id': issue.pk, 'return_date': timezone.localdate().isoformat()},
            follow=True,
        )
        self.assertEqual(return_resp.status_code, 200)
        self.assertContains(return_resp, 'Rs 6.00')

        history_resp = self.client.get(
            reverse('circulation:issue_history'),
            {'status': 'returned', 'fine_status': 'unpaid'},
        )
        self.assertEqual(history_resp.status_code, 200)
        self.assertContains(history_resp, 'Mark Paid')
        self.assertNotContains(history_resp, 'waive-fine')

        self.client.force_login(self.admin)
        admin_history = self.client.get(
            reverse('circulation:issue_history'),
            {'status': 'returned', 'fine_status': 'unpaid'},
        )
        self.assertContains(admin_history, 'waive-fine')


class ReservationNotificationWishlistFlowTests(TestCase):
    """Test full 3-member reservation queue, 48h expiry command, notifications, and wishlist."""

    def setUp(self):
        self.member1 = User.objects.create_user(
            username='res_m1',
            password='Password123!',
            role=User.Role.MEMBER,
            member_code='LIB-2026-0201',
            is_active_member=True,
        )
        self.member2 = User.objects.create_user(
            username='res_m2',
            password='Password123!',
            role=User.Role.MEMBER,
            member_code='LIB-2026-0202',
            is_active_member=True,
        )
        self.member3 = User.objects.create_user(
            username='res_m3',
            password='Password123!',
            role=User.Role.MEMBER,
            member_code='LIB-2026-0203',
            is_active_member=True,
        )
        self.book = Book.objects.create(
            title='Designing Data-Intensive Applications',
            author='Martin Kleppmann',
            isbn='9781449373320',
            total_copies=1,
            available_copies=1,
        )

    def test_full_flow_with_three_members_and_one_book(self):
        # Cannot reserve while book is available
        with self.assertRaises(CirculationError):
            services.reserve_book(self.book.pk, self.member2.pk)

        # Member 1 borrows the single copy (available_copies becomes 0)
        issue1 = services.issue_book(self.book.pk, self.member1.pk)
        self.book.refresh_from_db()
        self.assertEqual(self.book.available_copies, 0)

        # Member 1 cannot reserve a book they already hold
        with self.assertRaises(CirculationError):
            services.reserve_book(self.book.pk, self.member1.pk)

        # Member 2 reserves via web view -> #1 in queue
        self.client.force_login(self.member2)
        resp2 = self.client.post(
            reverse('circulation:reserve_book', args=[self.book.pk]),
            follow=True,
        )
        self.assertContains(resp2, 'You are #1 in the queue')
        res2 = Reservation.objects.get(book=self.book, member=self.member2)
        self.assertEqual(res2.status, Reservation.Status.WAITING)
        self.assertEqual(res2.queue_position, 1)

        # Member 2 cannot reserve the same book twice
        with self.assertRaises(CirculationError):
            services.reserve_book(self.book.pk, self.member2.pk)

        # Member 3 reserves via web view -> #2 in queue
        self.client.force_login(self.member3)
        resp3 = self.client.post(
            reverse('circulation:reserve_book', args=[self.book.pk]),
            follow=True,
        )
        self.assertContains(resp3, 'You are #2 in the queue')
        my_res_page = self.client.get(reverse('circulation:my_reservations'))
        self.assertContains(my_res_page, 'You are #2 in the queue')

        # Member 1 returns the book -> Member 2 becomes 'notified' and receives notification
        services.return_book(issue1.pk)
        self.book.refresh_from_db()
        self.assertEqual(self.book.available_copies, 1)
        res2.refresh_from_db()
        self.assertEqual(res2.status, Reservation.Status.NOTIFIED)
        self.assertIsNotNone(res2.expires_at)

        m2_notes = Notification.objects.filter(member=self.member2, is_read=False)
        self.assertEqual(m2_notes.count(), 1)
        self.assertIn(self.book.title, m2_notes.first().message)

        # Member 3 cannot steal the book while Member 2's hold is active
        with self.assertRaises(CirculationError):
            services.issue_book(self.book.pk, self.member3.pk)

        # Simulate 48+ hours passing without pickup -> expire_reservations command
        res2.expires_at = timezone.now() - timedelta(hours=1)
        res2.save(update_fields=['expires_at'])
        out = StringIO()
        call_command('expire_reservations', stdout=out)
        self.assertIn('Expired 1 reservation(s); notified 1 next member(s).', out.getvalue())

        res2.refresh_from_db()
        res3 = Reservation.objects.get(book=self.book, member=self.member3)
        self.assertEqual(res2.status, Reservation.Status.CANCELLED)
        self.assertEqual(res3.status, Reservation.Status.NOTIFIED)
        self.assertTrue(
            Notification.objects.filter(
                member=self.member3,
                is_read=False,
                message__icontains='available for pickup',
            ).exists()
        )

        # Member 3 picks up / borrows the book -> reservation fulfilled
        services.issue_book(self.book.pk, self.member3.pk)
        res3.refresh_from_db()
        self.book.refresh_from_db()
        self.assertEqual(res3.status, Reservation.Status.FULFILLED)
        self.assertEqual(self.book.available_copies, 0)

    def test_cancel_reservation_advances_queue_when_notified(self):
        issue1 = services.issue_book(self.book.pk, self.member1.pk)
        res2 = services.reserve_book(self.book.pk, self.member2.pk)
        res3 = services.reserve_book(self.book.pk, self.member3.pk)
        services.return_book(issue1.pk)

        self.client.force_login(self.member2)
        cancel_resp = self.client.post(
            reverse('circulation:cancel_reservation', args=[res2.pk]),
            follow=True,
        )
        self.assertEqual(cancel_resp.status_code, 200)

        res2.refresh_from_db()
        res3.refresh_from_db()
        self.assertEqual(res2.status, Reservation.Status.CANCELLED)
        self.assertEqual(res3.status, Reservation.Status.NOTIFIED)

    def test_wishlist_notification_and_navbar_bell_read_actions(self):
        issue1 = services.issue_book(self.book.pk, self.member1.pk)

        # Member 2 saves the unavailable book to their wishlist
        self.client.force_login(self.member2)
        toggle_resp = self.client.post(
            reverse('circulation:toggle_wishlist', args=[self.book.pk]),
            follow=True,
        )
        self.assertEqual(toggle_resp.status_code, 200)
        self.assertTrue(Wishlist.objects.filter(book=self.book, member=self.member2).exists())

        wishlist_page = self.client.get(reverse('circulation:wishlist'))
        self.assertContains(wishlist_page, self.book.title)

        # Book is returned -> Member 2 gets notified because it was wishlisted
        services.return_book(issue1.pk)
        note = Notification.objects.get(member=self.member2, is_read=False)
        self.assertIn('wishlist', note.message.lower())

        # Unread count appears in navbar bell
        dash = self.client.get(reverse('accounts:member_dashboard'))
        self.assertContains(dash, 'notificationBellBtn')
        self.assertEqual(dash.context['unread_notifications_count'], 1)

        # Mark single notification read
        read_resp = self.client.get(
            reverse('circulation:notification_read', args=[note.pk]),
            follow=True,
        )
        self.assertEqual(read_resp.status_code, 200)
        note.refresh_from_db()
        self.assertTrue(note.is_read)

        # Create another notification and test "Mark all read"
        Notification.objects.create(member=self.member2, message='Test unread note')
        mark_all_resp = self.client.post(
            reverse('circulation:notifications_mark_all_read'),
            follow=True,
        )
        self.assertEqual(mark_all_resp.status_code, 200)
        self.assertEqual(
            Notification.objects.filter(member=self.member2, is_read=False).count(),
            0,
        )

