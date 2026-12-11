from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from analytics.models import AuditLog
from analytics.services import get_live_activity_feed

User = get_user_model()


class ActivityFeedTests(TestCase):
    """Tests for human-readable Live Activity Feed sentences and JSON endpoint."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username='feed_admin',
            first_name='Sanjay',
            last_name='Bhati',
            password='Password123!',
            role=User.Role.ADMIN,
        )
        self.member = User.objects.create_user(
            username='riya_m',
            first_name='Riya',
            last_name='Verma',
            password='Password123!',
            role=User.Role.MEMBER,
        )

    def test_activity_feed_formats_sentence_and_relative_time(self):
        entry = AuditLog.objects.create(
            user=self.admin,
            action=AuditLog.Action.ISSUE,
            target='Clean Code (9780132350884)',
            details='Issued to riya_m (due 2026-12-25).',
        )
        AuditLog.objects.filter(pk=entry.pk).update(
            timestamp=timezone.now() - timedelta(minutes=5)
        )

        feed = get_live_activity_feed(limit=5)
        self.assertEqual(len(feed), 1)
        self.assertEqual(feed[0]['summary'], 'Riya Verma issued Clean Code')
        self.assertIn('ago', feed[0]['relative_time'])

    def test_activity_feed_json_requires_staff_and_returns_summary(self):
        AuditLog.objects.create(
            user=self.admin,
            action=AuditLog.Action.RETURN,
            target='Dune (9780441172719)',
            details='Returned by riya_m on 2026-12-11; fine Rs 0.00.',
        )
        url = reverse('analytics:api_activity_feed')

        self.client.force_login(self.member)
        self.assertEqual(self.client.get(url).status_code, 403)

        self.client.force_login(self.admin)
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data['events']), 1)
        self.assertEqual(data['events'][0]['summary'], 'Riya Verma returned Dune')
        self.assertTrue(data['events'][0]['relative_time'])
