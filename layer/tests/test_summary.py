"""The daily WhatsApp summary: the figures, who gets it, when, and what is left behind.

WhatsApp itself is never called: a stand-in service records what would have been sent, so these
tests pin down our side - the numbers, the recipients, the schedule, the log - not the gateway.
"""
import datetime as dt
from datetime import date
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from layer.models import (LayerDailyRecord, LayerEggCollection, LayerFeedConsumption, LayerSummarySettings)
from layer.services import summary
from layer.tests.factories import egg_world, plain_user, post
from notification.models import WhatsappMessage, WhatsappTemplate
from user.models import GroupTabPermission

DAY = date(2026, 3, 10)


class FakeWhatsapp:
    """Records sends; a number listed in ``fail`` gets a failed result, ``explode`` an exception."""

    def __init__(self, fail=(), explode=()):
        self.calls, self.fail, self.explode = [], set(fail), set(explode)

    def _result(self, number):
        ok = number not in self.fail
        return SimpleNamespace(success=ok, status="sent" if ok else "failed", message_id="wamid" if ok else "",
                               provider_message_id="7", provider_response={}, error="" if ok else "gateway said no")

    def send_text(self, number, text):
        self.calls.append(("text", number, text))
        if number in self.explode:
            raise RuntimeError("boom")
        return self._result(number)

    def send_template(self, key, number, context):
        self.calls.append(("template", number, key, dict(context)))
        if number in self.explode:
            raise RuntimeError("boom")
        return self._result(number)


class SummaryBase(TestCase):
    def setUp(self):
        self.w = egg_world(feed_kg=2000)
        self.admin = self.w["admin"]
        post(LayerDailyRecord.objects.create(
            date=DAY, flock=self.w["flock"], shed=self.w["shed_a"], mortality=8, culls=0), self.admin)
        post(LayerEggCollection.objects.create(
            date=DAY, flock=self.w["flock"], shed=self.w["shed_a"], round=self.w["morning"], good=1800), self.admin)
        post(LayerFeedConsumption.objects.create(
            date=DAY, flock=self.w["flock"], shed=self.w["shed_a"], item=self.w["feed"], quantity_kg=Decimal("420")),
            self.admin)

    def configure(self, **kw):
        cfg = LayerSummarySettings.get_solo()
        cfg.enabled = kw.pop("enabled", True)
        cfg.recipients = kw.pop("recipients", "Ravi, 98765 43210\n+91 91234 56789")
        for k, v in kw.items():
            setattr(cfg, k, v)
        cfg.save()
        return cfg


class BuildTests(SummaryBase):
    def test_the_figures_come_from_posted_documents(self):
        data = summary.build(DAY)
        t = data["totals"]
        self.assertEqual((t["flocks"], t["live"], t["deaths"], t["eggs"]), (1, 5992, 8, 1800))
        self.assertGreater(t["hen_day"], Decimal("29"))
        self.assertLess(t["hen_day"], Decimal("31"))
        self.assertEqual(data["flocks"][0]["feed_g"], Decimal("70.1"))

    def test_the_template_variables_are_all_filled(self):
        ctx = summary.build(DAY)["context"]
        for name in summary.VARIABLES:
            with self.subTest(variable=name):
                self.assertIn(name, ctx)
                self.assertTrue(ctx[name])
        self.assertEqual(ctx["Date"], "10 Mar 2026")
        self.assertEqual(ctx["LiveBirds"], "5,992")
        self.assertNotIn("\n", "".join(ctx.values()))        # WhatsApp slots must be single-line

    def test_the_plain_text_names_each_flock(self):
        text = summary.build(DAY)["text"]
        self.assertIn("Layer summary - 10 Mar 2026", text)
        self.assertIn(self.w["flock"].name, text)
        self.assertIn("1,800 eggs", text)

    def test_a_day_with_nothing_still_builds(self):
        data = summary.build(date(2026, 3, 20))
        self.assertEqual(data["totals"]["eggs"], 0)
        self.assertEqual(data["context"]["HenDay"], "-")

    def test_unposted_documents_are_not_counted(self):
        LayerDailyRecord.objects.create(date=DAY, flock=self.w["flock"], shed=self.w["shed_b"], mortality=500, culls=0)
        self.assertEqual(summary.build(DAY)["totals"]["deaths"], 8)


class RecipientTests(TestCase):
    def test_numbers_and_names_are_read_from_the_box(self):
        cfg = LayerSummarySettings(recipients="Ravi, 98765 43210\n\n+91 91234-56789\nnot a number\n  Owner,+919876543210 ")
        self.assertEqual(cfg.recipient_list(), [("Ravi", "9876543210"), ("", "+919123456789"), ("Owner", "+919876543210")])


