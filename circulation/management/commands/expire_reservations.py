from django.core.management.base import BaseCommand

from circulation.services import expire_overdue_reservations


class Command(BaseCommand):
    """Expire notified reservations past 48 hours and notify the next waiting member."""

    help = 'Expire notified reservations older than 48 hours and advance queues.'

    def handle(self, *args, **options):
        expired_count, promoted_count = expire_overdue_reservations()
        self.stdout.write(
            self.style.SUCCESS(
                f'Expired {expired_count} reservation(s); notified {promoted_count} next member(s).'
            )
        )
