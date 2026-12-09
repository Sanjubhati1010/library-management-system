import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from catalog.models import Book, Category
from circulation.models import Issue

User = get_user_model()


class ChatbotTests(TestCase):
    """Tests for rule-based chatbot intents, difflib fuzzy matching, scoping, and optional Claude API."""

    def setUp(self):
        self.cat_cs = Category.objects.create(name='Computer Science')
        self.cat_science = Category.objects.create(name='Science')

        self.book_clean = Book.objects.create(
            title='Clean Code',
            author='Robert C. Martin',
            isbn='9780132350884',
            category=self.cat_cs,
            shelf_location='Aisle 1 - Shelf A',
            total_copies=3,
            available_copies=2,
        )
        self.book_cosmos = Book.objects.create(
            title='Cosmos',
            author='Carl Sagan',
            isbn='9780345539434',
            category=self.cat_science,
            shelf_location='Aisle 4 - Shelf C',
            total_copies=1,
            available_copies=0,
        )

        self.member_a = User.objects.create_user(
            username='chat_a',
            password='Password123!',
            role=User.Role.MEMBER,
            member_code='LIB-2026-0801',
        )
        self.member_b = User.objects.create_user(
            username='chat_b',
            password='Password123!',
            role=User.Role.MEMBER,
            member_code='LIB-2026-0802',
        )

        today = timezone.localdate()
        self.issue_a = Issue.objects.create(
            book=self.book_clean,
            member=self.member_a,
            due_date=today + timedelta(days=6),
            fine_amount=Decimal('45.00'),
            fine_paid=False,
        )
        self.issue_b = Issue.objects.create(
            book=self.book_cosmos,
            member=self.member_b,
            due_date=today + timedelta(days=9),
            fine_amount=Decimal('99.00'),
            fine_paid=False,
        )

    def _ask(self, message: str):
        return self.client.post(
            reverse('chatbot:ask'),
            data=json.dumps({'message': message}),
            content_type='application/json',
        )

    def test_availability_exact_and_fuzzy_difflib_match(self):
        self.client.force_login(self.member_a)

        resp = self._ask('Is Clean Code available?')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['intent'], 'availability')
        self.assertIn('Clean Code', data['reply'])
        self.assertIn('2 of 3 copies', data['reply'])
        self.assertIn('Aisle 1 - Shelf A', data['reply'])

        # Typo triggers difflib fuzzy matching
        fuzzy_resp = self._ask('Is Clen Coad available?')
        self.assertEqual(fuzzy_resp.status_code, 200)
        fuzzy_data = fuzzy_resp.json()
        self.assertEqual(fuzzy_data['intent'], 'availability')
        self.assertIn('Clean Code', fuzzy_data['reply'])

        # Out-of-stock book message
        oos_resp = self._ask('Is Cosmos available?')
        self.assertIn('out of stock', oos_resp.json()['reply'].lower())

    def test_due_dates_issued_books_and_fines_are_member_scoped(self):
        # Unauthenticated caller sees no personal loan or fine data
        guest_resp = self._ask('What is my due date?')
        self.assertEqual(guest_resp.status_code, 200)
        self.assertIn('sign in', guest_resp.json()['reply'].lower())

        # Member A sees only A's issued book and A's Rs 45.00 fine (never Member B's Cosmos / Rs 99.00)
        self.client.force_login(self.member_a)
        due_resp = self._ask('What is my due date?').json()
        self.assertEqual(due_resp['intent'], 'my_issues')
        self.assertIn('Clean Code', due_resp['reply'])
        self.assertNotIn('Cosmos', due_resp['reply'])

        fine_resp = self._ask('My fines').json()
        self.assertEqual(fine_resp['intent'], 'my_fines')
        self.assertIn('Rs 45.00', fine_resp['reply'])
        self.assertNotIn('99.00', fine_resp['reply'])

        # Member B sees only B's Cosmos and B's Rs 99.00 fine
        self.client.force_login(self.member_b)
        b_loans = self._ask('My issued books').json()
        self.assertIn('Cosmos', b_loans['reply'])
        self.assertNotIn('Clean Code', b_loans['reply'])

    def test_author_category_fallback_and_widget_rendered(self):
        self.client.force_login(self.member_a)

        author_data = self._ask('Find books by Robert C. Martin').json()
        self.assertEqual(author_data['intent'], 'by_author')
        self.assertIn('Clean Code', author_data['reply'])

        cat_data = self._ask('Suggest a Science book').json()
        self.assertEqual(cat_data['intent'], 'by_category')
        self.assertIn('Cosmos', cat_data['reply'])

        fb_data = self._ask('Tell me something random').json()
        self.assertEqual(fb_data['intent'], 'fallback')
        self.assertIn('What I can help with'.lower(), fb_data['reply'].lower())
        self.assertTrue(len(fb_data['quick_replies']) >= 3)

        # Floating widget is present on rendered pages without exposing API keys
        page = self.client.get(reverse('catalog:book_list'))
        self.assertContains(page, 'id="lmsChatbotToggle"')
        self.assertContains(page, 'id="lmsChatbotPanel"')
        self.assertNotContains(page, 'ANTHROPIC_API_KEY')

    @override_settings(ANTHROPIC_API_KEY='sk-ant-test-secret')
    @patch('chatbot.services.requests.post')
    def test_optional_claude_fallback_sends_only_caller_scoped_data(self, mock_post):
        mock_resp = Mock()
        mock_resp.raise_for_status.return_value = None
        mock_resp.json.return_value = {
            'content': [{'type': 'text', 'text': 'You can read Clean Code next!'}]
        }
        mock_post.return_value = mock_resp

        self.client.force_login(self.member_a)
        resp = self._ask('Help me plan my weekend reading list')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['intent'], 'ai_assistant')
        self.assertIn('Clean Code', data['reply'])

        # Inspect sent payload to ensure Member B's loans/fines are never leaked
        sent_payload = mock_post.call_args.kwargs['json']
        sent_text = sent_payload['messages'][0]['content']
        self.assertIn('chat_a', sent_text)
        self.assertNotIn('chat_b', sent_text)
        self.assertNotIn('99.00', sent_text)