class SendTests(SummaryBase):
    def test_it_is_off_until_switched_on(self):
        fake = FakeWhatsapp()
        self.configure(enabled=False)
        out = summary.send(DAY, service=fake)
        self.assertEqual((out["sent"], bool(out["skipped"])), (0, True))
        self.assertEqual(fake.calls, [])
        self.assertEqual(summary.send(DAY, force=True, service=fake)["sent"], 2)

    def test_no_recipients_means_nothing_is_sent(self):
        self.configure(recipients="")
        out = summary.send(DAY, service=FakeWhatsapp())
        self.assertIn("No recipients", out["skipped"])

    def test_without_a_template_the_text_goes_as_a_plain_message(self):
        fake = FakeWhatsapp()
        self.configure()
        summary.send(DAY, service=fake)
        self.assertEqual([c[0] for c in fake.calls], ["text", "text"])
        self.assertIn("Layer summary", fake.calls[0][2])
        log = WhatsappMessage.objects.order_by("id").first()
        self.assertEqual((log.module, log.document_no, log.status, log.party_name), ("layer", "SUM-20260310", "sent", "Ravi"))
        self.assertIn("Layer summary", log.message)

    def test_with_an_active_template_its_slots_are_filled(self):
        WhatsappTemplate.objects.create(key="layer.daily_summary", module="layer", name="Layer", template_name="layer_daily_summary",
                                        parameter_map=summary.VARIABLES)
        fake = FakeWhatsapp()
        self.configure()
        summary.send(DAY, service=fake)
        kind, number, key, ctx = fake.calls[0]
        self.assertEqual((kind, key, ctx["LiveBirds"]), ("template", "layer.daily_summary", "5,992"))
        self.assertEqual(WhatsappMessage.objects.first().template_name, "layer_daily_summary")

    def test_one_failed_number_does_not_stop_the_others(self):
        fake = FakeWhatsapp(fail={"9876543210"}, explode={"+919123456789"})
        self.configure(recipients="9876543210\n+919123456789\n9000000001")
        out = summary.send(DAY, service=fake)
        self.assertEqual((out["sent"], out["failed"]), (1, 2))
        self.assertEqual(len(fake.calls), 3)
        self.assertEqual(LayerSummarySettings.get_solo().last_sent_on, DAY)

    def test_when_nobody_is_reached_the_day_is_not_marked_sent(self):
        fake = FakeWhatsapp(fail={"9876543210"})
        self.configure(recipients="9876543210")
        summary.send(DAY, service=fake)
        self.assertIsNone(LayerSummarySettings.get_solo().last_sent_on)


class ScheduleTests(SummaryBase):
    def at(self, hour, minute=0, day=DAY):
        return timezone.make_aware(dt.datetime(day.year, day.month, day.day, hour, minute))

    def test_nothing_is_sent_before_the_time(self):
        self.configure(send_at=dt.time(19, 0))
        fake = FakeWhatsapp()
        self.assertIsNone(summary.send_due(self.at(18, 59), service=fake))
        self.assertEqual(fake.calls, [])

    def test_it_is_sent_once_a_day_after_the_time(self):
        self.configure(send_at=dt.time(19, 0))
        fake = FakeWhatsapp()
        self.assertEqual(summary.send_due(self.at(19, 5), service=fake)["sent"], 2)
        self.assertIsNone(summary.send_due(self.at(19, 20), service=fake))
        self.assertIsNone(summary.send_due(self.at(23, 50), service=fake))
        self.assertEqual(len(fake.calls), 2)
        # ...and again the next day (the stored attempt time is real "now"; hold it at the fake clock).
        LayerSummarySettings.objects.update(last_attempt_at=self.at(19, 5))
        nxt = date(2026, 3, 11)
        self.assertEqual(summary.send_due(self.at(19, 5, nxt), service=fake)["sent"], 2)

    def test_a_failure_is_retried_after_an_hour_not_every_scan(self):
        self.configure(send_at=dt.time(19, 0), recipients="9876543210")
        broken, fine = FakeWhatsapp(fail={"9876543210"}), FakeWhatsapp()
        summary.send_due(self.at(19, 0), service=broken)
        # last_attempt_at is "now"; hold the clock at the attempt to test the spacing.
        cfg = LayerSummarySettings.get_solo()
        cfg.last_attempt_at = self.at(19, 0)
        cfg.save()
        self.assertIsNone(summary.send_due(self.at(19, 15), service=fine))
        self.assertEqual(summary.send_due(self.at(20, 5), service=fine)["sent"], 1)

    def test_switched_off_means_never_due(self):
        self.configure(enabled=False)
        self.assertIsNone(summary.send_due(self.at(23, 0), service=FakeWhatsapp()))

    @override_settings(ALERT_SCAN_TOKEN="secret")
    def test_the_alert_scan_trigger_sends_it_when_due(self):
        self.configure(send_at=dt.time(0, 0))
        fake = FakeWhatsapp()
        with mock.patch("notification.services.whatsapp_service.get_whatsapp_service", return_value=fake):
            resp = self.client.post("/tasks/alert-scan/", HTTP_X_ALERT_SCAN_TOKEN="secret")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["layer_summary"]["sent"], 2)
        self.assertEqual(len(fake.calls), 2)


