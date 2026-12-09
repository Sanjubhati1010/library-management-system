from datetime import timedelta
from io import BytesIO, StringIO

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from catalog.models import Book, Category
from circulation.models import Issue, Notification, Reservation

from .models import AuditLog

User = get_user_model()


class AnalyticsTests(TestCase):
    """Test analytics dashboards, Chart.js JSON endpoints, alerts, audit logs, and CSV reports."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username='ana_admin',
            password='Password123!',
            role=User.Role.ADMIN,
        )
        self.librarian = User.objects.create_user(
            username='ana_lib',
            password='Password123!',
            role=User.Role.LIBRARIAN,
        )
        self.member = User.objects.create_user(
            username='ana_member',
            password='Password123!',
            first_name='Sam',
            last_name='Reader',
            role=User.Role.MEMBER,
            member_code='LIB-2026-0301',
            is_active_member=True,
        )
        self.cat_tech = Category.objects.create(name='Technology')
        self.cat_fiction = Category.objects.create(name='Fiction')

        self.borrowed_book = Book.objects.create(
            title='Python Tricks',
            author='Dan Bader',
            isbn='9781775093305',
            category=self.cat_tech,
            total_copies=2,
            available_copies=2,
        )
        self.never_borrowed_book = Book.objects.create(
            title='Unborrowed Tome',
            author='Quiet Author',
            isbn='9780000000777',
            category=self.cat_fiction,
            total_copies=1,
            available_copies=1,
        )

    def test_staff_dashboards_and_chart_json_endpoints(self):
        self.client.force_login(self.librarian)

        # Issue and create one overdue item
        self.client.post(
            reverse('circulation:issue_book'),
            {'member': self.member.pk, 'book': self.borrowed_book.pk},
        )
        issue = Issue.objects.get(book=self.borrowed_book, member=self.member)
        issue.due_date = timezone.localdate() - timedelta(days=4)
        issue.save(update_fields=['due_date'])

        dash_resp = self.client.get(reverse('accounts:librarian_dashboard'))
        self.assertEqual(dash_resp.status_code, 200)
        self.assertContains(dash_resp, 'issuesPerMonthChart')
        self.assertContains(dash_resp, 'topCategoriesChart')
        self.assertContains(dash_resp, 'mostBorrowedChart')
        self.assertContains(dash_resp, 'Issue Activity Heatmap')
        self.assertContains(dash_resp, 'Send reminder')
        self.assertEqual(dash_resp.context['total_books'], 2)
        self.assertEqual(dash_resp.context['total_members'], 1)
        self.assertEqual(dash_resp.context['currently_issued'], 1)
        self.assertEqual(dash_resp.context['overdue_count'], 1)

        monthly = self.client.get(reverse('analytics:api_issues_per_month')).json()
        self.assertEqual(len(monthly['labels']), 12)
        self.assertEqual(len(monthly['data']), 12)
        self.assertEqual(monthly['data'][-1], 1)

        cats = self.client.get(reverse('analytics:api_top_categories')).json()
        self.assertEqual(cats['labels'], ['Technology'])
        self.assertEqual(cats['data'], [1])

        top_books = self.client.get(reverse('analytics:api_most_borrowed')).json()
        self.assertEqual(top_books['labels'], ['Python Tricks'])
        self.assertEqual(top_books['data'], [1])

        # Send overdue reminder creates notification
        remind_resp = self.client.post(
            reverse('analytics:send_overdue_reminder', args=[issue.pk]),
            follow=True,
        )
        self.assertEqual(remind_resp.status_code, 200)
        self.assertTrue(
            Notification.objects.filter(
                member=self.member,
                message__icontains='Overdue reminder',
            ).exists()
        )

        # Member blocked from analytics endpoints
        self.client.force_login(self.member)
        self.assertEqual(
            self.client.get(reverse('analytics:api_issues_per_month')).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse('analytics:reports')).status_code,
            403,
        )

    def test_audit_log_records_all_five_actions_and_is_admin_only(self):
        self.client.force_login(self.librarian)

        # 1. Issue
        self.client.post(
            reverse('circulation:issue_book'),
            {'member': self.member.pk, 'book': self.borrowed_book.pk},
        )
        issue = Issue.objects.get(book=self.borrowed_book, member=self.member)

        # 2. Renew
        self.client.post(reverse('circulation:renew_issue', args=[issue.pk]))

        # Backdate due date so return incurs a fine we can waive
        issue.due_date = timezone.localdate() - timedelta(days=5)
        issue.save(update_fields=['due_date'])

        # 3. Return
        self.client.post(
            reverse('circulation:return_book'),
            {'issue_id': issue.pk, 'return_date': timezone.localdate().isoformat()},
        )

        # Librarian cannot view audit logs (admin only)
        self.assertEqual(
            self.client.get(reverse('analytics:audit_logs')).status_code,
            403,
        )

        # 4. Fine waive & 5. Book delete as Admin
        self.client.force_login(self.admin)
        self.client.post(reverse('circulation:waive_fine', args=[issue.pk]))
        self.client.post(reverse('catalog:book_delete', args=[self.never_borrowed_book.pk]))

        recorded_actions = set(AuditLog.objects.values_list('action', flat=True))
        self.assertEqual(
            recorded_actions,
            {
                AuditLog.Action.ISSUE,
                AuditLog.Action.RENEW,
                AuditLog.Action.RETURN,
                AuditLog.Action.FINE_WAIVE,
                AuditLog.Action.BOOK_DELETE,
            },
        )

        audit_resp = self.client.get(
            reverse('analytics:audit_logs'),
            {'action': AuditLog.Action.BOOK_DELETE},
        )
        self.assertEqual(audit_resp.status_code, 200)
        self.assertContains(audit_resp, 'Unborrowed Tome')

    def test_csv_reports_include_overdue_history_and_unborrowed_inventory(self):
        self.client.force_login(self.librarian)

        self.client.post(
            reverse('circulation:issue_book'),
            {'member': self.member.pk, 'book': self.borrowed_book.pk},
        )
        issue = Issue.objects.get(book=self.borrowed_book, member=self.member)
        issue.due_date = timezone.localdate() - timedelta(days=3)
        issue.save(update_fields=['due_date'])

        reports_page = self.client.get(reverse('analytics:reports'))
        self.assertEqual(reports_page.status_code, 200)

        overdue_csv = self.client.get(reverse('analytics:export_overdue_csv'))
        self.assertEqual(overdue_csv['Content-Type'], 'text/csv')
        self.assertIn('Python Tricks', overdue_csv.content.decode('utf-8'))

        history_csv = self.client.get(
            reverse('analytics:export_member_history_csv'),
            {'member_id': self.member.pk},
        )
        self.assertEqual(history_csv['Content-Type'], 'text/csv')
        self.assertIn('LIB-2026-0301', history_csv.content.decode('utf-8'))

        inventory_csv = self.client.get(reverse('analytics:export_inventory_csv'))
        self.assertEqual(inventory_csv['Content-Type'], 'text/csv')
        inv_text = inventory_csv.content.decode('utf-8')
        self.assertIn('Python Tricks', inv_text)
        self.assertIn('Unborrowed Tome', inv_text)
        self.assertIn('9780000000777,Fiction,,1,1,0', inv_text)

    def test_member_dashboard_shows_current_books_due_dates_history_and_fines(self):
        self.client.force_login(self.librarian)
        # Active overdue issue
        self.client.post(
            reverse('circulation:issue_book'),
            {'member': self.member.pk, 'book': self.borrowed_book.pk},
        )
        active_issue = Issue.objects.get(book=self.borrowed_book, member=self.member)
        active_issue.due_date = timezone.localdate() - timedelta(days=2)
        active_issue.save(update_fields=['due_date'])

        # Returned historical issue
        self.client.post(
            reverse('circulation:issue_book'),
            {'member': self.member.pk, 'book': self.never_borrowed_book.pk},
        )
        past_issue = Issue.objects.get(book=self.never_borrowed_book, member=self.member)
        self.client.post(
            reverse('circulation:return_book'),
            {'issue_id': past_issue.pk, 'return_date': timezone.localdate().isoformat()},
        )

        self.client.force_login(self.member)
        dash = self.client.get(reverse('accounts:member_dashboard'))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, 'My Current Books')
        self.assertContains(dash, 'Python Tricks')
        self.assertContains(dash, 'Reading History')
        self.assertContains(dash, 'Unborrowed Tome')
        self.assertContains(dash, 'Rs 4.00')

    def test_leaderboards_and_inventory_health(self):
        today = timezone.localdate()
        m2 = User.objects.create_user(
            username='leader_two',
            first_name='Maya',
            last_name='Lin',
            password='Password123!',
            role=User.Role.MEMBER,
            member_code='LIB-2026-0302',
        )
        stale_book = Book.objects.create(
            title='Forgotten Folio',
            author='Archivist',
            isbn='9780000000888',
            category=self.cat_tech,
            total_copies=3,
            available_copies=3,
        )
        low_book = Book.objects.create(
            title='Scarce Manual',
            author='Engineer',
            isbn='9780000000889',
            category=self.cat_tech,
            total_copies=2,
            available_copies=1,
        )

        # Punctual returns this month for m2 (2 on-time) vs self.member (1 on-time)
        for idx, bk in enumerate((self.borrowed_book, low_book)):
            Issue.objects.create(
                book=bk,
                member=m2,
                due_date=today + timedelta(days=5),
                return_date=today,
            )
        Issue.objects.create(
            book=self.borrowed_book,
            member=self.member,
            due_date=today + timedelta(days=5),
            return_date=today,
        )
        # Historical issue on stale_book older than 180 days (not in current month)
        old_date = today - timedelta(days=220)
        stale_issue = Issue.objects.create(
            book=stale_book,
            member=self.member,
            due_date=old_date + timedelta(days=14),
            return_date=old_date + timedelta(days=10),
        )
        Issue.objects.filter(pk=stale_issue.pk).update(issue_date=old_date)

        # Leaderboards render on both member and admin dashboards
        self.client.force_login(self.member)
        m_dash = self.client.get(reverse('accounts:member_dashboard'))
        self.assertEqual(m_dash.status_code, 200)
        self.assertContains(m_dash, 'Most Punctual Readers This Month')
        self.assertContains(m_dash, 'Top Readers')
        self.assertContains(m_dash, 'Maya Lin')

        # Inventory health is admin-only
        self.assertEqual(self.client.get(reverse('analytics:inventory_health')).status_code, 403)
        self.client.force_login(self.librarian)
        self.assertEqual(self.client.get(reverse('analytics:inventory_health')).status_code, 403)

        self.client.force_login(self.admin)
        a_dash = self.client.get(reverse('accounts:admin_dashboard'))
        self.assertContains(a_dash, 'Most Punctual Readers This Month')
        self.assertContains(a_dash, 'Top Readers')

        health = self.client.get(reverse('analytics:inventory_health'))
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.context['never_borrowed_count'], 1)
        self.assertEqual(health.context['stale_books_count'], 1)
        self.assertEqual(health.context['low_availability_count'], 2)
        self.assertContains(health, 'Unborrowed Tome')
        self.assertContains(health, 'Forgotten Folio')
        self.assertContains(health, 'Scarce Manual')

    def test_excel_and_pdf_exports_and_weekly_summary(self):
        self.admin.email = 'admin@example.com'
        self.admin.save(update_fields=['email'])

        self.client.force_login(self.librarian)
        self.client.post(
            reverse('circulation:issue_book'),
            {'member': self.member.pk, 'book': self.borrowed_book.pk},
        )
        issue = Issue.objects.get(book=self.borrowed_book, member=self.member)
        issue.due_date = timezone.localdate() - timedelta(days=3)
        issue.save(update_fields=['due_date'])

        for url_name in (
            'analytics:export_overdue_csv',
            'analytics:export_member_history_csv',
            'analytics:export_inventory_csv',
        ):
            xl_resp = self.client.get(reverse(url_name), {'format': 'excel'})
            self.assertEqual(xl_resp.status_code, 200)
            self.assertEqual(
                xl_resp['Content-Type'],
                'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            )
            wb = load_workbook(BytesIO(xl_resp.content))
            self.assertGreaterEqual(wb.active.max_row, 2)

            pdf_resp = self.client.get(reverse(url_name), {'format': 'pdf'})
            self.assertEqual(pdf_resp.status_code, 200)
            self.assertEqual(pdf_resp['Content-Type'], 'application/pdf')
            self.assertTrue(pdf_resp.content.startswith(b'%PDF-'))

        # Weekly summary emails admins with issued/returned/overdue & unpaid fine metrics
        mail.outbox.clear()
        out = StringIO()
        call_command('send_weekly_summary', stdout=out)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['admin@example.com'])
        self.assertIn('Weekly Circulation Summary', mail.outbox[0].body)
        self.assertIn('Currently Overdue: 1', mail.outbox[0].body)
        self.assertTrue(mail.outbox[0].alternatives)

    def test_demand_prediction_rising_categories_and_suggested_purchases(self):
        today = timezone.localdate()
        m2 = User.objects.create_user(
            username='demand_m2',
            password='Password123!',
            role=User.Role.MEMBER,
        )
        m3 = User.objects.create_user(
            username='demand_m3',
            password='Password123!',
            role=User.Role.MEMBER,
        )
        # cat_tech: 1 issue 40 days ago (prev 30d), 3 issues in last 5 days -> +200.0% growth
        prev_dt = today - timedelta(days=40)
        old_i = Issue.objects.create(
            book=self.borrowed_book,
            member=self.member,
            due_date=prev_dt + timedelta(days=14),
            return_date=prev_dt + timedelta(days=5),
        )
        Issue.objects.filter(pk=old_i.pk).update(issue_date=prev_dt)

        for idx, u in enumerate((self.member, m2, m3)):
            cur_i = Issue.objects.create(
                book=self.borrowed_book,
                member=u,
                due_date=today + timedelta(days=14),
            )
            Issue.objects.filter(pk=cur_i.pk).update(issue_date=today - timedelta(days=idx + 1))

        # High-demand out-of-stock book with waiting reservation
        oos_book = Book.objects.create(
            title='Waitlisted Classic',
            author='Popular Author',
            isbn='9780000000999',
            category=self.cat_fiction,
            total_copies=1,
            available_copies=0,
        )
        Reservation.objects.create(
            book=oos_book,
            member=self.member,
            status=Reservation.Status.WAITING,
        )

        # Member blocked from staff rising-categories API
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(reverse('analytics:api_rising_categories')).status_code, 403)

        # Admin sees rising categories growth % and suggested purchases
        self.client.force_login(self.admin)
        rising_resp = self.client.get(reverse('analytics:api_rising_categories'))
        self.assertEqual(rising_resp.status_code, 200)
        payload = rising_resp.json()
        self.assertIn('Technology', payload['labels'])
        tech_idx = payload['labels'].index('Technology')
        self.assertEqual(payload['recent'][tech_idx], 3)
        self.assertEqual(payload['previous'][tech_idx], 1)
        self.assertEqual(payload['growth'][tech_idx], 200.0)

        admin_dash = self.client.get(reverse('accounts:admin_dashboard'))
        self.assertEqual(admin_dash.status_code, 200)
        self.assertContains(admin_dash, 'Rising Categories')
        self.assertContains(admin_dash, 'Suggested Purchases')
        self.assertContains(admin_dash, '+200.0%')
        self.assertContains(admin_dash, 'Waitlisted Classic')
