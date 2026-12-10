from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from circulation.models import Notification, TimeCapsule


class Command(BaseCommand):
    """Deliver due Time Capsule messages to members via notification and optional email."""

    help = 'Unlock due TimeCapsule messages whose deliver_on date has arrived.'

    def handle(self, *args, **options):
        today = timezone.localdate()
        due_capsules = (
            TimeCapsule.objects.filter(delivered=False, deliver_on__lte=today)
            .select_related('member', 'book')
            .order_by('deliver_on', 'id')
        )

        delivered_count = 0
        emails_sent = 0

        for capsule in due_capsules:
            with transaction.atomic():
                locked = (
                    TimeCapsule.objects.select_for_update()
                    .select_related('member', 'book')
                    .get(pk=capsule.pk)
                )
                if locked.delivered:
                    continue

                preview = (
                    locked.message[:90] + '...'
                    if len(locked.message) > 90
                    else locked.message
                )
                Notification.objects.create(
                    member=locked.member,
                    message=(
                        f'Time Capsule unlocked! You wrote this after finishing '
                        f'"{locked.book.title}": "{preview}"'
                    ),
                    link=reverse('circulation:my_capsules'),
                )

                if locked.member.email:
                    member_name = locked.member.get_full_name() or locked.member.username
                    send_mail(
                        subject=f'LibraryHub Time Capsule: You wrote this after finishing "{locked.book.title}"',
                        message=(
                            f'Hello {member_name},\n\n'
                            f'Six months ago, right after finishing "{locked.book.title}", '
                            f'you sealed this note to your future self:\n\n'
                            f'"{locked.message}"\n\n'
                            f'Open all your capsules anytime on LibraryHub under My Capsules.\n'
                        ),
                        from_email=settings.DEFAULT_FROM_EMAIL,
                        recipient_list=[locked.member.email],
                        fail_silently=False,
                    )
                    emails_sent += 1

                locked.delivered = True
                locked.delivered_at = timezone.now()
                locked.save(update_fields=['delivered', 'delivered_at'])
                delivered_count += 1

        self.stdout.write(
            self.style.SUCCESS(
                f'Delivered {delivered_count} time capsule(s) and sent {emails_sent} email(s).'
            )
        )
