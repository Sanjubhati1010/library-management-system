from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from analytics.models import AuditLog
from catalog.models import Book, Category

from . import room_services, services
from .models import (
    BlindDatePick,
    Issue,
    Notification,
    Reservation,
    Room,
    RoomBooking,
    TimeCapsule,
    Wishlist,
)
from .room_services import RoomBookingError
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

    def test_lost_and_damaged_workflow_and_report_page(self):
        librarian = User.objects.create_user(
            username='lost_lib',
            password='Password123!',
            role=User.Role.LIBRARIAN,
        )
        self.book.total_copies = 2
        self.book.available_copies = 2
        self.book.save(update_fields=['total_copies', 'available_copies'])

        issue_lost = services.issue_book(self.book.pk, self.member1.pk)
        self.client.force_login(librarian)

        # Mark first issue as Lost via view -> total_copies decreases 2->1, available stays 1
        lost_resp = self.client.post(
            reverse('circulation:report_lost_damaged', args=[issue_lost.pk]),
            {
                'condition_status': Issue.ConditionStatus.LOST,
                'replacement_cost': '450.00',
                'notes': 'Left on train.',
            },
            follow=True,
        )
        self.assertEqual(lost_resp.status_code, 200)
        issue_lost.refresh_from_db()
        self.book.refresh_from_db()
        self.assertEqual(issue_lost.condition_status, Issue.ConditionStatus.LOST)
        self.assertEqual(issue_lost.fine_amount, Decimal('450.00'))
        self.assertFalse(issue_lost.fine_paid)
        self.assertIsNotNone(issue_lost.return_date)
        self.assertEqual(self.book.total_copies, 1)
        self.assertEqual(self.book.available_copies, 1)
        self.assertTrue(
            AuditLog.objects.filter(action=AuditLog.Action.BOOK_LOST).exists()
        )

        # Mark second issue as Damaged without reducing stock -> available_copies restored
        issue_damaged = services.issue_book(self.book.pk, self.member2.pk)
        services.report_lost_or_damaged(
            issue_id=issue_damaged.pk,
            condition_status=Issue.ConditionStatus.DAMAGED,
            cost=Decimal('120.00'),
            notes='Torn dust jacket.',
            reduce_copies=False,
            actor=librarian,
        )
        issue_damaged.refresh_from_db()
        self.book.refresh_from_db()
        self.assertEqual(issue_damaged.condition_status, Issue.ConditionStatus.DAMAGED)
        self.assertEqual(issue_damaged.fine_amount, Decimal('120.00'))
        self.assertEqual(self.book.total_copies, 1)
        self.assertEqual(self.book.available_copies, 1)
        self.assertTrue(
            AuditLog.objects.filter(action=AuditLog.Action.BOOK_DAMAGED).exists()
        )

        # Lost & Damaged report page accessible to staff and blocked for members
        report = self.client.get(reverse('analytics:lost_damaged_report'))
        self.assertEqual(report.status_code, 200)
        self.assertContains(report, 'Left on train.')
        self.assertContains(report, 'Torn dust jacket.')

        self.client.force_login(self.member1)
        self.assertEqual(
            self.client.get(reverse('analytics:lost_damaged_report')).status_code,
            403,
        )

    def test_send_due_reminders_command_emails_and_notifies(self):
        today = timezone.localdate()
        self.member1.email = 'm1@example.com'
        self.member1.save(update_fields=['email'])
        self.member2.email = 'm2@example.com'
        self.member2.save(update_fields=['email'])
        self.member3.email = 'm3@example.com'
        self.member3.save(update_fields=['email'])

        b2 = Book.objects.create(
            title='Due Soon Book',
            author='Author Two',
            isbn='9780000008802',
            total_copies=2,
            available_copies=2,
        )
        b3 = Book.objects.create(
            title='Not Due Yet Book',
            author='Author Three',
            isbn='9780000008803',
            total_copies=2,
            available_copies=2,
        )

        issue_today = services.issue_book(self.book.pk, self.member1.pk)
        issue_today.due_date = today
        issue_today.save(update_fields=['due_date'])

        issue_two_days = services.issue_book(b2.pk, self.member2.pk)
        issue_two_days.due_date = today + timedelta(days=2)
        issue_two_days.save(update_fields=['due_date'])

        issue_later = services.issue_book(b3.pk, self.member3.pk)
        issue_later.due_date = today + timedelta(days=5)
        issue_later.save(update_fields=['due_date'])

        mail.outbox.clear()
        out = StringIO()
        call_command('send_due_reminders', stdout=out)

        self.assertEqual(len(mail.outbox), 2)
        recipients = {m.to[0] for m in mail.outbox}
        self.assertEqual(recipients, {'m1@example.com', 'm2@example.com'})
        self.assertTrue(mail.outbox[0].alternatives)
        self.assertIn('LibraryHub', mail.outbox[0].alternatives[0][0])

        self.assertTrue(Notification.objects.filter(member=self.member1).exists())
        self.assertTrue(Notification.objects.filter(member=self.member2).exists())
        self.assertFalse(Notification.objects.filter(member=self.member3).exists())

        # Re-running on same day avoids duplicate notifications
        call_command('send_due_reminders', stdout=out)
        self.assertEqual(Notification.objects.filter(member=self.member1).count(), 1)

    def test_scanner_ui_present_on_issue_and_return_pages(self):
        librarian = User.objects.create_user(
            username='scan_lib',
            password='Password123!',
            role=User.Role.LIBRARIAN,
        )
        self.client.force_login(librarian)

        issue_page = self.client.get(reverse('circulation:issue_book'))
        self.assertEqual(issue_page.status_code, 200)
        self.assertContains(issue_page, 'id="openScannerBtn"')
        self.assertContains(issue_page, 'id="qrScannerModal"')
        self.assertContains(issue_page, 'html5-qrcode')

        return_page = self.client.get(reverse('circulation:return_book'))
        self.assertEqual(return_page.status_code, 200)
        self.assertContains(return_page, 'id="openReturnScannerBtn"')
        self.assertContains(return_page, 'id="qrScannerModal"')
        self.assertContains(return_page, 'html5-qrcode')

    def test_study_room_booking_max_duration_no_overlap_and_admin_management(self):
        # Members cannot access admin room management
        self.client.force_login(self.member1)
        self.assertEqual(self.client.get(reverse('circulation:room_manage')).status_code, 403)

        # Admin creates a study room
        admin_user = User.objects.create_user(
            username='room_admin',
            password='Password123!',
            role=User.Role.ADMIN,
        )
        self.client.force_login(admin_user)
        create_resp = self.client.post(
            reverse('circulation:room_manage'),
            {
                'name': 'Quiet Pod A',
                'capacity': 4,
                'location': '2nd Floor East',
                'amenities': 'Whiteboard, Power',
                'is_active': True,
            },
            follow=True,
        )
        self.assertEqual(create_resp.status_code, 200)
        room = Room.objects.get(name='Quiet Pod A')

        # Member views weekly availability grid
        self.client.force_login(self.member1)
        schedule_page = self.client.get(reverse('circulation:room_schedule'))
        self.assertEqual(schedule_page.status_code, 200)
        self.assertContains(schedule_page, 'Quiet Pod A')
        self.assertContains(schedule_page, 'Weekly Availability Grid')

        booking_date = timezone.localdate() + timedelta(days=1)

        # Over 2 hours is rejected
        too_long = self.client.post(
            reverse('circulation:room_schedule'),
            {
                'room': room.pk,
                'date': booking_date.isoformat(),
                'start_time': '09:00',
                'end_time': '12:00',
                'purpose': '3h test',
            },
            follow=True,
        )
        self.assertContains(too_long, 'Maximum duration is 2 hours')
        self.assertEqual(RoomBooking.objects.count(), 0)

        # Valid 2-hour booking succeeds
        ok_book = self.client.post(
            reverse('circulation:room_schedule'),
            {
                'room': room.pk,
                'date': booking_date.isoformat(),
                'start_time': '10:00',
                'end_time': '12:00',
                'purpose': 'Algorithms study',
            },
            follow=True,
        )
        self.assertEqual(ok_book.status_code, 200)
        booking = RoomBooking.objects.get(room=room, member=self.member1)

        # Member 2 cannot double-book an overlapping slot (11:00-12:30)
        self.client.force_login(self.member2)
        overlap_resp = self.client.post(
            reverse('circulation:room_schedule'),
            {
                'room': room.pk,
                'date': booking_date.isoformat(),
                'start_time': '11:00',
                'end_time': '12:30',
                'purpose': 'Overlap test',
            },
            follow=True,
        )
        self.assertContains(overlap_resp, 'already booked')
        self.assertEqual(RoomBooking.objects.filter(status=RoomBooking.Status.CONFIRMED).count(), 1)

        # Adjacent slot (12:00-13:00) succeeds without overlap
        adj_resp = self.client.post(
            reverse('circulation:room_schedule'),
            {
                'room': room.pk,
                'date': booking_date.isoformat(),
                'start_time': '12:00',
                'end_time': '13:00',
                'purpose': 'Adjacent study',
            },
            follow=True,
        )
        self.assertEqual(adj_resp.status_code, 200)
        self.assertEqual(RoomBooking.objects.filter(status=RoomBooking.Status.CONFIRMED).count(), 2)

        # Member 2 cannot cancel Member 1's booking
        bad_cancel = self.client.post(
            reverse('circulation:room_booking_cancel', args=[booking.pk]),
            follow=True,
        )
        self.assertContains(bad_cancel, 'only cancel your own')
        booking.refresh_from_db()
        self.assertEqual(booking.status, RoomBooking.Status.CONFIRMED)

        # Member 1 cancels their own booking
        self.client.force_login(self.member1)
        ok_cancel = self.client.post(
            reverse('circulation:room_booking_cancel', args=[booking.pk]),
            follow=True,
        )
        self.assertEqual(ok_cancel.status_code, 200)
        booking.refresh_from_db()
        self.assertEqual(booking.status, RoomBooking.Status.CANCELLED)

    def test_blind_date_draw_privacy_confirm_issue_reveal_return_and_rating(self):
        cozy_cat = Category.objects.create(name='Cozy Mystery')
        already_read = self.book
        already_read.category = cozy_cat
        already_read.save(update_fields=['category'])

        # Member1 already borrowed `already_read` previously -> must never be picked
        prior_issue = services.issue_book(already_read.pk, self.member1.pk)
        services.return_book(prior_issue.pk)

        mystery_book = Book.objects.create(
            title='The Thursday Tea Secret',
            author='Agatha Mockingbird',
            isbn='9780143129999',
            category=cozy_cat,
            pages=285,
            description='A warm village tale of friendship, fireside clues, and gentle autumn puzzles.',
            total_copies=2,
            available_copies=2,
        )

        # Member draws a Blind Date pick in Cozy Mystery / cozy mood
        self.client.force_login(self.member1)
        draw_resp = self.client.post(
            reverse('circulation:blind_date'),
            {'genre': str(cozy_cat.pk), 'mood': BlindDatePick.Mood.COZY},
            follow=True,
        )
        self.assertEqual(draw_resp.status_code, 200)

        pick = BlindDatePick.objects.get(member=self.member1)
        self.assertEqual(pick.book_id, mystery_book.pk)
        self.assertEqual(pick.status, BlindDatePick.Status.SUGGESTED)
        self.assertFalse(pick.is_revealed)
        self.assertEqual(len(pick.hint_list), 3)

        # Wrapped state hides title & author completely and shows brown paper wrapper + hints + page range
        self.assertContains(draw_resp, 'lms-brown-paper')
        self.assertContains(draw_resp, '200-300 pages')
        for hint in pick.hint_list:
            self.assertContains(draw_resp, hint)
        self.assertNotContains(draw_resp, mystery_book.title)
        self.assertNotContains(draw_resp, mystery_book.author)

        # Member confirms -> moves to PENDING_PICKUP
        confirm_resp = self.client.post(
            reverse('circulation:blind_date_confirm', args=[pick.pk]),
            follow=True,
        )
        self.assertEqual(confirm_resp.status_code, 200)
        pick.refresh_from_db()
        self.assertEqual(pick.status, BlindDatePick.Status.PENDING_PICKUP)
        self.assertNotContains(confirm_resp, mystery_book.title)

        # Librarian sees the Blind Date request on Issue Book page and issues it
        librarian = User.objects.create_user(
            username='bd_librarian',
            password='Password123!',
            role=User.Role.LIBRARIAN,
        )
        self.client.force_login(librarian)
        issue_desk = self.client.get(reverse('circulation:issue_book'))
        self.assertContains(issue_desk, 'Blind Date')
        self.assertContains(issue_desk, self.member1.username)

        issue_resp = self.client.post(
            reverse('circulation:issue_book'),
            {'member': self.member1.pk, 'book': mystery_book.pk},
            follow=True,
        )
        self.assertEqual(issue_resp.status_code, 200)
        pick.refresh_from_db()
        self.assertEqual(pick.status, BlindDatePick.Status.ISSUED)
        self.assertIsNotNone(pick.issue_id)
        self.assertFalse(pick.is_revealed)

        # Member now sees Reveal button, STILL wrapped until clicked
        self.client.force_login(self.member1)
        pre_reveal = self.client.get(reverse('circulation:blind_date'))
        self.assertContains(pre_reveal, 'id="revealBlindDateBtn"')
        self.assertNotContains(pre_reveal, mystery_book.title)

        # Member clicks Reveal -> unwrap animation + title/author shown
        reveal_resp = self.client.post(
            reverse('circulation:blind_date_reveal', args=[pick.pk]),
            follow=True,
        )
        self.assertEqual(reveal_resp.status_code, 200)
        pick.refresh_from_db()
        self.assertTrue(pick.is_revealed)
        self.assertContains(reveal_resp, 'lms-unwrap-reveal')
        self.assertContains(reveal_resp, mystery_book.title)
        self.assertContains(reveal_resp, mystery_book.author)

        # Return the book -> Blind Date asks "Did the surprise work?" and stores 1-5 rating
        services.return_book(pick.issue_id)
        pick.refresh_from_db()
        self.assertEqual(pick.status, BlindDatePick.Status.RETURNED)

        after_return = self.client.get(reverse('circulation:blind_date'))
        self.assertContains(after_return, 'Did the surprise work?')

        rate_resp = self.client.post(
            reverse('circulation:blind_date_rate', args=[pick.pk]),
            {'surprise_rating': '5'},
            follow=True,
        )
        self.assertEqual(rate_resp.status_code, 200)
        pick.refresh_from_db()
        self.assertEqual(pick.surprise_rating, 5)
        self.assertContains(rate_resp, '5/5')

    def test_time_capsule_return_capture_sealed_opened_states_and_deliver_command(self):
        librarian = User.objects.create_user(
            username='cap_librarian',
            password='Password123!',
            role=User.Role.LIBRARIAN,
        )
        self.member1.email = 'future@example.com'
        self.member1.save(update_fields=['email'])

        active_issue = services.issue_book(self.book.pk, self.member1.pk)

        # Librarian returns book with optional Time Capsule message
        self.client.force_login(librarian)
        secret_note = 'Remember the quiet wonder of this closing chapter.'
        ret_resp = self.client.post(
            reverse('circulation:return_book'),
            {
                'issue_id': active_issue.pk,
                'time_capsule_message': secret_note,
            },
            follow=True,
        )
        self.assertEqual(ret_resp.status_code, 200)
        capsule = TimeCapsule.objects.get(member=self.member1, book=self.book)
        self.assertFalse(capsule.delivered)
        self.assertGreater(capsule.deliver_on, timezone.localdate() + timedelta(days=170))

        # My Capsules page shows Sealed state and keeps message hidden until delivered
        self.client.force_login(self.member1)
        sealed_page = self.client.get(reverse('circulation:my_capsules'))
        self.assertEqual(sealed_page.status_code, 200)
        self.assertContains(sealed_page, 'Sealed Capsules')
        self.assertContains(sealed_page, self.book.title)
        self.assertNotContains(sealed_page, secret_note)

        # Running deliver_capsules early leaves future capsule sealed
        mail.outbox.clear()
        Notification.objects.all().delete()
        call_command('deliver_capsules', stdout=StringIO())
        capsule.refresh_from_db()
        self.assertFalse(capsule.delivered)
        self.assertEqual(Notification.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

        # Simulate 6 months elapsed (deliver_on = today) -> command delivers notification & email
        TimeCapsule.objects.filter(pk=capsule.pk).update(deliver_on=timezone.localdate())
        call_command('deliver_capsules', stdout=StringIO())
        capsule.refresh_from_db()
        self.assertTrue(capsule.delivered)
        self.assertIsNotNone(capsule.delivered_at)

        note = Notification.objects.get(member=self.member1)
        self.assertIn(f'You wrote this after finishing "{self.book.title}"', note.message)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['future@example.com'])
        self.assertIn(secret_note, mail.outbox[0].body)

        # My Capsules page now displays it under Opened Capsules with full message
        opened_page = self.client.get(reverse('circulation:my_capsules'))
        self.assertContains(opened_page, 'Opened Capsules')
        self.assertContains(opened_page, secret_note)

        # Re-running deliver_capsules does not duplicate delivery
        call_command('deliver_capsules', stdout=StringIO())
        self.assertEqual(Notification.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)

    def test_motion_system_stamp_slips_blind_date_tear_and_runtime(self):
        librarian = User.objects.create_user(
            username='motion_lib',
            password='Password123!',
            role=User.Role.LIBRARIAN,
        )
        # Issue renders ISSUED thump stamp slip + motion.js
        self.client.force_login(librarian)
        issue_resp = self.client.post(
            reverse('circulation:issue_book'),
            {'member': self.member1.pk, 'book': self.book.pk},
            follow=True,
        )
        self.assertEqual(issue_resp.status_code, 200)
        self.assertContains(issue_resp, 'lms-stamp-thump')
        self.assertContains(issue_resp, 'ISSUED')
        self.assertContains(issue_resp, 'js/motion.js')

        issue = Issue.objects.get(member=self.member1, book=self.book, return_date__isnull=True)

        # Member reserves out-of-stock book -> RESERVED #1 stamp slip
        self.client.force_login(self.member2)
        res_resp = self.client.post(
            reverse('circulation:reserve_book', args=[self.book.pk]),
            follow=True,
        )
        self.assertEqual(res_resp.status_code, 200)
        self.assertContains(res_resp, 'lms-stamp-thump')
        self.assertContains(res_resp, 'RESERVED #1')

        # Late return -> RETURNED stamp slip + Mark Paid -> PAID stamp slip
        self.client.force_login(librarian)
        late_return_date = (issue.due_date + timedelta(days=3)).isoformat()
        ret_resp = self.client.post(
            reverse('circulation:return_book'),
            {'issue_id': issue.pk, 'return_date': late_return_date},
            follow=True,
        )
        self.assertContains(ret_resp, 'RETURNED')
        self.assertContains(ret_resp, 'lms-stamp-thump')

        pay_resp = self.client.post(
            reverse('circulation:mark_fine_paid', args=[issue.pk]),
            follow=True,
        )
        self.assertContains(pay_resp, 'PAID')
        self.assertContains(pay_resp, 'lms-stamp-thump')

        # Member dashboard includes GPU goal bar + countup attributes
        self.client.force_login(self.member1)
        dash_resp = self.client.get(reverse('accounts:member_dashboard'))
        self.assertContains(dash_resp, 'lms-goal-progress-fill')
        self.assertContains(dash_resp, 'data-countup=')

        # Blind Date view renders without template errors & wires tear script
        bd_resp = self.client.get(reverse('circulation:blind_date'))
        self.assertEqual(bd_resp.status_code, 200)
        self.assertContains(bd_resp, 'lmsPaperPreTear')

