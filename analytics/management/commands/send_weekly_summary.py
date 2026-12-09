from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives
from django.core.management.base import BaseCommand
from django.db.models import Q, Sum
from django.template.loader import render_to_string
from django.utils import timezone

from circulation.models import Issue

User = get_user_model()


class Command(BaseCommand):
    """Email admins a weekly summary of issued, returned, overdue, and unpaid fine totals."""

    help = 'Send weekly library circulation summary email to admin users.'

    def handle(self, *args, **options):
        today = timezone.localdate()
        week_start = today - timedelta(days=6)

        issued_count = Issue.objects.filter(
            issue_date__gte=week_start,
            issue_date__lte=today,
        ).count()
        returned_count = Issue.objects.filter(
            return_date__isnull=False,
            return_date__gte=week_start,
            return_date__lte=today,
        ).count()
        overdue_count = Issue.objects.filter(
            return_date__isnull=True,
            due_date__lt=today,
        ).count()
        unpaid_fines = (
            Issue.objects.filter(fine_amount__gt=0, fine_paid=False)
            .aggregate(total=Sum('fine_amount'))['total']
            or Decimal('0.00')
        )

        admin_emails = list(
            User.objects.filter(Q(role=User.Role.ADMIN) | Q(is_superuser=True))
            .exclude(email='')
            .values_list('email', flat=True)
            .distinct()
        )

        if not admin_emails:
            self.stdout.write(
                self.style.WARNING(
                    'No admin email addresses configured; weekly summary not emailed.'
                )
            )
            return

        context = {
            'week_start': week_start,
            'week_end': today,
            'issued_count': issued_count,
            'returned_count': returned_count,
            'overdue_count': overdue_count,
            'unpaid_fines': unpaid_fines.quantize(Decimal('0.01')),
        }
        subject = f'LibraryHub Weekly Summary ({week_start:%b %d} - {today:%b %d, %Y})'
        text_body = render_to_string('emails/weekly_summary.txt', context)
        html_body = render_to_string('emails/weekly_summary.html', context)

        msg = EmailMultiAlternatives(
            subject=subject,
            body=text_body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=admin_emails,
        )
        msg.attach_alternative(html_body, 'text/html')
        msg.send()

        self.stdout.write(
            self.style.SUCCESS(
                f'Sent weekly summary to {len(admin_emails)} admin(s): '
                f'issued={issued_count}, returned={returned_count}, '
                f'overdue={overdue_count}, unpaid_fines=Rs {unpaid_fines:.2f}.'
            )
        )
