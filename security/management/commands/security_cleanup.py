"""Retention: forget old sign-in history and dead sessions. The audit log is never touched.

    python manage.py security_cleanup              # keep a year
    python manage.py security_cleanup --days 180
"""
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from security import services
from security.models import LoginHistory, Session


class Command(BaseCommand):
    help = "Expire unused sessions and delete sign-in history and ended sessions older than --days."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=365)

    def handle(self, *args, days, **options):
        if days < 30:
            raise CommandError("Keep at least 30 days.")
        expired = services.expire_stale()
        before = timezone.now() - timedelta(days=days)
        history, _ = LoginHistory.objects.filter(event_time__lt=before).delete()
        # By last use, not by sign-in: a phone can stay signed in for years.
        sessions = Session.objects.exclude(session_status=Session.Status.ACTIVE) \
            .filter(last_activity_at__lt=before)
        count = sessions.count()
        sessions.delete()
        if options["verbosity"]:
            self.stdout.write(f"Expired {expired}; deleted {count} sessions and {history} history rows.")
