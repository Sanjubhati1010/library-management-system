"""Create an atomic SQLite database backup and rotate backups to keep the latest N copies."""

import sqlite3
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone


class Command(BaseCommand):
    """Create a daily SQLite backup using online backup API and retain only the last N backups."""

    help = 'Create an atomic database backup and keep only the latest 7 backups by default.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--keep',
            type=int,
            default=7,
            help='Number of most recent backup files to retain (default: 7).',
        )
        parser.add_argument(
            '--output-dir',
            type=str,
            default='',
            help='Directory to store backup files (defaults to settings.BACKUP_DIR).',
        )

    def handle(self, *args, **options):
        keep = options['keep']
        if keep < 1:
            raise CommandError('--keep must be at least 1.')

        db_cfg = settings.DATABASES.get('default', {})
        engine = db_cfg.get('ENGINE', '')
        if 'sqlite3' not in engine:
            raise CommandError(
                f'backup_db supports SQLite databases; configured ENGINE is "{engine}".'
            )

        db_path = Path(db_cfg.get('NAME', ''))
        if not db_path.exists():
            raise CommandError(f'Database file not found at {db_path}.')

        raw_output_dir = (options.get('output_dir') or '').strip()
        backup_dir = (
            Path(raw_output_dir)
            if raw_output_dir
            else Path(getattr(settings, 'BACKUP_DIR', Path(settings.BASE_DIR) / 'backups'))
        )
        backup_dir.mkdir(parents=True, exist_ok=True)

        timestamp = timezone.now().strftime('%Y%m%d-%H%M%S-%f')
        target_path = backup_dir / f'libraryhub-db-{timestamp}.sqlite3'

        src_conn = sqlite3.connect(str(db_path))
        dst_conn = sqlite3.connect(str(target_path))
        try:
            src_conn.backup(dst_conn)
            integrity_row = dst_conn.execute('PRAGMA integrity_check;').fetchone()
        finally:
            dst_conn.close()
            src_conn.close()

        if not integrity_row or integrity_row[0] != 'ok':
            target_path.unlink(missing_ok=True)
            raise CommandError('Database backup failed SQLite integrity verification.')

        existing_backups = sorted(
            backup_dir.glob('libraryhub-db-*.sqlite3'),
            key=lambda p: (p.stat().st_mtime_ns, p.name),
            reverse=True,
        )
        removed_count = 0
        for stale in existing_backups[keep:]:
            stale.unlink(missing_ok=True)
            removed_count += 1

        self.stdout.write(
            self.style.SUCCESS(
                f'Backup created: {target_path.name} (retained {min(len(existing_backups), keep)}, '
                f'pruned {removed_count} older backup(s)).'
            )
        )
