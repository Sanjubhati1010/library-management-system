from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from catalog.models import Book, BookReview, Category
from circulation.models import Issue, Reservation

User = get_user_model()


class LibraryRestAPITests(TestCase):
    """Tests for REST API endpoints, token/session auth, read-only permissions, pagination, and Swagger docs."""

    def setUp(self):
        self.cat_science = Category.objects.create(name='Science')
        self.cat_fiction = Category.objects.create(name='Fiction')

        self.books = []
        for i in range(15):
            self.books.append(
                Book.objects.create(
                    title=f'Discovery Book {i:02d}',
                    author=f'Author {i % 3}',
                    isbn=f'9781000000{i:03d}',
                    category=self.cat_science if i % 2 == 0 else self.cat_fiction,
                    shelf_location=f'Shelf-{i}',
                    total_copies=3,
                    available_copies=2 if i > 0 else 0,
                )
            )

        self.member_a = User.objects.create_user(
            username='api_member_a',
            password='Password123!',
            role=User.Role.MEMBER,
            member_code='LIB-2026-0901',
        )
        self.member_b = User.objects.create_user(
            username='api_member_b',
            password='Password123!',
            role=User.Role.MEMBER,
            member_code='LIB-2026-0902',
        )

        today = timezone.localdate()
        self.issue_a = Issue.objects.create(
            book=self.books[1],
            member=self.member_a,
            due_date=today - timedelta(days=3),
            fine_amount=Decimal('25.00'),
            fine_paid=False,
        )
        self.issue_b = Issue.objects.create(
            book=self.books[2],
            member=self.member_b,
            due_date=today + timedelta(days=7),
            fine_amount=Decimal('75.00'),
            fine_paid=False,
        )

        self.res_a = Reservation.objects.create(
            book=self.books[0],
            member=self.member_a,
            status=Reservation.Status.WAITING,
        )
        self.res_b = Reservation.objects.create(
            book=self.books[0],
            member=self.member_b,
            status=Reservation.Status.WAITING,
        )
        BookReview.objects.create(
            book=self.books[1],
            member=self.member_a,
            rating=5,
            comment='Excellent!',
        )

    def test_authentication_required_and_token_auth_works(self):
        client = APIClient()
        for name in ('api:book-list', 'api:my-issues', 'api:my-reservations', 'api:my-fines'):
            self.assertIn(client.get(reverse(name)).status_code, (401, 403))

        # Obtain token via POST /api/token/
        tok_resp = client.post(
            reverse('api:token-obtain'),
            {'username': 'api_member_a', 'password': 'Password123!'},
        )
        self.assertEqual(tok_resp.status_code, 200)
        token_key = tok_resp.json()['token']
        self.assertTrue(Token.objects.filter(key=token_key, user=self.member_a).exists())

        client.credentials(HTTP_AUTHORIZATION=f'Token {token_key}')
        books_resp = client.get(reverse('api:book-list'))
        self.assertEqual(books_resp.status_code, 200)
        self.assertEqual(books_resp.json()['count'], 15)
        self.assertEqual(len(books_resp.json()['results']), 12)
        self.assertIsNotNone(books_resp.json()['next'])

    def test_books_search_detail_and_read_only_enforcement(self):
        client = APIClient()
        client.force_authenticate(user=self.member_a)

        search = client.get(reverse('api:book-list'), {'q': 'Discovery Book 01'})
        self.assertEqual(search.status_code, 200)
        self.assertEqual(search.json()['count'], 1)
        self.assertEqual(search.json()['results'][0]['title'], 'Discovery Book 01')

        detail = client.get(reverse('api:book-detail', args=[self.books[1].pk]))
        self.assertEqual(detail.status_code, 200)
        payload = detail.json()
        self.assertEqual(payload['title'], 'Discovery Book 01')
        self.assertEqual(payload['review_count'], 1)
        self.assertEqual(payload['avg_rating'], 5.0)

        # Members are read-only on /api/books/ and detail
        self.assertEqual(
            client.post(reverse('api:book-list'), {'title': 'Hacked'}).status_code,
            403,
        )
        self.assertEqual(
            client.delete(reverse('api:book-detail', args=[self.books[1].pk])).status_code,
            403,
        )

    def test_member_scoped_issues_reservations_and_fines(self):
        client = APIClient()
        client.force_authenticate(user=self.member_a)

        issues_resp = client.get(reverse('api:my-issues'))
        self.assertEqual(issues_resp.status_code, 200)
        self.assertEqual(issues_resp.json()['count'], 1)
        self.assertEqual(issues_resp.json()['results'][0]['id'], self.issue_a.pk)

        res_resp = client.get(reverse('api:my-reservations'))
        self.assertEqual(res_resp.status_code, 200)
        self.assertEqual(res_resp.json()['count'], 1)
        self.assertEqual(res_resp.json()['results'][0]['id'], self.res_a.pk)
        self.assertEqual(res_resp.json()['results'][0]['queue_position'], 1)

        fines_resp = client.get(reverse('api:my-fines'))
        self.assertEqual(fines_resp.status_code, 200)
        fines_data = fines_resp.json()
        self.assertEqual(fines_data['count'], 1)
        self.assertEqual(fines_data['summary']['stored_unpaid'], '25.00')
        # 3 days overdue = Rs 6.00 accrued + Rs 25.00 stored = Rs 31.00
        self.assertEqual(fines_data['summary']['accrued_overdue'], '6.00')
        self.assertEqual(fines_data['summary']['total_unpaid'], '31.00')

    def test_openapi_schema_and_swagger_docs_endpoints(self):
        schema_resp = self.client.get(reverse('api:schema'))
        self.assertEqual(schema_resp.status_code, 200)
        self.assertIn('/api/books/', schema_resp.content.decode('utf-8'))

        docs_resp = self.client.get(reverse('api:docs'))
        self.assertEqual(docs_resp.status_code, 200)
        self.assertContains(docs_resp, 'swagger-ui')
