from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from catalog.models import Book, Category
from circulation.models import Issue, Notification
from circulation.services import CirculationError, issue_book

User = get_user_model()


class MembershipPlansAndOnlinePayDemoTests(TestCase):
    """Tests for Basic/Premium Membership Plans, expiry enforcement, and Demo Fine Payment + PDF receipt."""

    def setUp(self):
        today = timezone.localdate()
        self.admin = User.objects.create_user(
            username='plan_admin',
            password='Password123!',
            role=User.Role.ADMIN,
        )
        self.librarian = User.objects.create_user(
            username='plan_librarian',
            password='Password123!',
            role=User.Role.LIBRARIAN,
        )
        self.basic_member = User.objects.create_user(
            username='basic_member',
            password='Password123!',
            role=User.Role.MEMBER,
            membership_plan=User.MembershipPlan.BASIC,
            membership_expires_at=today + timedelta(days=30),
        )
        self.premium_member = User.objects.create_user(
            username='premium_member',
            password='Password123!',
            role=User.Role.MEMBER,
            membership_plan=User.MembershipPlan.PREMIUM,
            membership_expires_at=today + timedelta(days=30),
        )
        self.expired_member = User.objects.create_user(
            username='expired_member',
            password='Password123!',
            role=User.Role.MEMBER,
            membership_plan=User.MembershipPlan.BASIC,
            membership_expires_at=today - timedelta(days=2),
        )
        cat = Category.objects.create(name='Literature')
        self.books = [
            Book.objects.create(
                title=f'Plan Book {i}',
                author='Author Name',
                isbn=f'97810000000{i:02d}',
                category=cat,
                total_copies=3,
                available_copies=3,
            )
            for i in range(8)
        ]

    def test_basic_vs_premium_limits_and_loan_durations(self):
        today = timezone.localdate()
        # Basic allows max 3 books, 14 days
        for i in range(3):
            iss = issue_book(self.books[i].pk, self.basic_member.pk, actor=self.librarian)
            self.assertEqual(iss.due_date, today + timedelta(days=14))

        with self.assertRaisesMessage(CirculationError, '3 active issues (Basic plan)'):
            issue_book(self.books[3].pk, self.basic_member.pk, actor=self.librarian)

        # Premium allows up to 7 books, 30 days
        for i in range(7):
            iss = issue_book(self.books[i].pk, self.premium_member.pk, actor=self.librarian)
            self.assertEqual(iss.due_date, today + timedelta(days=30))
        with self.assertRaisesMessage(CirculationError, '7 active issues (Premium plan)'):
            issue_book(self.books[7].pk, self.premium_member.pk, actor=self.librarian)
        self.assertEqual(self.premium_member.max_borrowing_limit(), 7)
        self.assertEqual(self.premium_member.loan_duration_days(), 30)

    def test_expired_membership_plan_blocked_from_issuing(self):
        with self.assertRaisesMessage(CirculationError, 'expired'):
            issue_book(self.books[0].pk, self.expired_member.pk, actor=self.librarian)

    def test_member_plan_update_is_admin_only(self):
        url = reverse('accounts:member_plan_update', args=[self.basic_member.pk])
        new_expiry = (timezone.localdate() + timedelta(days=120)).isoformat()

        self.client.force_login(self.librarian)
        self.assertEqual(
            self.client.post(
                url,
                {'membership_plan': User.MembershipPlan.PREMIUM, 'membership_expires_at': new_expiry},
            ).status_code,
            403,
        )

        self.client.force_login(self.basic_member)
        self.assertEqual(
            self.client.post(
                url,
                {'membership_plan': User.MembershipPlan.PREMIUM, 'membership_expires_at': new_expiry},
            ).status_code,
            403,
        )

        self.client.force_login(self.admin)
        resp = self.client.post(
            url,
            {'membership_plan': User.MembershipPlan.PREMIUM, 'membership_expires_at': new_expiry},
        )
        self.assertEqual(resp.status_code, 302)
        self.basic_member.refresh_from_db()
        self.assertEqual(self.basic_member.membership_plan, User.MembershipPlan.PREMIUM)

    def test_pay_fine_demo_flow_and_pdf_receipt(self):
        issue = Issue.objects.create(
            book=self.books[0],
            member=self.basic_member,
            due_date=timezone.localdate() - timedelta(days=5),
            return_date=timezone.localdate(),
            fine_amount=Decimal('10.00'),
            fine_paid=False,
        )
        pay_url = reverse('circulation:pay_fine_demo', args=[issue.pk])
        receipt_url = reverse('circulation:fine_receipt_pdf', args=[issue.pk])

        # Other members cannot view or pay someone else's fine
        self.client.force_login(self.premium_member)
        self.assertEqual(self.client.get(pay_url).status_code, 403)
        self.assertEqual(self.client.get(receipt_url).status_code, 403)

        # Owner can open Demo checkout page with UPI QR & Demo warning
        self.client.force_login(self.basic_member)
        get_resp = self.client.get(pay_url)
        self.assertEqual(get_resp.status_code, 200)
        self.assertContains(get_resp, 'DEMO MODE')
        self.assertContains(get_resp, 'data:image/png;base64,')

        # Confirm mock payment
        post_resp = self.client.post(pay_url)
        self.assertRedirects(post_resp, pay_url)
        issue.refresh_from_db()
        self.assertTrue(issue.fine_paid)
        self.assertTrue(
            Notification.objects.filter(
                member=self.basic_member,
                message__icontains='Demo online payment confirmed',
            ).exists()
        )

        # Receipt PDF downloads cleanly
        pdf_resp = self.client.get(receipt_url)
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(pdf_resp['Content-Type'], 'application/pdf')
        self.assertTrue(pdf_resp.content.startswith(b'%PDF'))
