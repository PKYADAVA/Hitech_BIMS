"""Register the Layer daily summary as a WhatsApp template in the ERP.

WhatsApp only delivers a business-started message through a template Meta has approved. Create the
template in the LemIn AI dashboard with eight body slots, then tell the ERP its approved name here:

    python manage.py seed_layer_whatsapp_template --template-name layer_daily_summary

Suggested wording (Meta approves it; the ERP only fills the slots):

    Layer summary {{1}}: {{2}} flocks, {{3}} birds alive, {{4}} deaths, hen-day {{5}}.
    Eggs collected {{6}}, eggs sold {{7}} ({{8}}).

Idempotent: running it again updates the same row.
"""
from django.core.management.base import BaseCommand

from layer.services.summary import VARIABLES


class Command(BaseCommand):
    help = "Create or update the WhatsApp template row for the Layer daily summary."

    def add_arguments(self, parser):
        parser.add_argument("--template-name", required=True, help="The Meta-approved template name.")
        parser.add_argument("--language", default="en_US")
        parser.add_argument("--key", default="layer.daily_summary")

    def handle(self, *args, **opts):
        from notification.models import WhatsappTemplate

        row, created = WhatsappTemplate.objects.update_or_create(
            key=opts["key"],
            defaults=dict(
                module="layer", name="Layer daily summary",
                template_name=opts["template_name"], language=opts["language"], parameter_map=list(VARIABLES),
                category="report", is_active=True,
                description="The once-a-day summary of the layer farms.",
                body_preview="Layer summary {{1}}: {{2}} flocks, {{3}} birds alive, {{4}} deaths, hen-day {{5}}. "
                             "Eggs collected {{6}}, eggs sold {{7}} ({{8}})."))
        self.stdout.write(self.style.SUCCESS(
            f"{'Created' if created else 'Updated'} template {row.key} -> {row.template_name} ({', '.join(VARIABLES)})."))
