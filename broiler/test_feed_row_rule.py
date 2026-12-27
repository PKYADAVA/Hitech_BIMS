"""The Feed Summary row rule exists in three places — the server, the phone and
the web panel. These tests hold the server and the web panel to the same
vectors the phone's Jest suite uses (mobile/src/domain/feedSummaryVectors.json),
so a change to one that is not made to the others fails here.
"""
import json
import re
import shutil
import subprocess
from decimal import Decimal as D
from pathlib import Path

from django.test import SimpleTestCase

from broiler.services import feed_requirement as fr

ROOT = Path(__file__).resolve().parent.parent
VECTORS = json.loads((ROOT / "mobile/src/domain/feedSummaryVectors.json").read_text(encoding="utf-8"))["cases"]
PANEL = ROOT / "broiler/templates/broiler/_feed_plan_panel.html"


class ServerRuleTests(SimpleTestCase):
    def test_every_vector(self):
        for c in VECTORS:
            i = c["in"]
            r = fr.row_position(i["required"], i["fed"], i["balance"], i["future"], i["live"],
                                i.get("lost", 0), i.get("typed", 0), i.get("sibling", 0),
                                i.get("carry", 0))
            self.assertAlmostEqual(float(r["to_feed"]), c["out"]["to_feed"], places=2, msg=c["name"])
            self.assertAlmostEqual(float(r["dispatch"]), c["out"]["dispatch"], places=2, msg=c["name"])
            for key in ("carry_out", "extra"):
                if key in c["out"]:
                    self.assertAlmostEqual(float(r[key]), c["out"][key], places=2, msg=c["name"] + " " + key)

    def test_shares_across_batches_sum_to_the_farm_dispatch(self):
        a = fr.row_position(990.4, 0, 600, 0.1, 100, sibling_to_feed=400)
        b = fr.row_position(400, 0, 600, 0.1, 100, sibling_to_feed=990.4)
        self.assertEqual((a["dispatch"] + b["dispatch"]).quantize(D("0.0001")), D("790.4000"))


class WebPanelRuleTests(SimpleTestCase):
    def test_the_panels_copy_of_the_rule_gives_the_same_answers(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        src = PANEL.read_text(encoding="utf-8")
        m = re.search(r"// FEED-ROW-RULE-BEGIN(.*?)// FEED-ROW-RULE-END", src, re.S)
        self.assertIsNotNone(m, "rule markers missing from _feed_plan_panel.html")
        script = m.group(1) + "\nconst cases = " + json.dumps(VECTORS) + """;
console.log(JSON.stringify(cases.map(c => { const r = feedRowPosition(c.in); return [r.toFeed, r.dispatch, r.carryOut, r.extra]; })));
"""
        out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        got = json.loads(out.stdout)
        for c, (to_feed, dispatch, carry_out, extra) in zip(VECTORS, got):
            self.assertAlmostEqual(to_feed, c["out"]["to_feed"], places=2, msg=c["name"])
            self.assertAlmostEqual(dispatch, c["out"]["dispatch"], places=2, msg=c["name"])
            if "carry_out" in c["out"]:
                self.assertAlmostEqual(carry_out, c["out"]["carry_out"], places=2, msg=c["name"])
                self.assertAlmostEqual(extra, c["out"]["extra"], places=2, msg=c["name"])