class CommandAndPageTests(SummaryBase):
    def test_the_command_can_print_the_text(self):
        out = StringIO()
        call_command("send_layer_summary", "--date", "2026-03-10", "--print", stdout=out)
        self.assertIn("Layer summary - 10 Mar 2026", out.getvalue())

    def test_the_command_force_sends_to_everyone(self):
        fake = FakeWhatsapp()
        self.configure(enabled=False)
        out = StringIO()
        with mock.patch("notification.services.whatsapp_service.get_whatsapp_service", return_value=fake):
            call_command("send_layer_summary", "--date", "2026-03-10", "--force", stdout=out)
        self.assertIn("Sent 2", out.getvalue())

    def test_the_template_seed_registers_the_slots(self):
        call_command("seed_layer_whatsapp_template", "--template-name", "layer_daily_summary", stdout=StringIO())
        call_command("seed_layer_whatsapp_template", "--template-name", "layer_daily_summary_v2", stdout=StringIO())
        row = WhatsappTemplate.objects.get(key="layer.daily_summary")
        self.assertEqual((row.module, row.template_name, row.parameter_map), ("layer", "layer_daily_summary_v2", summary.VARIABLES))

    def test_the_settings_page_asks_for_no_code_and_says_whether_a_template_is_ready(self):
        self.client.force_login(self.admin)
        url = reverse("layer_workflow_settings") + "?tab=summary"
        page = self.client.get(url)
        self.assertNotContains(page, "seed_layer_whatsapp_template")
        self.assertNotContains(page, "manage.py")
        self.assertContains(page, "No template yet")
        self.assertContains(page, "Messaging &gt; WhatsApp Templates")
        call_command("seed_layer_whatsapp_template", "--template-name", "layer_daily_summary", stdout=StringIO())
        page = self.client.get(url)
        self.assertContains(page, "Template ready: layer_daily_summary")
        self.assertNotContains(page, "No template yet")
        WhatsappTemplate.objects.filter(key="layer.daily_summary").update(is_active=False)
        self.assertContains(self.client.get(url), "(switched off)")

    def test_the_settings_page_saves_and_previews(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse("layer_workflow_settings") + "?tab=summary")
        self.assertContains(page, "Daily WhatsApp summary")
        self.assertContains(page, "Layer summary - ")
        resp = self.client.post(reverse("layer_workflow_settings_save"), {
            "section": "summary", "summary_enabled": "on", "summary_send_at": "20:30", "summary_recipients": "Ravi, 98765 43210",
            "summary_template_key": "layer.daily_summary"})
        self.assertEqual(resp.status_code, 302)
        cfg = LayerSummarySettings.get_solo()
        self.assertEqual((cfg.enabled, cfg.send_at, cfg.recipient_list()), (True, dt.time(20, 30), [("Ravi", "9876543210")]))

    def test_send_now_needs_the_settings_edit_right_and_sends(self):
        self.configure(enabled=False)
        fake = FakeWhatsapp()
        group = Group.objects.create(name="Viewers")
        GroupTabPermission.objects.create(group=group, tab_code="layer_daily_record_list", can_view=True)
        self.client.force_login(plain_user("nobody", [group]))
        with mock.patch("notification.services.whatsapp_service.get_whatsapp_service", return_value=fake):
            self.client.post(reverse("layer_summary_send"))
        self.assertEqual(fake.calls, [])
        self.client.force_login(self.admin)
        with mock.patch("notification.services.whatsapp_service.get_whatsapp_service", return_value=fake):
            self.client.post(reverse("layer_summary_send"))
        self.assertEqual(len(fake.calls), 2)
