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

from analytics.models import AuditLog
from circulation.models import Issue, Notification

from .forms import BookForm
from .models import COVER_PALETTE, Book, BookDonation, BookRequest, BookReview, Category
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
