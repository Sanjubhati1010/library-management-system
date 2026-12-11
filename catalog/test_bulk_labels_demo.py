from io import BytesIO, StringIO

import dj_database_url
import openpyxl
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from catalog.models import Book, BookReview, Category
from circulation.models import Issue, Room

User = get_user_model()


class BulkImportAndBarcodeLabelsTests(TestCase):
    """Tests for Bulk CSV/Excel Import, Sample Templates, Barcode PDF Labels, and seed_demo."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username='imp_admin',
            password='Password123!',
            role=User.Role.ADMIN,
        )
        self.librarian = User.objects.create_user(
            username='imp_librarian',
            password='Password123!',
            role=User.Role.LIBRARIAN,
        )
        self.member = User.objects.create_user(
            username='imp_member',
            password='Password123!',
            role=User.Role.MEMBER,
        )
        self.cat = Category.objects.create(name='Computer Science')
        self.book = Book.objects.create(
            title='Existing Pragmatic Guide',
            author='Andy Hunt',
            isbn='9780135957059',
            category=self.cat,
            shelf_location='Aisle 1 - Shelf A',
            total_copies=2,
            available_copies=2,
        )

    def test_bulk_import_permissions_admin_only(self):
        url = reverse('catalog:bulk_import')
        sample_url = reverse('catalog:bulk_import_sample')

        self.client.force_login(self.member)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get(sample_url).status_code, 403)

        self.client.force_login(self.librarian)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get(sample_url).status_code, 403)

        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_sample_csv_and_xlsx_downloads(self):
        self.client.force_login(self.admin)

        csv_resp = self.client.get(reverse('catalog:bulk_import_sample') + '?format=csv')
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn('text/csv', csv_resp['Content-Type'])
        self.assertIn(b'title,author,isbn,category,copies', csv_resp.content)

        xlsx_resp = self.client.get(reverse('catalog:bulk_import_sample') + '?format=xlsx')
        self.assertEqual(xlsx_resp.status_code, 200)
        self.assertIn('spreadsheetml.sheet', xlsx_resp['Content-Type'])
        wb = openpyxl.load_workbook(BytesIO(xlsx_resp.content))
        headers = [cell.value for cell in wb.active[1]]
        self.assertIn('title', headers)
        self.assertIn('isbn', headers)

    def test_bulk_import_csv_preview_errors_and_confirm_commit(self):
        self.client.force_login(self.admin)
        csv_data = (
            b'title,author,isbn,category,copies,shelf_location\n'
            b'Domain-Driven Design,Eric Evans,9780321125217,Software Architecture,3,Aisle 2 - Shelf B\n'
            b',No Author,123,Fiction,0,\n'
            b'Existing Pragmatic Guide,Andy Hunt,978-0135957059,Computer Science,2,Aisle 1 - Shelf A\n'
        )
        upload = SimpleUploadedFile('books.csv', csv_data, content_type='text/csv')

        preview_resp = self.client.post(
            reverse('catalog:bulk_import'),
            {'action': 'preview', 'file': upload},
        )
        self.assertEqual(preview_resp.status_code, 200)
        preview = preview_resp.context['preview']
        self.assertEqual(preview['valid_count'], 2)
        self.assertEqual(preview['error_count'], 1)

        confirm_resp = self.client.post(
            reverse('catalog:bulk_import'),
            {'action': 'confirm'},
        )
        self.assertRedirects(confirm_resp, reverse('catalog:book_list'))

        created_book = Book.objects.get(isbn='9780321125217')
        self.assertEqual(created_book.title, 'Domain-Driven Design')
        self.assertEqual(created_book.total_copies, 3)
        self.assertEqual(created_book.available_copies, 3)
        self.assertTrue(Category.objects.filter(name='Software Architecture').exists())

        self.book.refresh_from_db()
        self.assertEqual(self.book.total_copies, 4)
        self.assertEqual(self.book.available_copies, 4)

    def test_bulk_import_xlsx_preview_and_commit(self):
        self.client.force_login(self.admin)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['title', 'author', 'isbn', 'category', 'copies'])
        ws.append(['Designing Data Systems', 'Martin Kleppmann', '9781449373320', 'Databases', 4])
        buf = BytesIO()
        wb.save(buf)

        upload = SimpleUploadedFile(
            'books.xlsx',
            buf.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        preview_resp = self.client.post(
            reverse('catalog:bulk_import'),
            {'action': 'preview', 'file': upload},
        )
        self.assertEqual(preview_resp.status_code, 200)
        self.assertEqual(preview_resp.context['preview']['valid_count'], 1)
        self.assertEqual(preview_resp.context['preview']['error_count'], 0)

        self.client.post(reverse('catalog:bulk_import'), {'action': 'confirm'})
        self.assertTrue(Book.objects.filter(isbn='9781449373320', total_copies=4).exists())

    def test_barcode_labels_pdf_generation_and_permissions(self):
        url = reverse('catalog:barcode_labels')

        self.client.force_login(self.member)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {'book_ids': [self.book.pk]}).status_code, 403)

        self.client.force_login(self.librarian)
        self.assertEqual(self.client.get(url).status_code, 200)
        pdf_resp = self.client.post(url, {'book_ids': [self.book.pk]})
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(pdf_resp['Content-Type'], 'application/pdf')
        self.assertTrue(pdf_resp.content.startswith(b'%PDF'))

    def test_seed_demo_command_populates_complete_dataset(self):
        out = StringIO()
        call_command('seed_demo', stdout=out)
        self.assertIn('Demo mode ready', out.getvalue())
        self.assertGreaterEqual(Book.objects.count(), 100)
        self.assertGreaterEqual(User.objects.filter(role=User.Role.MEMBER).count(), 20)
        self.assertTrue(
            User.objects.filter(
                role=User.Role.MEMBER,
                membership_plan=User.MembershipPlan.PREMIUM,
            ).exists()
        )
        self.assertTrue(Issue.objects.filter(fine_amount__gt=0, fine_paid=False).exists())
        self.assertGreaterEqual(BookReview.objects.count(), 150)
        self.assertGreaterEqual(Room.objects.count(), 2)

        # Second call with --if-empty must preserve existing catalog without re-seeding
        skip_out = StringIO()
        call_command('seed_demo', '--if-empty', stdout=skip_out)
        self.assertIn('skipping seed_demo', skip_out.getvalue())

    @override_settings(
        DEBUG=False,
        SECURE_SSL_REDIRECT=True,
        SECURE_REDIRECT_EXEMPT=[r'^health/?$'],
        ALLOWED_HOSTS=['testserver', 'localhost', '127.0.0.1'],
    )
    def test_health_endpoint_ok_under_debug_false_and_ssl_redirect(self):
        resp = self.client.get(reverse('health_check'))
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertEqual(payload['status'], 'ok')
        self.assertEqual(payload['database'], 'ok')
        self.assertFalse(payload['debug'])

    def test_dj_database_url_parses_postgres_production_url(self):
        cfg = dj_database_url.parse(
            'postgresql://libuser:secret@dpg-example.oregon-postgres.render.com/libraryhub',
            conn_max_age=600,
        )
        self.assertEqual(cfg['ENGINE'], 'django.db.backends.postgresql')
        self.assertEqual(cfg['NAME'], 'libraryhub')
        self.assertEqual(cfg['CONN_MAX_AGE'], 600)
