"""The day's figures on a Daily Record: age, birds before and after, other bird changes and the feed already
recorded. What matters is that they agree with what posting then does."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import Group
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from layer import workflow
from layer.models import (LayerBirdTransfer, LayerDailyRecord, LayerFarm, LayerFeedConsumption, LayerShed,
                          LayerShedAccess)
from layer.tests.factories import housed_world, plain_user, post
from user.models import GroupTabPermission

PLACED = date(2026, 3, 2)          # 6,000 birds into Shed A
DAY = date(2026, 3, 11)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.w = housed_world(feed_kg=5000)
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)

    def ask(self, pk=None, key="daily_record", **fields):
        body = {"date": DAY.isoformat(), "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk,
                "mortality": "0", "culls": "0", **fields}
        url = reverse("layer_narration_preview", args=[key]) + (f"?pk={pk}" if pk else "")
        reply = self.client.post(url, body)
        self.assertEqual(reply.status_code, 200, reply.content)
        return reply.json()

    def day(self, **kw):
        return self.ask(**kw).get("context")

    @staticmethod
    def items(context):
        return {label: value for label, value, _ in context["items"]}

    def record(self, day=DAY, dead=0, culls=0, posted=True, shed=None):
        made = LayerDailyRecord.objects.create(date=day, flock=self.w["flock"], shed=shed or self.w["shed_a"],
                                               mortality=dead, culls=culls)
        return post(made, self.admin) if posted else made

    def feed(self, kg, day=DAY, posted=True):
        made = LayerFeedConsumption.objects.create(date=day, flock=self.w["flock"], shed=self.w["shed_a"],
                                                   item=self.w["feed"], quantity_kg=Decimal(str(kg)))
        return post(made, self.admin) if posted else made

    def move(self, birds, day=DAY, dead=0):
        return post(LayerBirdTransfer.objects.create(
            date=day, flock=self.w["flock"], from_shed=self.w["shed_a"], to_shed=self.w["shed_b"],
            quantity=birds, dead_in_transit=dead), self.admin)

    def user_with(self, *tabs, sheds=None, name="clerk", **rights):
        group = Group.objects.create(name=f"{name} group")
        GroupTabPermission.objects.create(group=group, tab_code="layer_dashboard", can_view=True)
        for tab in tabs:
            GroupTabPermission.objects.create(group=group, tab_code=tab, can_view=True, **rights)
        if sheds is not None:
            LayerShedAccess.objects.create(group=group).sheds.set(sheds)
        user = plain_user(name, [group])
        self.client.force_login(user)
        cache.clear()
        return user


class BirdFigureTests(Base):
    def test_a_new_entry_shows_the_age_and_the_birds_before_and_after(self):
        self.record(day=DAY - timedelta(days=1), dead=21)
        got = self.day(mortality="7", culls="3")
        self.assertEqual(got["title"], f"{self.w['flock'].name} in Shed A, {self.w['farm'].name}")
        shown = self.items(got)
        # this flock has no hatch date of its own, so its age counts from the placement on 2 March
        self.assertEqual(shown["Age"], "1 week")
        self.assertEqual((shown["Opening birds"], shown["Other bird changes this day"],
                          shown["Closing birds after this entry"]), ("5,979", "none", "5,969"))

    def test_the_age_is_the_age_on_the_entrys_day(self):
        self.assertEqual(self.items(self.day(date=date(2026, 3, 16).isoformat()))["Age"], "2 weeks")
        self.assertEqual(self.items(self.day(date=date(2026, 3, 15).isoformat()))["Age"], "1 week")
        self.assertEqual(self.items(self.day(date=PLACED.isoformat()))["Age"], "0 weeks")

    def test_nothing_is_shown_until_the_date_flock_and_shed_are_chosen(self):
        for blank in ("date", "flock", "shed"):
            self.assertIsNone(self.day(**{blank: ""}), blank)
        self.assertIsNone(self.day(date=(date.today() + timedelta(days=3)).isoformat()))

    def test_birds_placed_that_day_are_a_change_not_part_of_the_opening(self):
        shown = self.items(self.day(date=PLACED.isoformat(), mortality="5"))
        self.assertEqual((shown["Opening birds"], shown["Other bird changes this day"],
                          shown["Closing birds after this entry"]), ("0", "Placement +6,000", "5,995"))

    def test_a_move_shows_with_its_direction_and_a_cancelled_one_does_not(self):
        move = self.move(600)
        self.assertEqual(self.items(self.day())["Other bird changes this day"], "Transfer -600")
        there = self.items(self.day(shed=self.w["shed_b"].pk))
        self.assertEqual((there["Opening birds"], there["Other bird changes this day"],
                          there["Closing birds after this entry"]), ("0", "Transfer +600", "600"))
        workflow.transition(move, "cancel", self.admin, reason="Wrong shed")
        self.assertEqual(self.items(self.day())["Other bird changes this day"], "none")

    def test_birds_that_died_on_the_way_to_another_farm_show_where_they_arrived(self):
        other = LayerFarm.objects.create(name="Green Valley", branch=self.w["branch"])
        there = LayerShed.objects.create(farm=other, name="Shed G", capacity=8000)
        post(LayerBirdTransfer.objects.create(date=DAY, flock=self.w["flock"], from_shed=self.w["shed_a"],
                                              to_shed=there, quantity=600, dead_in_transit=3), self.admin)
        shown = self.items(self.day(shed=there.pk, mortality="1"))
        self.assertEqual((shown["Other bird changes this day"], shown["Closing birds after this entry"]),
                         ("Transfer +600, Died on the way -3", "596"))

    def test_the_closing_shown_is_the_closing_the_posted_entry_has(self):
        self.move(600)
        shown = self.items(self.day(mortality="12", culls="4"))
        made = self.record(dead=12, culls=4)
        self.assertEqual(shown["Closing birds after this entry"], f"{made.closing_birds:,}")
        self.assertEqual(shown["Opening birds"], f"{made.opening_birds:,}")

    def test_correcting_a_posted_entry_does_not_count_its_own_birds_twice(self):
        made = self.record(dead=40)
        shown = self.items(self.day(pk=made.pk, mortality="25"))
        self.assertEqual((shown["Opening birds"], shown["Other bird changes this day"],
                          shown["Closing birds after this entry"]), ("6,000", "none", "5,975"))
        # moved to a later day, its old birds are not part of that day's opening either
        later = self.items(self.day(pk=made.pk, date=(DAY + timedelta(days=2)).isoformat(), mortality="40"))
        self.assertEqual((later["Opening birds"], later["Closing birds after this entry"]), ("6,000", "5,960"))


class TooManyBirdsTests(Base):
    def refused(self, got):
        return [note for note in got["notes"] if note["problem"] and "can be taken off" in note["text"]]

    def test_the_limit_shown_is_exactly_what_posting_accepts(self):
        # a later day has already removed most of the birds: this day held 6,000, but only 1,000 can still go
        self.record(day=DAY + timedelta(days=1), dead=5000)
        fine = self.day(mortality="1000")
        self.assertEqual(self.items(fine)["Closing birds after this entry"], "5,000")
        self.assertFalse(self.refused(fine))
        over = self.day(mortality="1000", culls="1")
        self.assertEqual(self.items(over)["Closing birds after this entry"], "not enough birds")
        self.assertIn(["Closing birds after this entry", "not enough birds", True], over["items"])
        self.assertIn("Only 1,000 birds", self.refused(over)[0]["text"])
        draft = self.record(dead=1000, culls=1, posted=False)
        with self.assertRaisesMessage(ValidationError, "cannot be removed"):
            post(draft, self.admin)
        LayerDailyRecord.objects.filter(pk=draft.pk).update(culls=0)      # exactly the limit shown
        posted = workflow.transition(LayerDailyRecord.objects.get(pk=draft.pk), "post", self.admin)
        self.assertEqual(posted.status, "posted")

    def test_a_shed_without_the_flock_can_lose_nothing(self):
        got = self.day(shed=self.w["shed_b"].pk, mortality="1")
        self.assertIn("Only 0 birds", self.refused(got)[0]["text"])

    def test_a_second_entry_for_the_day_is_pointed_out_with_a_link(self):
        first = self.record(dead=2)
        notes = self.day()["notes"]
        self.assertEqual([(n["url"], n["problem"]) for n in notes],
                         [(reverse("layer_daily_record_detail", args=[first.pk]), True)])
        self.assertIn(f"{first} already covers", notes[0]["text"])
        self.assertEqual(self.day(pk=first.pk)["notes"], [])           # its own correction is not a second one


class FeedTests(Base):
    def test_the_days_feed_is_listed_and_only_posted_kilograms_are_added_up(self):
        posted, draft = self.feed(877), self.feed(20, posted=False)
        workflow.transition(self.feed(300), "cancel", self.admin, reason="Typed twice")
        self.feed(50, day=DAY - timedelta(days=1))
        got = self.day()
        self.assertEqual(self.items(got)["Feed this day"], "877.00 kg posted, 1 not posted")
        self.assertEqual([(n["text"], n["url"]) for n in got["notes"]], [
            (f"Feed {posted}: 877.00 kg (Posted)", reverse("layer_feed_consumption_detail", args=[posted.pk])),
            (f"Feed {draft}: 20.00 kg (Draft)", reverse("layer_feed_consumption_detail", args=[draft.pk]))])

    def test_a_day_without_feed_says_so(self):
        self.assertEqual(self.items(self.day())["Feed this day"], "none recorded")

    def test_feed_is_left_out_for_someone_who_may_not_see_feed_entries(self):
        self.feed(877)
        self.user_with("layer_daily_record_list", can_add=True)
        got = self.day()
        self.assertNotIn("Feed this day", self.items(got))
        self.assertEqual(got["notes"], [])
        self.assertEqual(self.items(got)["Opening birds"], "6,000")


class AccessTests(Base):
    def test_a_shed_outside_the_users_list_shows_nothing(self):
        self.move(600)                                    # the flock is in both sheds
        self.user_with("layer_daily_record_list", sheds=[self.w["shed_b"]], can_add=True)
        self.assertIsNone(self.day())
        self.assertIsNotNone(self.day(shed=self.w["shed_b"].pk))

    def test_looking_at_the_register_is_not_enough(self):
        self.user_with("layer_daily_record_list")
        self.assertNotIn("context", self.ask())

    def test_other_entry_types_get_no_day_figures(self):
        self.assertNotIn("context", self.ask(key="feed_consumption", item=self.w["feed"].pk, quantity_kg="5"))


class PageTests(Base):
    def test_the_form_has_the_strip_just_above_the_dead_box(self):
        html = self.client.get(reverse("layer_daily_record_add")).content.decode()
        self.assertEqual(html.count('id="layer-context-box"'), 1)
        self.assertLess(html.index('id="id_shed"'), html.index('id="layer-context-box"'))
        self.assertLess(html.index('id="layer-context-box"'), html.index('id="id_mortality"'))
        other = self.client.get(reverse("layer_feed_consumption_add")).content.decode()
        self.assertNotIn('id="layer-context-box"', other)

    def test_the_record_page_shows_the_age_the_days_changes_and_the_feed(self):
        self.move(600)
        feed = self.feed(877)
        made = self.record(dead=2)
        reply = self.client.get(reverse("layer_daily_record_detail", args=[made.pk]))
        shown = self.items(reply.context["day"])
        self.assertEqual(sorted(shown), ["Age", "Feed this day", "Other bird changes this day"])
        self.assertEqual((shown["Other bird changes this day"], shown["Feed this day"]),
                         ("Transfer -600", "877.00 kg posted"))
        self.assertContains(reply, reverse("layer_feed_consumption_detail", args=[feed.pk]))
        self.assertContains(reply, "layer-day")

    def test_an_entry_waiting_to_be_posted_says_what_it_will_leave(self):
        draft = self.record(dead=5, culls=1, posted=False)
        url = reverse("layer_daily_record_detail", args=[draft.pk])
        self.assertEqual(self.items(self.client.get(url).context["day"])["Closing birds once posted"], "5,994")
        posted = post(draft, self.admin)
        self.assertEqual(posted.closing_birds, 5994)                   # what it said it would leave
        self.assertNotIn("Closing birds once posted", self.items(self.client.get(url).context["day"]))

    def test_a_draft_that_cannot_be_posted_says_so_on_its_page(self):
        draft = self.record(dead=6001, posted=False)
        reply = self.client.get(reverse("layer_daily_record_detail", args=[draft.pk]))
        self.assertIn(["Closing birds once posted", "not enough birds", True], reply.context["day"]["items"])
        self.assertContains(reply, 'fw-semibold text-danger">not enough birds')

    def test_a_change_made_by_a_page_script_reaches_the_preview(self):
        """A shed list refilled for another flock is announced with jQuery, which a plain listener misses."""
        html = self.client.get(reverse("layer_daily_record_add")).content.decode()
        self.assertIn('window.jQuery(form).on("change", later)', html)

    def test_another_records_page_has_no_day_card(self):
        feed = self.feed(10)
        reply = self.client.get(reverse("layer_feed_consumption_detail", args=[feed.pk]))
        self.assertIsNone(reply.context["day"])
        self.assertNotContains(reply, "card mb-3 layer-day")
