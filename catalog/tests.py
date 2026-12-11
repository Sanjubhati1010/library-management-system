import json
from io import StringIO
from unittest.mock import Mock, patch

import requests
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from analytics.models import AuditLog
from circulation.models import Issue, Notification

from .forms import BookForm
from .models import (
    COVER_PALETTE,
    Book,
    BookDonation,
    BookInsight,
    BookNote,
    BookQuestionLog,
    BookRequest,
    BookReview,
    Category,
)
from .services import get_readers_also_borrowed, smart_search_books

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

    def test_readers_also_borrowed_cooccurrence_fallback_and_queries(self):
        target = Book.objects.create(
            title='Foundation',
            author='Isaac Asimov',
            isbn='9780553293357',
            category=self.fiction,
        )
        top_co = Book.objects.create(
            title='Dune',
            author='Frank Herbert',
            isbn='9780441172719',
            category=self.science,
        )
        second_co = Book.objects.create(
            title='Neuromancer',
            author='William Gibson',
            isbn='9780441569595',
            category=self.science,
        )
        cat_fallback = Book.objects.create(
            title='1984',
            author='George Orwell',
            isbn='9780451524935',
            category=self.fiction,
        )
        unrelated = Book.objects.create(
            title='Physics 101',
            author='Dr. Smith',
            isbn='9780000009991',
            category=self.science,
        )

        other_member = User.objects.create_user(
            username='cat_member2',
            password='Password123!',
            role=User.Role.MEMBER,
        )
        due = timezone.localdate()
        # Both member & other_member borrowed target + top_co; only member borrowed second_co
        for m in (self.member, other_member):
            Issue.objects.create(book=target, member=m, due_date=due)
            Issue.objects.create(book=top_co, member=m, due_date=due)
        Issue.objects.create(book=second_co, member=self.member, due_date=due)

        # Query count stays bounded with select_related (co-query + in_bulk + fallback category query)
        with self.assertNumQueries(3):
            recs = get_readers_also_borrowed(target, limit=6)
            categories_accessed = [b.category.name for b in recs if b.category]

        self.assertEqual(recs[:3], [top_co, second_co, cat_fallback])
        self.assertNotIn(target, recs)
        self.assertNotIn(unrelated, recs)
        self.assertIn('Science', categories_accessed)

        # Sparse/no issue book falls back purely to same-category books
        zero_recs = get_readers_also_borrowed(cat_fallback, limit=6)
        self.assertEqual(zero_recs, [target])

        # Book detail page renders "Readers also borrowed"
        self.client.force_login(self.member)
        detail = self.client.get(reverse('catalog:book_detail', args=[target.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, 'Readers also borrowed')
        self.assertContains(detail, top_co.title)

    def test_smart_search_natural_query_synonyms_ranking_and_chips(self):
        short_space = Book.objects.create(
            title='Rocket Pioneers',
            author='Elena Vance',
            isbn='9780000010001',
            category=self.science,
            pages=185,
            description='A concise look at deep space exploration and early rockets.',
        )
        long_space = Book.objects.create(
            title='Galactic Atlas',
            author='Arthur Hale',
            isbn='9780000010002',
            category=self.science,
            pages=640,
            description='Exhaustive history of deep space observatories and moons.',
        )
        philosophy_cat = Category.objects.create(name='Philosophy')
        unrelated_short = Book.objects.create(
            title='Quiet Mind',
            author='Seneca Modern',
            isbn='9780000010003',
            category=philosophy_cat,
            pages=140,
            description='Short reflections on daily stillness and ethics.',
        )

        qs = Book.objects.select_related('category').all()
        results, parsed = smart_search_books(qs, 'short sci-fi books about space')
        self.assertEqual(results, [short_space, long_space])
        self.assertNotIn(unrelated_short, results)
        self.assertIn('Short', results[0].match_chips)
        self.assertIn('Category: Science', results[0].match_chips)
        self.assertIn('Short', parsed.interpreted_labels)

        # Pure modifier query works as expected
        long_only, _ = smart_search_books(qs, 'long books')
        self.assertEqual(long_only, [long_space])
        self.assertIn('Long', long_only[0].match_chips)

        # Book list view ranks & renders smart search chips + voice search button
        self.client.force_login(self.member)
        resp = self.client.get(
            reverse('catalog:book_list'),
            {'q': 'short sci-fi books about space'},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(list(resp.context['page_obj']), [short_space, long_space])
        self.assertContains(resp, 'Smart match signals:')
        self.assertContains(resp, 'Category: Science')
        self.assertContains(resp, 'id="voiceSearchBtn"')

    def test_book_request_submission_review_notifications_and_permissions(self):
        self.client.force_login(self.member)
        submit_resp = self.client.post(
            reverse('catalog:book_request_list'),
            {
                'title': 'Gödel, Escher, Bach',
                'author': 'Douglas Hofstadter',
                'reason': 'Classic interdisciplinary book on cognition and recursion.',
            },
            follow=True,
        )
        self.assertEqual(submit_resp.status_code, 200)
        req = BookRequest.objects.get(member=self.member, title='Gödel, Escher, Bach')
        self.assertEqual(req.status, BookRequest.Status.PENDING)
        self.assertContains(submit_resp, 'Pending')

        # Members are blocked from staff review endpoints
        self.assertEqual(self.client.get(reverse('catalog:book_request_manage')).status_code, 403)
        self.assertEqual(
            self.client.post(
                reverse('catalog:book_request_review', args=[req.pk]),
                {'status': BookRequest.Status.APPROVED, 'admin_note': 'Hack'},
            ).status_code,
            403,
        )

        # Other member cannot see first member's request on their personal list
        other = User.objects.create_user(
            username='req_other',
            password='Password123!',
            role=User.Role.MEMBER,
        )
        self.client.force_login(other)
        other_list = self.client.get(reverse('catalog:book_request_list'))
        self.assertNotContains(other_list, 'Gödel, Escher, Bach')

        # Staff reviews and approves -> member receives notification
        self.client.force_login(self.librarian)
        manage_page = self.client.get(reverse('catalog:book_request_manage'))
        self.assertEqual(manage_page.status_code, 200)
        self.assertContains(manage_page, 'Gödel, Escher, Bach')

        review_resp = self.client.post(
            reverse('catalog:book_request_review', args=[req.pk]),
            {
                'status': BookRequest.Status.APPROVED,
                'admin_note': 'Ordered 2 copies for next month.',
            },
            follow=True,
        )
        self.assertEqual(review_resp.status_code, 200)
        req.refresh_from_db()
        self.assertEqual(req.status, BookRequest.Status.APPROVED)
        self.assertEqual(req.admin_note, 'Ordered 2 copies for next month.')

        note = Notification.objects.get(member=self.member)
        self.assertIn('Gödel, Escher, Bach', note.message)
        self.assertIn('approved', note.message.lower())
        self.assertIn('Ordered 2 copies for next month.', note.message)

    def test_book_donation_approval_adds_catalog_or_copies_and_awards_points(self):
        existing_book = Book.objects.create(
            title='Clean Code',
            author='Robert C. Martin',
            isbn='9780132350884',
            category=self.science,
            total_copies=1,
            available_copies=1,
        )

        self.client.force_login(self.member)
        # Member cannot access admin donation review pages
        self.assertEqual(self.client.get(reverse('catalog:donation_manage')).status_code, 403)

        # Submit donation matching existing book ("Good" -> 35 pts)
        d1_resp = self.client.post(
            reverse('catalog:donation_list'),
            {
                'title': 'clean code',
                'author': 'robert c. martin',
                'condition': BookDonation.Condition.GOOD,
            },
            follow=True,
        )
        self.assertEqual(d1_resp.status_code, 200)

        # Submit brand-new book donation ("Like New" -> 50 pts)
        d2_resp = self.client.post(
            reverse('catalog:donation_list'),
            {
                'title': 'Structure and Interpretation of Computer Programs',
                'author': 'Harold Abelson',
                'condition': BookDonation.Condition.NEW,
                'isbn': '9780262510875',
                'notes': 'Clean 2nd edition hardcover.',
            },
            follow=True,
        )
        self.assertEqual(d2_resp.status_code, 200)

        d_existing = BookDonation.objects.get(title='clean code')
        d_new = BookDonation.objects.get(title__startswith='Structure')

        # Admin approves both donations
        self.client.force_login(self.admin)
        self.client.post(
            reverse('catalog:donation_review', args=[d_existing.pk]),
            {'decision': 'approved', 'admin_note': 'Great extra copy!'},
            follow=True,
        )
        self.client.post(
            reverse('catalog:donation_review', args=[d_new.pk]),
            {'decision': 'approved', 'category': self.science.pk},
            follow=True,
        )

        # Verify existing book copies incremented (not duplicated)
        existing_book.refresh_from_db()
        self.assertEqual(existing_book.total_copies, 2)
        self.assertEqual(existing_book.available_copies, 2)

        # Verify new book created in catalog
        new_book = Book.objects.get(isbn='9780262510875')
        self.assertEqual(new_book.total_copies, 1)
        self.assertEqual(new_book.available_copies, 1)
        self.assertEqual(new_book.category, self.science)

        # Verify reward points awarded and double-approval blocked
        self.member.refresh_from_db()
        self.assertEqual(self.member.reward_points, 85)
        self.client.post(
            reverse('catalog:donation_review', args=[d_new.pk]),
            {'decision': 'approved'},
        )
        self.member.refresh_from_db()
        self.assertEqual(self.member.reward_points, 85)
        self.assertTrue(
            AuditLog.objects.filter(action=AuditLog.Action.DONATION_APPROVED).exists()
        )

        # Verify points show on profile and Top Donors list renders
        self.client.force_login(self.member)
        profile = self.client.get(reverse('accounts:my_profile'))
        self.assertContains(profile, '85 pts')
        donations_page = self.client.get(reverse('catalog:donation_list'))
        self.assertContains(donations_page, 'Top Donors')
        self.assertContains(donations_page, self.member.username)
        dash = self.client.get(reverse('accounts:member_dashboard'))
        self.assertContains(dash, 'Top Donors')

    def test_book_passport_privacy_metrics_and_journey_timeline(self):
        from datetime import timedelta

        book = Book.objects.create(
            title='The Dispossessed',
            author='Ursula K. Le Guin',
            isbn='9780061054884',
            category=self.fiction,
            total_copies=3,
            available_copies=3,
        )
        reader_rv = User.objects.create_user(
            username='secret_rohan_id',
            first_name='Rohan',
            last_name='Verma',
            password='Password123!',
            role=User.Role.MEMBER,
        )
        reader_ak = User.objects.create_user(
            username='secret_ananya_id',
            first_name='Ananya',
            last_name='Kapoor',
            password='Password123!',
            role=User.Role.MEMBER,
        )
        BookReview.objects.create(book=book, member=reader_rv, rating=5, comment='Brilliant.')

        today = timezone.localdate()
        # Loan 1: kept 6 days, returned on time
        i1 = Issue.objects.create(
            book=book,
            member=reader_rv,
            due_date=today - timedelta(days=10),
            return_date=today - timedelta(days=14),
        )
        Issue.objects.filter(pk=i1.pk).update(issue_date=today - timedelta(days=20))

        # Loan 2: kept 10 days, also returned on time
        i2 = Issue.objects.create(
            book=book,
            member=reader_ak,
            due_date=today,
            return_date=today - timedelta(days=2),
        )
        Issue.objects.filter(pk=i2.pk).update(issue_date=today - timedelta(days=12))

        # Member (different reader) views Book Passport: sees initials "R.V." & "A.K.", NEVER full names in Passport
        self.client.force_login(self.member)
        member_resp = self.client.get(reverse('catalog:book_detail', args=[book.pk]) + '?tab=passport')
        self.assertEqual(member_resp.status_code, 200)
        html = member_resp.content.decode('utf-8')
        passport_section = html[html.index('id="passport-pane"'):html.index('<!-- TAB 3: Reviews -->')]
        self.assertIn('Travelled to 2 readers', passport_section)
        self.assertIn('Never been late', passport_section)
        self.assertIn('8.0 days', passport_section)
        self.assertIn('5.0 / 5', passport_section)
        self.assertIn('R.V.', passport_section)
        self.assertIn('A.K.', passport_section)
        self.assertNotIn('Rohan Verma', passport_section)
        self.assertNotIn('secret_rohan_id', passport_section)
        self.assertNotIn('Ananya Kapoor', passport_section)
        self.assertNotIn('secret_ananya_id', passport_section)
        # Ananya did not write a review, so her name must not appear anywhere on the entire page
        self.assertNotContains(member_resp, 'Ananya Kapoor')
        self.assertNotContains(member_resp, 'secret_ananya_id')

        # Staff viewer sees full reader names in Passport journey timeline
        self.client.force_login(self.librarian)
        staff_resp = self.client.get(reverse('catalog:book_detail', args=[book.pk]) + '?tab=passport')
        self.assertEqual(staff_resp.status_code, 200)
        staff_html = staff_resp.content.decode('utf-8')
        staff_passport = staff_html[staff_html.index('id="passport-pane"'):staff_html.index('<!-- TAB 3: Reviews -->')]
        self.assertIn('Rohan Verma', staff_passport)
        self.assertIn('Ananya Kapoor', staff_passport)

    def test_pass_it_on_notes_return_history_issue_profanity_and_moderation(self):
        from datetime import timedelta

        book = Book.objects.create(
            title='Piranesi',
            author='Susanna Clarke',
            isbn='9781635575637',
            category=self.fiction,
            total_copies=2,
            available_copies=1,
        )
        reader_one = User.objects.create_user(
            username='note_reader_one',
            first_name='Nisha',
            last_name='Rao',
            password='Password123!',
            role=User.Role.MEMBER,
        )
        active_issue = Issue.objects.create(
            book=book,
            member=reader_one,
            due_date=timezone.localdate() + timedelta(days=10),
        )

        # Member who never returned the book cannot post a pass-it-on note
        self.client.force_login(self.member)
        blocked_resp = self.client.post(
            reverse('catalog:add_book_note', args=[book.pk]),
            {'text': 'Trying to post without reading'},
        )
        self.assertEqual(blocked_resp.status_code, 403)

        # 1. Return book via return_book_view with optional note
        self.client.force_login(self.librarian)
        profane_return = self.client.post(
            reverse('circulation:return_book'),
            {'issue_id': active_issue.pk, 'reader_note': 'This was total shit'},
            follow=True,
        )
        self.assertContains(profane_return, 'friendly and free of inappropriate language')
        active_issue.refresh_from_db()
        self.assertIsNone(active_issue.return_date)

        good_return = self.client.post(
            reverse('circulation:return_book'),
            {'issue_id': active_issue.pk, 'reader_note': 'Look closely at the tides in part three.'},
            follow=True,
        )
        self.assertEqual(good_return.status_code, 200)
        self.assertEqual(BookNote.objects.filter(book=book).count(), 1)
        # Quiet: no Notification should be created for Pass-It-On notes
        self.assertEqual(Notification.objects.count(), 0)

        # 2. Reader adds more notes from history page; only latest 3 visible are displayed
        self.client.force_login(reader_one)
        history_page = self.client.get(reverse('accounts:my_history'))
        self.assertContains(history_page, 'Leave a note for the next reader')

        for i in range(1, 4):
            self.client.post(
                reverse('catalog:add_book_note', args=[book.pk]),
                {'text': f'Quiet margin thought #{i}'},
                follow=True,
            )
        # >200 chars rejected
        too_long = self.client.post(
            reverse('catalog:add_book_note', args=[book.pk]),
            {'text': 'x' * 201},
            follow=True,
        )
        self.assertContains(too_long, '200 characters or fewer')
        self.assertEqual(BookNote.objects.filter(book=book).count(), 4)
        self.assertEqual(Notification.objects.count(), 0)

        # Viewing book detail as another member shows latest 3 notes anonymously
        self.client.force_login(self.member)
        detail = self.client.get(reverse('catalog:book_detail', args=[book.pk]))
        self.assertContains(detail, 'Notes from earlier readers')
        self.assertContains(detail, 'Quiet margin thought #3')
        self.assertContains(detail, 'Quiet margin thought #2')
        self.assertContains(detail, 'Quiet margin thought #1')
        self.assertNotContains(detail, 'Look closely at the tides in part three.')
        # Note author's identity must stay anonymous
        self.assertNotContains(detail, 'Nisha Rao')
        self.assertNotContains(detail, 'note_reader_one')

        # Issuing page includes latest notes in data attribute for summary panel
        self.client.force_login(self.librarian)
        issue_page = self.client.get(reverse('circulation:issue_book'))
        self.assertContains(issue_page, 'Notes from earlier readers')
        self.assertContains(issue_page, 'Quiet margin thought #3')

        # 3. Staff can hide a note; hidden note disappears from public display
        latest_note = BookNote.objects.filter(book=book).first()
        self.client.post(reverse('catalog:toggle_book_note_hide', args=[latest_note.pk]))
        latest_note.refresh_from_db()
        self.assertTrue(latest_note.is_hidden)

        self.client.force_login(self.member)
        detail_after_hide = self.client.get(reverse('catalog:book_detail', args=[book.pk]))
        self.assertNotContains(detail_after_hide, 'Quiet margin thought #3')
        self.assertContains(detail_after_hide, 'Look closely at the tides in part three.')

    def test_ask_this_book_claude_cache_rate_limit_errors_and_command(self):
        book = Book.objects.create(
            title='Project Hail Mary',
            author='Andy Weir',
            isbn='9780593135204',
            category=self.science,
            publication_year=2021,
            description='A lone astronaut awakens on a spaceship with amnesia to save Earth.',
        )
        other_book = Book.objects.create(
            title='Braiding Sweetgrass',
            author='Robin Wall Kimmerer',
            isbn='9781571313560',
            category=self.science,
            publication_year=2013,
            description='Botanical science intertwined with Indigenous wisdom about ecology.',
        )

        self.client.force_login(self.member)

        # 1. Missing API key hides the feature gracefully and blocks AI endpoints
        with override_settings(ANTHROPIC_API_KEY=''):
            hidden_detail = self.client.get(reverse('catalog:book_detail', args=[book.pk]))
            self.assertEqual(hidden_detail.status_code, 200)
            self.assertNotContains(hidden_detail, 'id="askThisBookCard"')
            self.assertNotContains(hidden_detail, 'Ask about this book')

            disabled_ins = self.client.post(
                reverse('catalog:generate_book_insight', args=[book.pk]),
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
            self.assertEqual(disabled_ins.status_code, 503)

            err_out = StringIO()
            call_command('generate_book_insights', stderr=err_out)
            self.assertIn('not configured', err_out.getvalue())

        # 2. Configured API key enables UI, never leaks secret, caches DB insights
        secret_key = 'sk-ant-test-never-expose-me'
        with override_settings(ANTHROPIC_API_KEY=secret_key):
            detail_enabled = self.client.get(reverse('catalog:book_detail', args=[book.pk]))
            self.assertContains(detail_enabled, 'id="askThisBookCard"')
            self.assertContains(detail_enabled, 'AI-generated')
            self.assertContains(detail_enabled, 'may be inaccurate')
            self.assertNotContains(detail_enabled, secret_key)

            insight_json = json.dumps({
                'short_summary': 'An improvised survival mystery aboard an interstellar ship.',
                'who_is_this_for': 'Readers who enjoy upbeat problem-solving hard sci-fi.',
                'questions': [
                    'What motivates cooperation across unknown boundaries?',
                    'How does memory shape identity during isolation?',
                    'When should curiosity override caution?',
                ],
            })
            mock_resp = Mock()
            mock_resp.raise_for_status.return_value = None
            mock_resp.json.return_value = {'content': [{'type': 'text', 'text': insight_json}]}

            with patch('catalog.ai_services.requests.post', return_value=mock_resp) as mock_post:
                gen_resp = self.client.post(
                    reverse('catalog:generate_book_insight', args=[book.pk]),
                    HTTP_X_REQUESTED_WITH='XMLHttpRequest',
                )
                self.assertEqual(gen_resp.status_code, 200)
                payload = gen_resp.json()
                self.assertIn('interstellar ship', payload['short_summary'])
                self.assertEqual(len(payload['questions']), 3)
                mock_post.assert_called_once()

                # Verify only catalog metadata + non-reproduction rules are sent
                sent_body = mock_post.call_args.kwargs['json']
                self.assertEqual(mock_post.call_args.kwargs['headers']['x-api-key'], secret_key)
                self.assertIn('NEVER quote, reproduce', sent_body['system'])
                self.assertIn('Project Hail Mary', sent_body['messages'][0]['content'])
                self.assertIn('2021', sent_body['messages'][0]['content'])

                # Second request hits DB cache without calling Claude again
                cached_resp = self.client.post(
                    reverse('catalog:generate_book_insight', args=[book.pk]),
                    HTTP_X_REQUESTED_WITH='XMLHttpRequest',
                )
                self.assertEqual(cached_resp.status_code, 200)
                mock_post.assert_called_once()

            # Cached insight renders on Book Detail load
            cached_detail = self.client.get(reverse('catalog:book_detail', args=[book.pk]))
            self.assertContains(cached_detail, 'An improvised survival mystery aboard an interstellar ship.')
            self.assertContains(cached_detail, 'What motivates cooperation across unknown boundaries?')

            # 3. Chat Q&A works, handles errors cleanly, and enforces 10/day rate limit
            with patch('catalog.ai_services.requests.post', side_effect=requests.Timeout('timed out')):
                t_resp = self.client.post(
                    reverse('catalog:ask_book_ai', args=[book.pk]),
                    data=json.dumps({'question': 'Is it scary?'}),
                    content_type='application/json',
                )
                self.assertEqual(t_resp.status_code, 504)
                self.assertIn('too long', t_resp.json()['error'].lower())
                # Timeout must not burn daily quota
                self.assertEqual(BookQuestionLog.objects.filter(member=self.member).count(), 0)

            empty_resp = Mock()
            empty_resp.raise_for_status.return_value = None
            empty_resp.json.return_value = {'content': [{'type': 'text', 'text': '   '}]}
            with patch('catalog.ai_services.requests.post', return_value=empty_resp):
                e_resp = self.client.post(
                    reverse('catalog:ask_book_ai', args=[book.pk]),
                    data=json.dumps({'question': 'Is there humor?'}),
                    content_type='application/json',
                )
                self.assertEqual(e_resp.status_code, 502)
                self.assertIn('empty response', e_resp.json()['error'].lower())

            qa_mock = Mock()
            qa_mock.raise_for_status.return_value = None
            qa_mock.json.return_value = {
                'content': [{'type': 'text', 'text': 'Yes, it blends optimistic humor with engineering puzzles.'}]
            }
            with patch('catalog.ai_services.requests.post', return_value=qa_mock):
                ok_q = self.client.post(
                    reverse('catalog:ask_book_ai', args=[book.pk]),
                    data=json.dumps({'question': 'Does it have humor?'}),
                    content_type='application/json',
                )
                self.assertEqual(ok_q.status_code, 200)
                self.assertEqual(ok_q.json()['remaining_today'], 9)
                self.assertIn('optimistic humor', ok_q.json()['answer'])

            # Reach daily limit (10 total questions today) -> 11th returns 429 without calling API
            today = timezone.localdate()
            for idx in range(9):
                BookQuestionLog.objects.create(
                    book=book,
                    member=self.member,
                    question=f'Extra Q {idx}',
                    asked_on=today,
                )
            with patch('catalog.ai_services.requests.post') as never_called:
                limit_resp = self.client.post(
                    reverse('catalog:ask_book_ai', args=[book.pk]),
                    data=json.dumps({'question': 'One question too many?'}),
                    content_type='application/json',
                )
                self.assertEqual(limit_resp.status_code, 429)
                self.assertIn('daily limit', limit_resp.json()['error'].lower())
                never_called.assert_not_called()

            # 4. Management command prefills uncached books and skips already-cached book
            with patch('catalog.ai_services.requests.post', return_value=mock_resp) as cmd_post:
                out = StringIO()
                call_command('generate_book_insights', stdout=out)
                cmd_post.assert_called_once()
                self.assertTrue(BookInsight.objects.filter(book=other_book).exists())
                self.assertIn('1 generated, 1 already cached', out.getvalue())

    def test_book_detail_five_tabs_and_url_tab_activation(self):
        tab_book = Book.objects.create(
            title='Five Tab Volume',
            author='Archivist Tester',
            isbn='9780888777666',
            category=self.fiction,
        )
        self.client.force_login(self.member)
        with override_settings(ANTHROPIC_API_KEY=''):
            resp = self.client.get(reverse('catalog:book_detail', args=[tab_book.pk]) + '?tab=reviews')
            self.assertEqual(resp.status_code, 200)
            for tab_id in ('overview-tab', 'passport-tab', 'reviews-tab', 'notes-tab'):
                self.assertContains(resp, f'id="{tab_id}"')
            self.assertNotContains(resp, 'id="ask-tab"')
            self.assertEqual(resp.context['active_tab'], 'reviews')

            notes_resp = self.client.get(reverse('catalog:book_detail', args=[tab_book.pk]) + '?tab=notes')
            self.assertEqual(notes_resp.status_code, 200)
            self.assertEqual(notes_resp.context['active_tab'], 'notes')

        with override_settings(ANTHROPIC_API_KEY='sk-ant-tab-check'):
            ai_resp = self.client.get(reverse('catalog:book_detail', args=[tab_book.pk]) + '?tab=ask')
            self.assertEqual(ai_resp.status_code, 200)
            self.assertContains(ai_resp, 'id="ask-tab"')
            self.assertEqual(ai_resp.context['active_tab'], 'ask')

    def test_qa_review_and_donor_privacy_for_members(self):
        from catalog.models import BookDonation, BookReview

        review_book = Book.objects.create(
            title='Privacy Ledger',
            author='Vault Author',
            isbn='9780777111222',
            category=self.fiction,
        )
        reviewer = User.objects.create_user(
            username='secret_reviewer',
            password='Password123!',
            first_name='Clara',
            last_name='Oswald',
            email='clara.secret@example.com',
            role=User.Role.MEMBER,
        )
        today = timezone.localdate()
        Issue.objects.create(book=review_book, member=reviewer, due_date=today, return_date=today)
        BookReview.objects.create(
            book=review_book,
            member=reviewer,
            rating=5,
            comment='Super engaging archival read.',
        )
        BookDonation.objects.create(
            member=reviewer,
            title='Donated Volume',
            author='Gift Author',
            status=BookDonation.Status.APPROVED,
            points_awarded=50,
        )
        reviewer.reward_points = 50
        reviewer.save(update_fields=['reward_points'])

        # Member never sees other member's full name, email, or username on reviews or top donors
        self.client.force_login(self.member)
        detail = self.client.get(reverse('catalog:book_detail', args=[review_book.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, 'Reader C.O.')
        self.assertNotContains(detail, 'Clara Oswald')
        self.assertNotContains(detail, 'secret_reviewer')
        self.assertNotContains(detail, 'clara.secret@example.com')

        donors_page = self.client.get(reverse('catalog:donation_list'))
        self.assertEqual(donors_page.status_code, 200)
        self.assertContains(donors_page, 'Donor C.O.')
        self.assertNotContains(donors_page, 'Clara Oswald')
        self.assertNotContains(donors_page, 'secret_reviewer')

        # Staff continues to see real reviewer identity
        self.client.force_login(self.librarian)
        staff_detail = self.client.get(reverse('catalog:book_detail', args=[review_book.pk]))
        self.assertContains(staff_detail, 'Clara Oswald')

    def test_qa_empty_search_and_book_list_query_ceiling(self):
        for idx in range(15):
            Book.objects.create(
                title=f'Shelf Entry {idx}',
                author=f'Author {idx}',
                isbn=f'9780333000{idx:03d}',
                category=self.fiction,
            )

        from django.core.cache import cache

        self.client.force_login(self.member)
        empty = self.client.get(reverse('catalog:book_list'), {'q': 'zzzz_no_such_title_xyz'})
        self.assertEqual(empty.status_code, 200)
        self.assertContains(empty, 'lms-empty-state')

        cache.clear()
        try:
            # Cold load stays bounded cleanly (no N+1 per book card) and warm cache cuts queries further
            with self.assertNumQueries(11):
                cold_resp = self.client.get(reverse('catalog:book_list'))
                self.assertEqual(cold_resp.status_code, 200)
            with self.assertNumQueries(8):
                warm_resp = self.client.get(reverse('catalog:book_list'))
                self.assertEqual(warm_resp.status_code, 200)
        finally:
            cache.clear()

    def test_upload_validation_ugc_sanitization_and_endpoint_rate_limits(self):
        from io import BytesIO

        from django.core.cache import cache
        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        from catalog.forms import BookRequestForm, BookReviewForm
        from config.security import sanitize_plain_text, validate_uploaded_image

        # 1. Image upload validation accepts valid small PNG and rejects SVG/script/oversized uploads
        img_buf = BytesIO()
        Image.new('RGB', (20, 20), color=(30, 80, 120)).save(img_buf, format='PNG')
        valid_png = SimpleUploadedFile('cover.png', img_buf.getvalue(), content_type='image/png')
        validate_uploaded_image(valid_png)

        fake_png = SimpleUploadedFile('evil.png', b'<script>alert(1)</script>', content_type='image/png')
        with self.assertRaises(ValidationError):
            validate_uploaded_image(fake_png)

        self.client.force_login(self.member)
        bad_upload_resp = self.client.post(
            reverse('catalog:book_request_list'),
            {
                'title': 'Upload Probe',
                'author': 'Tester',
                'file': SimpleUploadedFile('payload.html', b'<html><script>x</script></html>', content_type='text/html'),
            },
        )
        self.assertEqual(bad_upload_resp.status_code, 400)

        # 2. UGC sanitization strips HTML & scripts while preserving normal punctuation
        self.assertEqual(
            sanitize_plain_text('<script>alert(1)</script>Great <b>read</b>! O\'Reilly & Co.'),
            "Great read! O'Reilly & Co.",
        )
        rev_form = BookReviewForm(
            data={'rating': 5, 'comment': '<img src=x onerror=alert(1)>Insightful edition.'}
        )
        self.assertTrue(rev_form.is_valid())
        self.assertEqual(rev_form.cleaned_data['comment'], 'Insightful edition.')

        req_form = BookRequestForm(
            data={
                'title': '<b>Gödel</b>, Escher, Bach',
                'author': '<script>xss()</script>Douglas Hofstadter',
                'reason': 'Essential <a href="javascript:alert(1)">classic</a>.',
            }
        )
        self.assertTrue(req_form.is_valid())
        self.assertEqual(req_form.cleaned_data['title'], 'Gödel, Escher, Bach')
        self.assertEqual(req_form.cleaned_data['author'], 'Douglas Hofstadter')
        self.assertEqual(req_form.cleaned_data['reason'], 'Essential classic.')

        # 3. Rate limiting on chatbot, Ask this book, and catalog search endpoints
        cache.clear()
        try:
            for _ in range(20):
                r = self.client.post(
                    reverse('chatbot:ask'),
                    data=json.dumps({'message': 'help'}),
                    content_type='application/json',
                )
                self.assertEqual(r.status_code, 200)
            blocked_chat = self.client.post(
                reverse('chatbot:ask'),
                data=json.dumps({'message': 'help'}),
                content_type='application/json',
            )
            self.assertEqual(blocked_chat.status_code, 429)

            search_book = Book.objects.create(
                title='Rate Limit Volume',
                author='Limit Author',
                isbn='9780666777888',
                category=self.fiction,
            )
            with override_settings(ANTHROPIC_API_KEY='sk-ant-rate-test'):
                for _ in range(15):
                    ai_r = self.client.post(
                        reverse('catalog:ask_book_ai', args=[search_book.pk]),
                        data=json.dumps({'question': ''}),
                        content_type='application/json',
                    )
                    self.assertNotEqual(ai_r.status_code, 429)
                blocked_ai = self.client.post(
                    reverse('catalog:ask_book_ai', args=[search_book.pk]),
                    data=json.dumps({'question': ''}),
                    content_type='application/json',
                )
                self.assertEqual(blocked_ai.status_code, 429)

            for _ in range(45):
                s_r = self.client.get(reverse('catalog:book_list'), {'q': 'Rate'})
                self.assertEqual(s_r.status_code, 200)
            blocked_search = self.client.get(reverse('catalog:book_list'), {'q': 'Rate'})
            self.assertEqual(blocked_search.status_code, 429)
        finally:
            cache.clear()

    def test_lazy_images_attributes_and_list_pagination(self):
        from catalog.models import BookRequest

        for idx in range(28):
            Category.objects.create(name=f'Paged Genre {idx:02d}')
            BookRequest.objects.create(
                member=self.member,
                title=f'Requested Book {idx:02d}',
                author=f'Req Author {idx:02d}',
            )

        sample = Book.objects.create(
            title='Lazy Image Book',
            author='Media Author',
            isbn='9780445566778',
            category=self.fiction,
        )

        # Covers include loading="lazy", decoding="async", width, and height
        self.client.force_login(self.member)
        list_resp = self.client.get(reverse('catalog:book_list'))
        self.assertContains(list_resp, 'loading="lazy"')
        self.assertContains(list_resp, 'decoding="async"')
        self.assertContains(list_resp, 'width="240"')
        self.assertContains(list_resp, 'height="235"')

        detail_resp = self.client.get(reverse('catalog:book_detail', args=[sample.pk]))
        self.assertContains(detail_resp, 'width="260"')
        self.assertContains(detail_resp, 'height="360"')
        self.assertContains(detail_resp, 'decoding="async"')

        # Previously unpaginated lists now paginate cleanly
        req_page2 = self.client.get(reverse('catalog:book_request_list'), {'page': 2})
        self.assertEqual(req_page2.status_code, 200)
        self.assertTrue(req_page2.context['page_obj'].has_previous())

        self.client.force_login(self.librarian)
        cat_page2 = self.client.get(reverse('catalog:category_list'), {'page': 2})
        self.assertEqual(cat_page2.status_code, 200)
        self.assertTrue(cat_page2.context['page_obj'].has_previous())
