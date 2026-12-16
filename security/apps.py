from django.apps import AppConfig


class SecurityConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "security"
    verbose_name = "Security & Access"

    def ready(self):
        from . import jazzmin_fix
        from . import signals  # noqa: F401  (connects the sign-in and password receivers)

        jazzmin_fix.apply()
