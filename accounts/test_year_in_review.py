from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.year_review import get_year_in_review_context
from catalog.models import Book, Category
from circulation.models import Issue

User = get_user_model()


class YearInReviewTests(TestCase):
    """Tests for Year in Review calculation and PNG image export."""

    def setUp(self):
        self.member = User.objects.create_user(
            username='yir_reader',
            first_name='Maya',
            last_name='Lin',
            password='Password123!',
            role=User.Role.MEMBER,
        )
        self.sci_cat = Category.objects.create(name='Science Fiction')
        self.hist_cat = Category.objects.create(name='History')

        today = date.today()
        y = today.year
        self.b1 = Book.objects.create(
            title='Dune Chronicles',
            author='Frank Herbert',
            isbn='9780441172719',
            category=self.sci_cat,
            pages=412,
        )
        self.b2 = Book.objects.create(
            title='Foundation',
            author='Isaac Asimov',
            isbn='9780553293357',
            category=self.sci_cat,
            pages=255,
        )
        self.b3 = Book.objects.create(
            title='SPQR',
            author='Mary Beard',
            isbn='9780871404237',
            category=self.hist_cat,
            pages=606,
        )

        # Create 2 consecutive/overlapping loans in current year for streak & metrics
        start1 = date(y, 1, 5)
        start2 = date(y, 1, 12)
        start3 = date(y, 2, 1)
        for book, issue_dt, days_kept in [
            (self.b1, start1, 10),
            (self.b2, start2, 12),
            (self.b3, start3, 5),
        ]:
            iss = Issue.objects.create(
                book=book,
                member=self.member,
                due_date=issue_dt + timedelta(days=14),
                return_date=min(today, issue_dt + timedelta(days=days_kept)),
            )
            Issue.objects.filter(pk=iss.pk).update(issue_date=issue_dt)

    def test_year_in_review_context_metrics(self):
        year = date.today().year
        review = get_year_in_review_context(self.member, year=year)
        self.assertEqual(review['books_read'], 3)
        self.assertEqual(review['favourite_category'], 'Science Fiction')
        self.assertEqual(review['favourite_category_count'], 2)
        self.assertGreaterEqual(review['longest_streak_days'], 19)
        self.assertEqual(review['pages_read'], 412 + 255 + 606)
        self.assertIn(review['top_badge'], ('Rising Reader', 'Early Bird', 'Explorer', 'Bookworm'))

    def test_year_in_review_page_and_png_download(self):
        self.client.force_login(self.member)
        page_resp = self.client.get(reverse('accounts:year_in_review'))
        self.assertEqual(page_resp.status_code, 200)
        self.assertContains(page_resp, 'Science Fiction')
        self.assertContains(page_resp, 'Your Reading Year')

        png_resp = self.client.get(reverse('accounts:year_in_review_download'))
        self.assertEqual(png_resp.status_code, 200)
        self.assertEqual(png_resp['Content-Type'], 'image/png')
        self.assertTrue(png_resp.content.startswith(b'\x89PNG\r\n\x1a\n'))
