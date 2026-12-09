from io import StringIO
from unittest.mock import Mock, patch

import requests
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from circulation.models import Issue

from .forms import BookForm
from .models import COVER_PALETTE, Book, BookReview, Category

User = get_user_model()


class CatalogTests(TestCase):
    """Test catalog models, forms, views, permissions, and ISBN lookup."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username='cat_admin',
            password='Password123!',
            role=User.Role.ADMIN,
        )
        self.librarian = User.objects.create_user(
            username='cat_librarian',
            password='Password123!',
            role=User.Role.LIBRARIAN,
        )
        self.member = User.objects.create_user(
            username='cat_member',
            password='Password123!',
            role=User.Role.MEMBER,
        )
        self.fiction = Category.objects.create(name='Fiction')
        self.science = Category.objects.create(name='Science')

    def test_available_copies_cannot_exceed_total_copies(self):
        book = Book(
            title='Clean Code',
            author='Robert C. Martin',
            isbn='9780132350884',
            total_copies=2,
            available_copies=3,
        )
        with self.assertRaises(ValidationError):
            book.full_clean()

        form = BookForm(
            data={
                'isbn': '9780132350884',
                'title': 'Clean Code',
                'author': 'Robert C. Martin',
                'total_copies': 2,
                'available_copies': 3,
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn('available_copies', form.errors)

    def test_book_list_pagination_and_filters(self):
        for i in range(15):
            Book.objects.create(
                title=f'Book {i:02d}',
                author=f'Author {i % 3}',
                isbn=f'9780000000{i:03d}',
                category=self.fiction if i % 2 == 0 else self.science,
                shelf_location=f'Shelf-{i}',
                total_copies=2,
                available_copies=0 if i == 0 else 2,
            )

        self.client.force_login(self.member)
        page1 = self.client.get(reverse('catalog:book_list'))
        self.assertEqual(page1.status_code, 200)
        self.assertEqual(len(page1.context['page_obj']), 12)

        page2 = self.client.get(reverse('catalog:book_list'), {'page': 2})
        self.assertEqual(page2.status_code, 200)
        self.assertEqual(len(page2.context['page_obj']), 3)

        filtered_avail = self.client.get(
            reverse('catalog:book_list'),
            {'available_only': '1'},
        )
        self.assertEqual(filtered_avail.context['page_obj'].paginator.count, 14)

        filtered_cat = self.client.get(
            reverse('catalog:book_list'),
            {'category': self.science.pk},
        )
        self.assertEqual(filtered_cat.context['page_obj'].paginator.count, 7)

        filtered_q = self.client.get(
            reverse('catalog:book_list'),
            {'q': '9780000000005'},
        )
        self.assertEqual(filtered_q.context['page_obj'].paginator.count, 1)

    def test_book_detail_shows_shelf_and_availability(self):
        book = Book.objects.create(
            title='Dune',
            author='Frank Herbert',
            isbn='9780441172719',
            category=self.fiction,
            shelf_location='Aisle 4 - Top',
            total_copies=4,
            available_copies=3,
        )
        same_author = Book.objects.create(
            title='Dune Messiah',
            author='Frank Herbert',
            isbn='9780441172696',
            category=self.science,
        )
        same_cat = Book.objects.create(
            title='Foundation',
            author='Isaac Asimov',
            isbn='9780553293357',
            category=self.fiction,
        )
        self.client.force_login(self.member)
        resp = self.client.get(reverse('catalog:book_detail', args=[book.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Find it: Aisle 4 - Top')
        self.assertContains(resp, '3 of 4 copies available')
        self.assertContains(resp, 'More by Frank Herbert')
        self.assertContains(resp, same_author.title)
        self.assertContains(resp, 'Similar books in Fiction')
        self.assertContains(resp, same_cat.title)

    def test_book_list_sorting_shelves_and_empty_state(self):
        b1 = Book.objects.create(
            title='Zebra Tales',
            author='Author Z',
            isbn='9780000001001',
            category=self.fiction,
            total_copies=2,
            available_copies=2,
        )
        b2 = Book.objects.create(
            title='Alpha Guide',
            author='Author A',
            isbn='9780000001002',
            category=self.science,
            total_copies=1,
            available_copies=0,
        )
        Issue.objects.create(
            book=b1,
            member=self.member,
            due_date=timezone.localdate(),
        )
        BookReview.objects.create(book=b1, member=self.member, rating=5, comment='Awesome')

        self.client.force_login(self.member)
        home_list = self.client.get(reverse('catalog:book_list'))
        self.assertContains(home_list, 'Find your next read')
        self.assertContains(home_list, 'Popular this month')
        self.assertContains(home_list, 'New arrivals')
        self.assertContains(home_list, 'Reserve')

        by_title = self.client.get(reverse('catalog:book_list'), {'sort': 'title'})
        self.assertEqual(list(by_title.context['page_obj'])[0], b2)

        by_rated = self.client.get(reverse('catalog:book_list'), {'sort': 'top_rated'})
        self.assertEqual(list(by_rated.context['page_obj'])[0], b1)

        by_borrowed = self.client.get(reverse('catalog:book_list'), {'sort': 'most_borrowed'})
        self.assertEqual(list(by_borrowed.context['page_obj'])[0], b1)

        empty_resp = self.client.get(reverse('catalog:book_list'), {'q': 'no_such_book_xyz'})
        self.assertContains(empty_resp, 'The shelf is empty')

    def test_member_cannot_access_staff_catalog_endpoints(self):
        book = Book.objects.create(
            title='1984',
            author='George Orwell',
            isbn='9780451524935',
        )
        self.client.force_login(self.member)

        for url in (
            reverse('catalog:book_create'),
            reverse('catalog:book_update', args=[book.pk]),
            reverse('catalog:book_delete', args=[book.pk]),
            reverse('catalog:category_list'),
            reverse('catalog:category_create'),
            reverse('catalog:review_list'),
            reverse('catalog:isbn_lookup') + '?isbn=9780451524935',
            reverse('circulation:issue_book'),
            reverse('circulation:return_book'),
            reverse('circulation:active_issues'),
            reverse('circulation:overdue_issues'),
            reverse('circulation:issue_history'),
            reverse('analytics:reports'),
            reverse('analytics:export_overdue_csv'),
            reverse('analytics:export_member_history_csv'),
            reverse('analytics:export_inventory_csv'),
            reverse('analytics:audit_logs'),
        ):
            self.assertEqual(self.client.get(url).status_code, 403, url)

    def test_staff_book_crud_and_block_delete_with_active_issues(self):
        self.client.force_login(self.librarian)

        create_resp = self.client.post(
            reverse('catalog:book_create'),
            {
                'isbn': '978-0-14-032872-1',
                'title': 'Matilda',
                'author': 'Roald Dahl',
                'category': self.fiction.pk,
                'publisher': 'Puffin',
                'shelf_location': 'Kids-B2',
                'total_copies': 3,
                'available_copies': 2,
                'cover_url': '',
                'description': 'Classic novel.',
            },
            follow=True,
        )
        self.assertEqual(create_resp.status_code, 200)
        book = Book.objects.get(isbn='9780140328721')

        # Active issue exists (2 available out of 3 total) -> deletion blocked
        blocked_resp = self.client.post(
            reverse('catalog:book_delete', args=[book.pk]),
            follow=True,
        )
        self.assertRedirects(blocked_resp, reverse('catalog:book_detail', args=[book.pk]))
        self.assertTrue(Book.objects.filter(pk=book.pk).exists())

        # Return remaining copy via edit -> deletion allowed
        edit_resp = self.client.post(
            reverse('catalog:book_update', args=[book.pk]),
            {
                'isbn': '9780140328721',
                'title': 'Matilda',
                'author': 'Roald Dahl',
                'category': self.fiction.pk,
                'publisher': 'Puffin',
                'shelf_location': 'Kids-B2',
                'total_copies': 3,
                'available_copies': 3,
                'cover_url': '',
                'description': 'Classic novel.',
            },
            follow=True,
        )
        self.assertEqual(edit_resp.status_code, 200)

        delete_resp = self.client.post(
            reverse('catalog:book_delete', args=[book.pk]),
            follow=True,
        )
        self.assertRedirects(delete_resp, reverse('catalog:book_list'))
        self.assertFalse(Book.objects.filter(pk=book.pk).exists())

    def test_category_crud(self):
        self.client.force_login(self.admin)

        self.client.post(reverse('catalog:category_create'), {'name': 'Biography'})
        cat = Category.objects.get(name='Biography')

        self.client.post(
            reverse('catalog:category_update', args=[cat.pk]),
            {'name': 'Memoir'},
        )
        cat.refresh_from_db()
        self.assertEqual(cat.name, 'Memoir')

        self.client.post(reverse('catalog:category_delete', args=[cat.pk]))
        self.assertFalse(Category.objects.filter(pk=cat.pk).exists())

    @patch('catalog.views.requests.get')
    def test_isbn_lookup_api_handles_success_and_errors(self, mock_get):
        self.client.force_login(self.librarian)
        url = reverse('catalog:isbn_lookup')

        # Invalid ISBN
        bad_resp = self.client.get(url, {'isbn': 'abc'})
        self.assertEqual(bad_resp.status_code, 400)
        self.assertIn('error', bad_resp.json())

        # Success response from Open Library
        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            'ISBN:9780140328721': {
                'title': 'Matilda',
                'authors': [{'name': 'Roald Dahl'}],
                'publishers': [{'name': 'Puffin Books'}],
                'cover': {'large': 'https://covers.openlibrary.org/b/id/123-L.jpg'},
            }
        }
        mock_get.return_value = mock_response
        ok_resp = self.client.get(url, {'isbn': '978-0-14-032872-1'})
        self.assertEqual(ok_resp.status_code, 200)
        self.assertEqual(
            ok_resp.json(),
            {
                'isbn': '9780140328721',
                'title': 'Matilda',
                'author': 'Roald Dahl',
                'publisher': 'Puffin Books',
                'cover_url': 'https://covers.openlibrary.org/b/id/123-L.jpg',
            },
        )

        # Not found
        mock_response.json.return_value = {}
        not_found = self.client.get(url, {'isbn': '9780140328721'})
        self.assertEqual(not_found.status_code, 404)

        # Network / no internet error
        mock_get.side_effect = requests.ConnectionError('No internet')
        net_err = self.client.get(url, {'isbn': '9780140328721'})
        self.assertEqual(net_err.status_code, 503)
        self.assertIn('error', net_err.json())

    def test_book_review_restricted_to_borrowers(self):
        book = Book.objects.create(
            title='Reviewed Book',
            author='Author X',
            isbn='9780111222333',
            publication_year=2021,
            pages=310,
            language='English',
        )
        # Cover image URL & generated palette fallback
        self.assertEqual(
            book.cover_image_url,
            'https://covers.openlibrary.org/b/isbn/9780111222333-L.jpg?default=false',
        )
        self.assertIn(book.cover_palette_color, COVER_PALETTE)
        book.cover_url = 'https://example.com/custom.jpg'
        self.assertEqual(book.cover_image_url, 'https://example.com/custom.jpg')

        # Non-borrower cannot submit review
        self.client.force_login(self.member)
        forbidden = self.client.post(
            reverse('catalog:book_review', args=[book.pk]),
            {'rating': 5, 'comment': 'Great!'},
        )
        self.assertEqual(forbidden.status_code, 403)

        # Borrower can submit and update review
        Issue.objects.create(
            book=book,
            member=self.member,
            due_date=timezone.localdate(),
        )
        ok_resp = self.client.post(
            reverse('catalog:book_review', args=[book.pk]),
            {'rating': 5, 'comment': 'Must read!'},
            follow=True,
        )
        self.assertEqual(ok_resp.status_code, 200)
        self.assertContains(ok_resp, 'Must read!')
        self.assertContains(ok_resp, '5 star')
        self.assertContains(ok_resp, '100% (1)')
        self.assertContains(ok_resp, 'loading="lazy"')
        self.assertContains(ok_resp, 'generated-book-cover')
        self.assertContains(ok_resp, '310 pp')
        self.assertEqual(BookReview.objects.get(book=book, member=self.member).rating, 5)

        # Submitting again updates the existing review (strictly one review per book per member)
        upd_resp = self.client.post(
            reverse('catalog:book_review', args=[book.pk]),
            {'rating': 4, 'comment': 'Updated thoughts.'},
            follow=True,
        )
        self.assertEqual(upd_resp.status_code, 200)
        self.assertEqual(BookReview.objects.filter(book=book, member=self.member).count(), 1)
        self.assertEqual(BookReview.objects.get(book=book, member=self.member).rating, 4)

        # Database-level unique constraint prevents duplicate reviews for same (book, member)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                BookReview.objects.create(book=book, member=self.member, rating=3, comment='Dup')

        list_resp = self.client.get(reverse('catalog:book_list'))
        self.assertContains(list_resp, '4.0')
        self.assertContains(list_resp, '(1)')

        # Member cannot access moderation or delete reviews
        review = BookReview.objects.get(book=book, member=self.member)
        self.assertEqual(self.client.get(reverse('catalog:review_list')).status_code, 403)
        self.assertEqual(
            self.client.post(reverse('catalog:review_delete', args=[review.pk])).status_code,
            403,
        )

        # Librarian can see all reviews and delete inappropriate ones
        self.client.force_login(self.librarian)
        mod_resp = self.client.get(reverse('catalog:review_list'))
        self.assertEqual(mod_resp.status_code, 200)
        self.assertContains(mod_resp, 'Updated thoughts.')

        del_resp = self.client.post(
            reverse('catalog:review_delete', args=[review.pk]),
            follow=True,
        )
        self.assertEqual(del_resp.status_code, 200)
        self.assertFalse(BookReview.objects.filter(pk=review.pk).exists())

    def test_seed_data_command_populates_expected_counts(self):
        out = StringIO()
        call_command('seed_data', stdout=out)
        self.assertGreaterEqual(Category.objects.count(), 8)
        self.assertGreaterEqual(Book.objects.count(), 100)
        self.assertGreaterEqual(User.objects.filter(role=User.Role.MEMBER).count(), 20)
        self.assertGreaterEqual(Issue.objects.count(), 60)
        self.assertGreaterEqual(BookReview.objects.count(), 150)

        # Every book has cover_url, description, pages, and language
        for book in Book.objects.all():
            self.assertTrue(book.cover_url.startswith('https://covers.openlibrary.org/b/isbn/'))
            self.assertTrue(len(book.description) > 40)
            self.assertIsNotNone(book.pages)
            self.assertTrue(bool(book.language))

        # Every review belongs to a member who actually has an Issue for that book
        for review in BookReview.objects.all():
            self.assertTrue(
                Issue.objects.filter(book=review.book, member=review.member).exists(),
                f'Review {review.pk} has no matching Issue',
            )

        # Running a second time stays clean & idempotent
        book_count = Book.objects.count()
        review_count = BookReview.objects.count()
        call_command('seed_data', stdout=out)
        self.assertEqual(Book.objects.count(), book_count)
        self.assertEqual(BookReview.objects.count(), review_count)
