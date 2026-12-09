from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.core.management.base import BaseCommand
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from circulation.models import Issue, Notification


class Command(BaseCommand):
    """Send email and in-app reminders for books due in 2 days or due today."""

    help = 'Send due-date reminders (2 days before due date and on due date).'

    def handle(self, *args, **options):
        today = timezone.localdate()
        due_soon = today + timedelta(days=2)

        issues = (
            Issue.objects.filter(
                return_date__isnull=True,
                due_date__in=[today, due_soon],
            )
            .select_related('book', 'member')
            .order_by('due_date', 'id')
        )

        emails_sent = 0
        notifications_created = 0

        for issue in issues:
            days_remaining = (issue.due_date - today).days
            member_name = issue.member.get_full_name() or issue.member.username
            if days_remaining == 0:
                subject = f'LibraryHub Reminder: "{issue.book.title}" is due today'
                notif_msg = (
                    f'Due today: "{issue.book.title}" is due on {issue.due_date:%b %d, %Y}. '
                    f'Please return or renew it today.'
                )
            else:
                subject = f'LibraryHub Reminder: "{issue.book.title}" is due in 2 days'
                notif_msg = (
                    f'Upcoming due date: "{issue.book.title}" is due in 2 days '
                    f'({issue.due_date:%b %d, %Y}).'
                )

            already_notified = Notification.objects.filter(
                member=issue.member,
                message=notif_msg,
                created_at__date=today,
            ).exists()
            if not already_notified:
                Notification.objects.create(
                    member=issue.member,
                    message=notif_msg,
                    link=reverse('accounts:my_history'),
                )
                notifications_created += 1

            if issue.member.email:
                context = {
                    'issue': issue,
                    'member_name': member_name,
                    'days_remaining': days_remaining,
                    'today': today,
                }
                text_body = render_to_string('emails/due_reminder.txt', context)
                html_body = render_to_string('emails/due_reminder.html', context)

                msg = EmailMultiAlternatives(
                    subject=subject,
                    body=text_body,
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    to=[issue.member.email],
                )
                msg.attach_alternative(html_body, 'text/html')
                msg.send()
                emails_sent += 1

        self.stdout.write(
            self.style.SUCCESS(
                f'Processed {issues.count()} due loan(s): '
                f'sent {emails_sent} email(s), created {notifications_created} notification(s).'
            )
        )
