from django.apps import AppConfig


class BroilerConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "broiler"

    def ready(self):
        from broiler import checks  # noqa: F401  (registers the deploy check)
        from . import feed_ledger_signals
        feed_ledger_signals.connect()
