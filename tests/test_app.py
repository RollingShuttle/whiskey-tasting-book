"""
test_app.py — the local server, in isolation.

    python tests/test_app.py

Runs against Flask's test client. The journal is a throwaway temp directory and the collection is
a tiny fixture snapshot, so this touches no OneDrive folder and never opens the 147 MB master. The
snapshot-only hot path is proven by pointing the master override at a path that does not exist and
confirming the spirit list still loads.
"""

# Run straight from the shell, only tests/ is on the path; discovered from the repo root, only
# the root is. Put all three where imports can find them so both ways of running behave alike.
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT), str(ROOT / "tools")]

import json
import re
import shutil
import tempfile
import types
import unittest
from unittest import mock

import app as app_mod
import rubric as rubric_mod
import store as store_mod
from test_rubric import EXAMPLE_CARD

# Synthetic fixtures — invented bottles, not the real collection. The server logic under test does
# not care what the values are, only their shape, so nothing real needs to live in the repo.
FIXTURE_SNAPSHOT = {
    "generated_from": "fixture",
    "counts": {"Bottle": 1, "Sample": 1},
    "next_code": {"Bottle": "B-145", "Sample": "S-210"},
    "first_empty_row": {"Bottle": 153, "Sample": 218},
    "spirits": [
        {"_sheet": "Bottle", "_row": 26, "code": "B-18", "distillery": "Example Distillery",
         "name": "Single Barrel", "type": "Bourbon", "region": "America", "age": None,
         "age_label": "NAS", "proof": 100.0, "abv": 50.0, "size_ml": 750.0, "paid": 100.0,
         "conc_ratio": 1.15, "entry_proof": 125.0, "proof_diff": -25.0,
         "status": "Opened", "rarity": "Uncommon"},
        {"_sheet": "Sample", "_row": 9, "code": "S-1", "distillery": "Sample Co",
         "name": "Test Rye", "type": "Rye", "region": "Scotland", "proof": 120.0,
         "abv": 60.0, "sizeoz": 1.0, "age": 8.0, "conc_ratio": 0.95},
    ],
}


class AppCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="app-test-"))
        self.snap = self.tmp / "collection.json"
        self.snap.write_text(json.dumps(FIXTURE_SNAPSHOT), encoding="utf-8")
        self.app = app_mod.create_app(
            "config.yaml",
            app_folder=str(self.tmp / "journal"),
            snapshot_path=str(self.snap),
            master="Z:/nonexistent/Whiskey Collection.xlsx",   # must never be opened on hot paths
            rollup=str(self.tmp / "Whiskey Tastings.xlsx"),
            backups=str(self.tmp / "backups"),
        )
        self.book = self.tmp / "Whiskey Tastings.xlsx"
        self.c = self.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _post(self, payload):
        return self.c.post("/api/tasting", json=payload)


class TestConfig(AppCase):
    def test_config_is_the_full_rubric(self):
        cfg = self.c.get("/api/config").get_json()
        cats = cfg["rubric"]["categories"]
        self.assertEqual(len(cats), 10)
        self.assertEqual({c["key"]: c["max"] for c in cats}["flavor"], 20)
        self.assertEqual({c["key"]: c["max"] for c in cats}["aesthetics"], 5)
        self.assertEqual(cfg["rubric"]["max_total"], 100)

    def test_question_text_travels_for_the_tooltips(self):
        cats = self.c.get("/api/config").get_json()["rubric"]["categories"]
        aroma = next(c for c in cats if c["key"] == "aroma")
        self.assertIn("nose", aroma["question"].lower())
        self.assertTrue(all(c["question"] for c in cats), "every row needs its ? text")

    def test_bands_and_medal_colors(self):
        cfg = self.c.get("/api/config").get_json()
        bands = {b["name"]: b["min"] for b in cfg["rubric"]["bands"]}
        self.assertEqual(bands["Diamond"], 90)
        self.assertEqual(bands["No Medal"], 0)
        self.assertIn("Diamond", cfg["medal_colors"])


class TestSpirits(AppCase):
    def test_spirit_list_comes_from_the_snapshot(self):
        data = self.c.get("/api/spirits").get_json()
        self.assertEqual(data["count"], 2)
        codes = {s["code"] for s in data["spirits"]}
        self.assertEqual(codes, {"B-18", "S-1"})

    def test_derived_fields_are_added(self):
        spirits = {s["code"]: s for s in self.c.get("/api/spirits").get_json()["spirits"]}
        b = spirits["B-18"]
        self.assertEqual(b["display_name"], "Example Distillery Single Barrel")
        # 750 ml -> 25.36 oz; 100.00 / 25.36 = 3.94/oz
        self.assertAlmostEqual(b["value_per_oz"], round(100.0 / (750 / app_mod.ML_PER_OZ), 2), places=2)
        self.assertIsNone(spirits["S-1"].get("value_per_oz"))   # no paid on a sample

    def test_hot_path_never_needs_the_master(self):
        """The master override points at a missing file; spirits must still load from the snapshot."""
        self.assertEqual(self.c.get("/api/spirits").status_code, 200)

    def test_unknown_spirit_is_404(self):
        self.assertEqual(self.c.get("/api/spirit/B-999").status_code, 404)

    def test_spirit_detail_has_empty_career_before_any_tasting(self):
        d = self.c.get("/api/spirit/B-18").get_json()
        self.assertEqual(d["spirit"]["code"], "B-18")
        self.assertEqual(d["career"]["n"], 0)
        self.assertEqual(d["sittings"], [])


class TestSubmit(AppCase):
    def test_buffalo_trace_scores_66_bronze_and_persists(self):
        r = self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD,
                        "notes": {"aroma": "caramel"}, "overall_notes": "solid daily pour",
                        "date": "2026-09-08"})
        self.assertEqual(r.status_code, 201)
        body = r.get_json()
        self.assertEqual(body["tasting"]["total"], 66)
        self.assertEqual(body["tasting"]["medal"], "Bronze")
        self.assertEqual(body["next_band"], ["Silver", 4])
        # overall note rides under the reserved key so store.py stays a single notes dict
        self.assertEqual(body["tasting"]["notes"]["overall"], "solid daily pour")

        career = self.c.get("/api/spirit/B-18").get_json()["career"]
        self.assertEqual(career["n"], 1)
        self.assertEqual(career["mean_total"], 66)

    def test_invalid_card_is_rejected_and_nothing_is_written(self):
        r = self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD, flavor=21)})
        self.assertEqual(r.status_code, 400)
        self.assertTrue(any("Flavor" in p for p in r.get_json()["problems"]))
        self.assertEqual(self.c.get("/api/spirit/B-18").get_json()["career"]["n"], 0)

    def test_a_zero_is_a_score_not_a_gap(self):
        """0 is the bottom of every category, not "unscored". A card carrying one is complete,
        counts, and totals what it totals."""
        r = self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD, aesthetics=0)})
        self.assertEqual(r.status_code, 201, r.get_json())
        self.assertEqual(r.get_json()["tasting"]["total"],
                         sum(EXAMPLE_CARD.values()) - EXAMPLE_CARD["aesthetics"])
        self.assertEqual(self.c.get("/api/spirit/B-18").get_json()["career"]["n"], 1)

    def test_a_card_of_nothing_but_zeros_is_still_a_card(self):
        r = self._post({"spirit_id": "B-18", "scores": {k: 0 for k in EXAMPLE_CARD}})
        self.assertEqual(r.status_code, 201, r.get_json())
        self.assertEqual(r.get_json()["tasting"]["total"], 0)

    def test_a_draft_keeps_its_zeros(self):
        """The draft path drops None so a half-filled card can be saved; 0 is not None."""
        r = self._post({"spirit_id": "B-18", "status": "draft",
                        "scores": {"aroma": 0, "flavor": None}})
        self.assertEqual(r.status_code, 201, r.get_json())
        scores = r.get_json()["tasting"]["scores"]
        self.assertEqual(scores["aroma"], 0)
        self.assertNotIn("flavor", scores)

    def test_fractional_score_is_rejected(self):
        r = self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD, aroma=8.5)})
        self.assertEqual(r.status_code, 400)

    def test_missing_spirit_id_is_rejected(self):
        self.assertEqual(self._post({"scores": EXAMPLE_CARD}).status_code, 400)

    def test_an_encounter_code_can_be_scored_even_though_it_is_not_in_the_catalog(self):
        r = self._post({"spirit_id": "X-1", "scores": EXAMPLE_CARD,
                        "venue": "Bar", "pour_price": 30, "pour_size_oz": 1.5})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.get_json()["tasting"]["spirit_id"], "X-1")


class TestSessions(AppCase):
    def _new_session(self, **kw):
        r = self.c.post("/api/session", json=dict({"title": "Thursday flight"}, **kw))
        self.assertEqual(r.status_code, 201)
        return r.get_json()["session"]

    def test_a_flight_is_created_and_listed(self):
        s = self._new_session(location="Home", blind=True)
        self.assertTrue(s["session_id"].startswith("F-"))
        listed = self.c.get("/api/sessions").get_json()["sessions"]
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["title"], "Thursday flight")
        self.assertEqual(listed[0]["pours"], 0)

    def test_an_empty_flight_starts_at_position_one(self):
        sid = self._new_session()["session_id"]
        d = self.c.get(f"/api/session/{sid}").get_json()
        self.assertEqual(d["pours"], [])
        self.assertEqual(d["next_flight_pos"], 1)

    def test_pours_link_to_the_flight_and_carry_their_spirit(self):
        sid = self._new_session()["session_id"]
        r = self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD,
                        "session_id": sid, "flight_pos": 1})
        self.assertEqual(r.status_code, 201)

        d = self.c.get(f"/api/session/{sid}").get_json()
        self.assertEqual(len(d["pours"]), 1)
        self.assertEqual(d["pours"][0]["flight_pos"], 1)
        self.assertEqual(d["pours"][0]["spirit"]["display_name"],
                         "Example Distillery Single Barrel")
        self.assertEqual(d["next_flight_pos"], 2)
        self.assertEqual(self.c.get("/api/sessions").get_json()["sessions"][0]["pours"], 1)

    def test_pours_come_back_in_flight_order(self):
        sid = self._new_session()["session_id"]
        self._post({"spirit_id": "S-1", "scores": EXAMPLE_CARD, "session_id": sid, "flight_pos": 2})
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD, "session_id": sid, "flight_pos": 1})
        pours = self.c.get(f"/api/session/{sid}").get_json()["pours"]
        self.assertEqual([p["flight_pos"] for p in pours], [1, 2])
        self.assertEqual([p["spirit_id"] for p in pours], ["B-18", "S-1"])

    def test_a_string_flight_pos_is_coerced_to_an_int(self):
        """Sorting pours would break comparing '2' against 1."""
        sid = self._new_session()["session_id"]
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD,
                    "session_id": sid, "flight_pos": "3"})
        pours = self.c.get(f"/api/session/{sid}").get_json()["pours"]
        self.assertEqual(pours[0]["flight_pos"], 3)

    def test_amending_a_flight_writes_a_new_revision(self):
        s = self._new_session()
        r = self.c.post("/api/session", json={"session_id": s["session_id"],
                                              "title": "Barrel picks", "blind": True})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.get_json()["session"]["revision"], 2)
        listed = self.c.get("/api/sessions").get_json()["sessions"]
        self.assertEqual(len(listed), 1, "only the highest revision is live")
        self.assertEqual(listed[0]["title"], "Barrel picks")
        self.assertTrue(listed[0]["blind"])

    def test_unknown_session_is_404(self):
        self.assertEqual(self.c.get("/api/session/F-20260101-000000-dead").status_code, 404)

    def test_a_standalone_pour_joins_no_flight(self):
        sid = self._new_session()["session_id"]
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})      # no session_id
        self.assertEqual(self.c.get(f"/api/session/{sid}").get_json()["pours"], [])


class TestTableView(AppCase):
    def _journal(self):
        return store_mod.Journal(self.tmp / "journal", rubric_mod.load_rubric()).ensure()

    def _collection(self):
        r = self.c.get("/api/table/collection")
        self.assertEqual(r.status_code, 200)
        return r.get_json()

    def _by_code(self):
        return {r["code"]: r for r in self._collection()["rows"]}

    def test_collection_table_has_a_row_per_spirit_and_a_column_contract(self):
        d = self._collection()
        self.assertEqual({r["code"] for r in d["rows"]}, {"B-18", "S-1"})
        for c in d["columns"]:
            self.assertTrue(c["key"] and c["label"] and c["type"])
            self.assertIn("default", c)

    def test_an_unscored_spirit_has_no_career(self):
        row = self._by_code()["B-18"]
        self.assertIsNone(row["career_score"])
        self.assertIsNone(row["medal"])
        self.assertEqual(row["n"], 0)

    def test_scoring_fills_in_the_career_columns(self):
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})
        row = self._by_code()["B-18"]
        self.assertEqual(row["career_score"], 66)
        self.assertEqual(row["medal"], "Bronze")
        self.assertEqual(row["n"], 1)
        self.assertEqual((row["worst"], row["best"]), (66, 66))

    def test_the_two_columns_the_spreadsheet_cannot_do(self):
        """$ / oz and score / $ — SPEC.md §4.3, §10."""
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})
        row = self._by_code()["B-18"]
        self.assertAlmostEqual(row["value_per_oz"],
                               round(100.0 / (750 / app_mod.ML_PER_OZ), 2), places=2)
        self.assertAlmostEqual(row["score_per_dollar"], round(66 / 100.0, 3), places=3)
        self.assertIsNone(self._by_code()["S-1"]["value_per_oz"])     # no paid on a sample

    def test_the_workbook_ratios_travel_to_both_tables(self):
        """Conc. Ratio and Proof Diff are the workbook's own columns. The row builders copy
        fields by name, so a column declared without being copied would render as a dash for
        ever — this checks the value, not the header."""
        for columns in (app_mod.COLLECTION_COLUMNS, app_mod.TASTING_COLUMNS):
            keys = [c["key"] for c in columns]
            self.assertIn("conc_ratio", keys)
            self.assertIn("proof_diff", keys)
        row = self._by_code()["B-18"]
        self.assertEqual((row["conc_ratio"], row["proof_diff"]), (1.15, -25.0))
        self.assertIsNone(self._by_code()["S-1"]["proof_diff"], "the fixture sample has none")
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})
        sitting = self.c.get("/api/table/tastings").get_json()["rows"][0]
        self.assertEqual((sitting["conc_ratio"], sitting["proof_diff"]), (1.15, -25.0))

    def test_career_is_the_mean_of_sittings_not_the_last_one(self):
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})                     # 66
        self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD, flavor=16)})    # 70
        row = self._by_code()["B-18"]
        self.assertEqual(row["n"], 2)
        self.assertEqual(row["career_score"], 68.0)
        self.assertEqual((row["worst"], row["best"]), (66, 70))

    def test_an_excluded_sitting_is_listed_but_does_not_count(self):
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})
        self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD, flavor=20),
                    "include_in_average": False})
        rows = self.c.get("/api/table/tastings").get_json()["rows"]
        self.assertEqual(sorted(r["counted"] for r in rows), ["no", "yes"])
        row = self._by_code()["B-18"]
        self.assertEqual((row["n"], row["n_total"]), (1, 2))
        self.assertEqual(row["career_score"], 66)

    def test_encounters_sit_alongside_owned_bottles(self):
        j = self._journal()
        j.write_encounter(name="Bar Pour", distillery="Somewhere")
        j.assign_encounter_codes()
        by = self._by_code()
        self.assertIn("X-1", by)
        self.assertFalse(by["X-1"]["owned"])
        self.assertTrue(by["B-18"]["owned"])
        self.assertEqual(by["X-1"]["display_name"], "Somewhere Bar Pour")
        self.assertEqual(by["X-1"]["source"], "Encounter")

    def test_a_linked_encounter_stops_being_its_own_row(self):
        j = self._journal()
        e = j.write_encounter(name="Later Bought", distillery="Somewhere")
        j.assign_encounter_codes()
        path = self.tmp / "journal" / "encounters" / f"{e['encounter_uid']}.json"
        rec = json.loads(path.read_text(encoding="utf-8"))
        rec["linked_bottle_code"] = "B-18"
        path.write_text(json.dumps(rec), encoding="utf-8")
        self.assertNotIn(rec["code"], {r["code"] for r in self._collection()["rows"]})

    def test_tastings_table_has_a_row_per_sitting_with_pour_economics(self):
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD,
                    "venue": "Bar", "pour_price": 30, "pour_size_oz": 1.5})
        d = self.c.get("/api/table/tastings").get_json()
        self.assertEqual(len(d["rows"]), 1)
        row = d["rows"][0]
        self.assertEqual(row["total"], 66)
        self.assertEqual(row["medal"], "Bronze")
        self.assertEqual(row["venue"], "Bar")
        self.assertEqual(row["value_per_oz"], 20.0)              # 30 / 1.5
        self.assertEqual(row["display_name"], "Example Distillery Single Barrel")
        self.assertEqual(row["counted"], "yes")

    def test_a_flight_pour_carries_its_session_and_position(self):
        sid = self.c.post("/api/session", json={"title": "F"}).get_json()["session"]["session_id"]
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD,
                    "session_id": sid, "flight_pos": 2})
        row = self.c.get("/api/table/tastings").get_json()["rows"][0]
        self.assertEqual(row["session_id"], sid)
        self.assertEqual(row["flight_pos"], 2)


class TestCompare(AppCase):
    def _cmp(self, query):
        r = self.c.get(f"/api/compare?{query}")
        return r.status_code, r.get_json()

    def test_career_mode_is_the_default(self):
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})
        self._post({"spirit_id": "S-1", "scores": dict(EXAMPLE_CARD, flavor=18)})
        code, d = self._cmp("codes=B-18,S-1")
        self.assertEqual(code, 200)
        self.assertEqual([i["key"] for i in d["items"]], ["B-18", "S-1"])
        self.assertTrue(all(i["mode"] == "career" for i in d["items"]))
        by = {i["key"]: i for i in d["items"]}
        self.assertEqual(by["B-18"]["total"], 66)
        self.assertEqual(by["S-1"]["total"], 72)
        self.assertEqual(by["B-18"]["label"], "Example Distillery Single Barrel")

    def test_career_scores_are_means_carrying_their_range(self):
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})                    # flavor 12
        self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD, flavor=16)})   # flavor 16
        item = self._cmp("codes=B-18")[1]["items"][0]
        self.assertEqual(item["n"], 2)
        self.assertEqual(item["total"], 68.0)
        self.assertEqual(item["scores"]["flavor"], 14.0)
        self.assertEqual(item["ranges"]["flavor"], [12, 16])
        self.assertEqual(item["ranges"]["aroma"], [8, 8])

    def test_each_axis_carries_its_own_maximum_and_the_leader(self):
        """Flavor/20 must read at the same visual scale as Balance/10 (SPEC.md §10)."""
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})                   # flavor 12
        self._post({"spirit_id": "S-1", "scores": dict(EXAMPLE_CARD, flavor=18)})   # flavor 18
        axes = {a["key"]: a for a in self._cmp("codes=B-18,S-1")[1]["axes"]}
        self.assertEqual(axes["flavor"]["max"], 20)
        self.assertEqual(axes["aesthetics"]["max"], 5)
        self.assertEqual(axes["flavor"]["leader"], "S-1")
        self.assertEqual(axes["flavor"]["spread"], 6)
        self.assertIsNone(axes["aroma"]["leader"], "a tied axis has no leader")
        self.assertEqual(axes["aroma"]["spread"], 0)

    def test_five_cards_are_fine(self):
        """Four was the old limit, and it made a flight of five impossible to look at — the one
        case where the number of cards is not chosen by hand."""
        self.assertEqual(self._cmp("codes=B-18,S-1,B-18,S-1,B-18")[0], 200)

    def test_there_is_still_an_upper_bound(self):
        """Not to protect the answer, but to stop a stray request drawing something unreadable."""
        import app as app_mod
        too_many = ",".join(["B-18"] * (app_mod.COMPARE_MAX + 1))
        status, body = self._cmp("codes=" + too_many)
        self.assertEqual(status, 400)
        self.assertIn(str(app_mod.COMPARE_MAX), body["error"])

    def test_a_flight_of_six_can_be_compared(self):
        """The case this was blocking. A flight is however many pours it had."""
        j = store_mod.Journal(self.tmp / "journal", rubric_mod.load_rubric()).ensure()
        sess = j.write_session(title="Six", date="2026-09-12")
        for i in range(6):
            j.write_tasting(spirit_id="B-18" if i % 2 else "S-1",
                            session_id=sess["session_id"], flight_pos=i + 1,
                            scores=dict(EXAMPLE_CARD))
        status, body = self._cmp("session=" + sess["session_id"])
        self.assertEqual(status, 200, body)
        self.assertEqual(len(body["items"]), 6)

    def test_nothing_to_compare_is_rejected(self):
        self.assertEqual(self._cmp("")[0], 400)

    def test_unknown_code_is_404(self):
        self.assertEqual(self._cmp("codes=B-999")[0], 404)

    def test_pinning_a_flight_compares_its_pours(self):
        sid = self.c.post("/api/session",
                          json={"title": "Head to head"}).get_json()["session"]["session_id"]
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD,
                    "session_id": sid, "flight_pos": 1})
        self._post({"spirit_id": "S-1", "scores": dict(EXAMPLE_CARD, flavor=18),
                    "session_id": sid, "flight_pos": 2})
        code, d = self._cmp(f"session={sid}")
        self.assertEqual(code, 200)
        self.assertEqual(len(d["items"]), 2)
        self.assertTrue(all(i["mode"] == "sitting" for i in d["items"]))
        self.assertEqual([i["code"] for i in d["items"]], ["B-18", "S-1"])
        self.assertEqual(d["items"][0]["total"], 66)

    def test_unknown_session_is_404(self):
        self.assertEqual(self._cmp("session=F-20260101-000000-dead")[0], 404)

    def test_explicit_sittings_can_be_pinned(self):
        a = self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})
        b = self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD, flavor=16)})
        ids = [a.get_json()["tasting"]["tasting_id"], b.get_json()["tasting"]["tasting_id"]]
        code, d = self._cmp(f"tastings={ids[0]},{ids[1]}")
        self.assertEqual(code, 200)
        self.assertEqual(sorted(i["total"] for i in d["items"]), [66, 70])
        self.assertEqual(self._cmp("tastings=T-nope")[0], 404)

    def test_notes_come_from_the_latest_counted_sitting(self):
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD, "date": "2026-01-01",
                    "notes": {"aroma": "old note"}, "overall_notes": "old overall"})
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD, "date": "2026-06-01",
                    "notes": {"aroma": "fresh note"}, "overall_notes": "fresh overall"})
        item = self._cmp("codes=B-18")[1]["items"][0]
        self.assertEqual(item["notes"]["aroma"], "fresh note")
        self.assertEqual(item["overall_note"], "fresh overall")
        self.assertNotIn("overall", item["notes"], "the overall note is not a category")

    def test_an_unscored_spirit_compares_without_crashing(self):
        code, d = self._cmp("codes=B-18,S-1")
        self.assertEqual(code, 200)
        self.assertEqual(d["items"][0]["scores"], {})
        self.assertIsNone(d["items"][0]["total"])
        self.assertEqual(d["items"][0]["n"], 0)
        self.assertIsNone({a["key"]: a for a in d["axes"]}["aroma"]["leader"])


class TestQuickEntry(AppCase):
    """The phone lane, end to end through the server (SPEC.md §1.2)."""

    def write_quick(self, rows):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "Quick Entry"
        head = ["date", "display_name", "barrel_id", "nose", "palate", "finish", "notes"]
        ws.append(head)
        for r in rows:
            ws.append([r.get(h) for h in head])
        wb.save(self.book)
        wb.close()

    def test_typed_rows_are_listed_before_draining(self):
        self.write_quick([{"display_name": "B-18", "nose": "caramel"}])
        d = self.c.get("/api/quickentry").get_json()
        self.assertTrue(d["exists"])
        self.assertFalse(d["locked"])
        self.assertEqual(len(d["rows"]), 1)
        self.assertEqual(d["rows"][0]["nose"], "caramel")

    def test_no_workbook_yet_is_not_an_error(self):
        d = self.c.get("/api/quickentry").get_json()
        self.assertFalse(d["exists"])
        self.assertEqual(d["rows"], [])

    def test_draining_creates_drafts_and_clears_the_sheet(self):
        self.write_quick([{"date": "2026-09-08", "display_name": "B-18", "barrel_id": "F664",
                           "nose": "orange peel", "palate": "toffee", "finish": "long",
                           "notes": "revisit"}])
        r = self.c.post("/api/quickentry/drain")
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["counts"], {"read": 1, "drained": 1, "unmatched": 0})

        rows = self.c.get("/api/table/tastings").get_json()["rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["code"], "B-18")
        self.assertIsNone(rows[0]["total"], "a drained row has notes but no score yet")

        # the sheet was rewritten, so the same row cannot be drained twice
        self.assertEqual(self.c.get("/api/quickentry").get_json()["rows"], [])
        again = self.c.post("/api/quickentry/drain").get_json()
        self.assertEqual(again["counts"]["drained"], 0)

    def test_an_unmatched_row_stays_on_the_sheet_with_its_reason(self):
        self.write_quick([{"display_name": "Something Nobody Owns", "nose": "peat"},
                          {"display_name": "B-18", "nose": "caramel"}])
        body = self.c.post("/api/quickentry/drain").get_json()
        self.assertEqual(body["counts"], {"read": 2, "drained": 1, "unmatched": 1})

        left = self.c.get("/api/quickentry").get_json()["rows"]
        self.assertEqual(len(left), 1)
        self.assertEqual(left[0]["display_name"], "Something Nobody Owns")
        self.assertEqual(left[0]["nose"], "peat", "the typing is not lost")

    def test_a_draft_does_not_move_the_career_score(self):
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})
        self.write_quick([{"display_name": "B-18", "nose": "caramel"}])
        self.c.post("/api/quickentry/drain")
        row = {r["code"]: r for r in
               self.c.get("/api/table/collection").get_json()["rows"]}["B-18"]
        self.assertEqual(row["career_score"], 66)
        self.assertEqual(row["n"], 1)
        self.assertEqual(row["n_total"], 2, "the draft is visible but not counted")

    def test_draining_is_refused_while_excel_holds_the_workbook(self):
        self.write_quick([{"display_name": "B-18", "nose": "caramel"}])
        lock = self.book.with_name(f"~${self.book.name}")
        lock.write_bytes(b"")
        r = self.c.post("/api/quickentry/drain")
        self.assertEqual(r.status_code, 409)
        self.assertIn("open in Excel", r.get_json()["error"])
        self.assertEqual(self.c.get("/api/table/tastings").get_json()["rows"], [],
                         "nothing may be drained when the rewrite cannot follow")


class TestAnalysis(AppCase):
    """The questions the spreadsheet cannot answer (SPEC.md §4.5)."""

    def _get(self):
        r = self.c.get("/api/analysis")
        self.assertEqual(r.status_code, 200)
        return r.get_json()

    def test_an_empty_journal_analyses_to_nothing(self):
        d = self._get()
        self.assertEqual(d["points"], [])
        self.assertEqual(d["calibration"], [])
        self.assertEqual(d["counts"], {"scored": 0, "sittings": 0})

    def test_one_point_per_spirit_carrying_the_master_fields(self):
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})
        d = self._get()
        self.assertEqual(len(d["points"]), 1)
        p = d["points"][0]
        self.assertEqual(p["code"], "B-18")
        self.assertEqual(p["score"], 66)
        self.assertEqual(p["medal"], "Bronze")
        self.assertEqual(p["n"], 1)
        self.assertEqual((p["type"], p["region"]), ("Bourbon", "America"))
        self.assertEqual((p["paid"], p["proof"], p["conc_ratio"]), (100.0, 100.0, 1.15))
        self.assertIsNone(p["age"], "the fixture bottle is NAS")

    def test_points_use_the_career_score_not_the_last_sitting(self):
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})                    # 66
        self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD, flavor=16)})   # 70
        p = self._get()["points"][0]
        self.assertEqual((p["score"], p["n"]), (68.0, 2))

    def test_group_means_are_sorted_best_first(self):
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})                    # Bourbon 66
        self._post({"spirit_id": "S-1", "scores": dict(EXAMPLE_CARD, flavor=18)})    # Rye 72
        d = self._get()
        self.assertEqual([g["key"] for g in d["by_type"]], ["Rye", "Bourbon"])
        self.assertEqual([g["key"] for g in d["by_region"]], ["Scotland", "America"])
        rye = {g["key"]: g for g in d["by_type"]}["Rye"]
        self.assertEqual((rye["mean"], rye["spirits"], rye["sittings"]), (72, 1, 1))

    def test_calibration_is_one_mean_per_month_over_sittings(self):
        """This series measures the scorer, not the spirit — it is how grade drift shows up."""
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD, "date": "2026-01-15"})
        self._post({"spirit_id": "S-1", "scores": dict(EXAMPLE_CARD, flavor=16),
                    "date": "2026-01-20"})
        self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD, flavor=18),
                    "date": "2026-02-03"})
        cal = self._get()["calibration"]
        self.assertEqual(cal, [{"month": "2026-01", "mean": 68.0, "n": 2},
                               {"month": "2026-02", "mean": 72.0, "n": 1}])

    def test_an_excluded_sitting_stays_out_of_the_calibration(self):
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD, "date": "2026-01-15"})
        self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD, flavor=20),
                    "date": "2026-01-16", "include_in_average": False})
        self.assertEqual(self._get()["calibration"],
                         [{"month": "2026-01", "mean": 66.0, "n": 1}])

    def test_axes_say_how_much_data_each_one_has(self):
        """A scatter drawn over two points should not look like a finding."""
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})
        axes = {a["key"]: a for a in self._get()["axes"]}
        self.assertEqual(axes["paid"]["have"], 1)
        self.assertEqual(axes["conc_ratio"]["have"], 1)
        self.assertEqual(axes["age"]["have"], 0, "the only scored bottle is NAS")
        self.assertEqual(axes["conc_ratio"]["label"], "Conc. Ratio")

    def test_a_spirit_with_only_a_draft_produces_no_point(self):
        j = store_mod.Journal(self.tmp / "journal", rubric_mod.load_rubric()).ensure()
        j.write_tasting(spirit_id="B-18", status="draft", notes={"aroma": "x"})
        d = self._get()
        self.assertEqual(d["points"], [])
        self.assertEqual(d["calibration"], [])

    def test_a_spirit_with_only_excluded_sittings_produces_no_point(self):
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD, "include_in_average": False})
        self.assertEqual(self._get()["points"], [])


class TestPendingApproval(AppCase):
    """The approval gate (SPEC.md §8.5). Runs against a fixture master, never the real one."""

    def setUp(self):
        super().setUp()
        from test_master_write import build_fixture
        self.master = self.tmp / "Whiskey Collection.xlsx"
        build_fixture(self.master)
        self.app = app_mod.create_app(
            "config.yaml",
            app_folder=str(self.tmp / "journal"),
            snapshot_path=str(self.snap),
            master=str(self.master),
            rollup=str(self.tmp / "Whiskey Tastings.xlsx"),
            backups=str(self.tmp / "backups"),
        )
        self.c = self.app.test_client()

    def queue(self, **fields):
        r = self.c.post("/api/pending", json={"sheet": "Bottle", "fields": fields,
                                              "entered_from": "phone"})
        self.assertEqual(r.status_code, 201)
        return r.get_json()["pending"]["pending_uid"]

    def codes(self):
        import collection as collection_mod
        return {r["code"] for r in collection_mod.Collection(self.master).load().rows["Bottle"]}

    def test_a_queued_request_is_listed_and_touches_nothing(self):
        self.queue(Distillery="Gamma Co", Name="Three")
        d = self.c.get("/api/pending").get_json()
        self.assertEqual(len(d["pending"]), 1)
        self.assertEqual(d["pending"][0]["fields"]["Distillery"], "Gamma Co")
        self.assertFalse(d["master"]["locked"])
        self.assertEqual(self.codes(), {"B-1", "B-2"}, "queuing must not write to the master")

    def test_approving_writes_the_row_and_clears_the_queue(self):
        uid = self.queue(Distillery="Gamma Co", Name="Three", Proof=101.4)
        r = self.c.post(f"/api/pending/{uid}/approve")
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["code"], "B-3")
        self.assertEqual(self.codes(), {"B-1", "B-2", "B-3"})
        self.assertEqual(self.c.get("/api/pending").get_json()["pending"], [])

    def test_the_review_panel_can_correct_the_parse_before_writing(self):
        uid = self.queue(Distillery="Typo Co", Name="Three")
        self.c.post(f"/api/pending/{uid}/approve",
                    json={"fields": {"Distillery": "Corrected Co"}})
        import collection as collection_mod
        rows = {r["code"]: r for r in
                collection_mod.Collection(self.master).load().rows["Bottle"]}
        self.assertEqual(rows["B-3"]["distillery"], "Corrected Co")

    def test_an_encounter_code_is_refused_at_the_gate(self):
        uid = self.queue(**{"Bottle Code": "X-4", "Name": "Bar pour"})
        r = self.c.post(f"/api/pending/{uid}/approve")
        self.assertEqual(r.status_code, 409)
        self.assertIn("X-", r.get_json()["error"])
        self.assertEqual(self.codes(), {"B-1", "B-2"})
        self.assertEqual(len(self.c.get("/api/pending").get_json()["pending"]), 1,
                         "a refused request stays in the queue")

    def test_approving_is_refused_while_excel_holds_the_master(self):
        uid = self.queue(Distillery="Gamma Co", Name="Three")
        self.master.with_name(f"~${self.master.name}").write_bytes(b"")
        r = self.c.post(f"/api/pending/{uid}/approve")
        self.assertEqual(r.status_code, 409)
        self.assertIn("open in Excel", r.get_json()["error"])
        self.assertEqual(self.codes(), {"B-1", "B-2"})

    def test_rejecting_keeps_the_record_out_of_the_master(self):
        uid = self.queue(Distillery="Gamma Co", Name="Three")
        r = self.c.post(f"/api/pending/{uid}/reject", json={"reason": "duplicate"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.c.get("/api/pending").get_json()["pending"], [])
        self.assertEqual(self.codes(), {"B-1", "B-2"})
        kept = list((self.tmp / "journal" / "pending" / "rejected").glob("P-*.json"))
        self.assertEqual(len(kept), 1, "a rejection is kept, not dropped")

    def test_unknown_request_is_404(self):
        self.assertEqual(self.c.post("/api/pending/P-nope/approve").status_code, 404)
        self.assertEqual(self.c.post("/api/pending/P-nope/reject").status_code, 404)

    def test_two_queued_requests_take_consecutive_codes(self):
        """Codes are assigned at approval time, so a long-queued request cannot claim a stale one."""
        a = self.queue(Distillery="Gamma Co", Name="Three")
        b = self.queue(Distillery="Delta Co", Name="Four")
        first = self.c.post(f"/api/pending/{a}/approve").get_json()["code"]
        second = self.c.post(f"/api/pending/{b}/approve").get_json()["code"]
        self.assertEqual((first, second), ("B-3", "B-4"))
        self.assertEqual(self.codes(), {"B-1", "B-2", "B-3", "B-4"})


class TestRankingLens(AppCase):
    """Everything a ranking lens needs is served with the rows, so switching lens is instant."""

    def test_the_rubric_says_which_categories_are_flavour(self):
        cats = {c["key"]: c for c in self.c.get("/api/config").get_json()["rubric"]["categories"]}
        self.assertTrue(cats["aroma"]["flavour"])
        self.assertTrue(cats["flavor"]["flavour"])
        self.assertFalse(cats["aesthetics"]["flavour"], "aesthetics is the bottle, not the liquid")
        self.assertFalse(cats["value"]["flavour"], "value is the price, not the liquid")
        flavour_max = sum(c["max"] for c in cats.values() if c["flavour"])
        self.assertEqual(flavour_max, 90)

    def test_collection_rows_carry_per_category_means(self):
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})
        row = {r["code"]: r for r in
               self.c.get("/api/table/collection").get_json()["rows"]}["B-18"]
        self.assertEqual(row["category_means"]["flavor"], 12)
        self.assertEqual(row["category_means"]["aesthetics"], 3)

    def test_an_unscored_spirit_has_no_means(self):
        row = {r["code"]: r for r in
               self.c.get("/api/table/collection").get_json()["rows"]}["B-18"]
        self.assertEqual(row["category_means"], {})

    def test_the_everything_lens_equals_the_career_score_exactly(self):
        """The §3.6 trap: summing rounded means drifts. These are exact, so it cannot."""
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})                   # 66
        self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD, flavor=13)})  # 67
        self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD, flavor=17)})  # 71
        row = {r["code"]: r for r in
               self.c.get("/api/table/collection").get_json()["rows"]}["B-18"]
        lens_total = round(sum(row["category_means"].values()), 1)
        self.assertEqual(lens_total, row["career_score"])

    def test_a_flavour_lens_leaves_out_exactly_the_non_flavour_categories(self):
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})
        cats = self.c.get("/api/config").get_json()["rubric"]["categories"]
        flavour = [c["key"] for c in cats if c["flavour"]]
        row = {r["code"]: r for r in
               self.c.get("/api/table/collection").get_json()["rows"]}["B-18"]
        subtotal = round(sum(row["category_means"][k] for k in flavour), 1)
        # the example card is 66 with aesthetics 3 and value 4
        self.assertEqual(subtotal, 59)
        self.assertEqual(subtotal + 3 + 4, row["career_score"])

    def test_tasting_rows_carry_their_raw_scores(self):
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})
        row = self.c.get("/api/table/tastings").get_json()["rows"][0]
        self.assertEqual(row["scores"]["flavor"], 12)
        self.assertEqual(sum(row["scores"].values()), row["total"])


class TestPageAndHealth(AppCase):
    def test_index_is_served(self):
        r = self.c.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Whiskey Tasting Book", r.data)

    def test_static_assets_are_served(self):
        self.assertEqual(self.c.get("/static/app.js").status_code, 200)
        self.assertEqual(self.c.get("/static/style.css").status_code, 200)

    def test_the_page_carries_its_own_icon(self):
        """The app window's taskbar button takes its icon from the page, not from the shortcut
        that launched it, so without this it shows a generic browser globe instead."""
        self.assertIn(b'rel="icon"', self.c.get("/").data)
        self.assertEqual(self.c.get("/static/icon.ico").status_code, 200)

    def test_health_reports_the_journal_and_catalog(self):
        h = self.c.get("/api/health").get_json()
        self.assertTrue(h["ok"])
        self.assertEqual(h["catalog"]["spirits"], 2)
        self.assertIn("journal", h["journal_root"])


class TestFinishedBottles(AppCase):
    """Bottles and samples are deleted from the workbook when they are emptied. The row is
    disposable; the reviews of it are not, and they are the reason the journal exists."""

    def journal(self):
        return store_mod.Journal(self.tmp / "journal", rubric_mod.load_rubric()).ensure()

    def refresh_without(self, code):
        """A refresh where the workbook no longer lists `code` — a finished bottle deleted."""
        import collection as collection_mod
        left = [s for s in FIXTURE_SNAPSHOT["spirits"] if s["code"] != code]
        stub = types.SimpleNamespace(
            errors=[], rows={"Bottle": left},
            snapshot=lambda: dict(FIXTURE_SNAPSHOT, spirits=left))
        with mock.patch.object(collection_mod, "load", return_value=stub):
            return self.c.post("/api/refresh")

    def test_the_departure_is_recorded(self):
        r = self.refresh_without("B-18")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["retired"], ["B-18"])
        kept = self.journal().retired()
        self.assertEqual([x["code"] for x in kept], ["B-18"])
        self.assertEqual(kept[0]["fields"]["name"], "Single Barrel",
                         "what the bottle was has to survive the row that described it")

    def test_the_reviews_survive_the_bottle(self):
        j = self.journal()
        j.write_tasting(spirit_id="B-18", scores=dict(EXAMPLE_CARD))
        self.refresh_without("B-18")
        rows = self.c.get("/api/table/collection").get_json()["rows"]
        row = next((r for r in rows if r["code"] == "B-18"), None)
        self.assertIsNotNone(row, "the review vanished with the bottle")
        self.assertEqual(row["n"], 1)
        self.assertIsNotNone(row["career_score"])
        self.assertEqual(row["display_name"], "Example Distillery Single Barrel")

    def test_it_is_no_longer_owned(self):
        j = self.journal()
        j.write_tasting(spirit_id="B-18", scores=dict(EXAMPLE_CARD))
        self.refresh_without("B-18")
        row = next(r for r in self.c.get("/api/table/collection").get_json()["rows"]
                   if r["code"] == "B-18")
        self.assertFalse(row["owned"])
        self.assertEqual(row["source"], "Retired")

    def test_one_deleted_without_ever_being_scored_is_simply_gone(self):
        """Nothing to preserve, so nothing to clutter the table with."""
        self.refresh_without("B-18")
        codes = [r["code"] for r in self.c.get("/api/table/collection").get_json()["rows"]]
        self.assertNotIn("B-18", codes)

    def test_recording_it_twice_keeps_the_first_record(self):
        """Refresh is pressed often. The record nearest to when the bottle was owned is the one
        worth keeping, and journal files are never rewritten."""
        self.refresh_without("B-18")
        first = self.journal().retired()[0]["retired_at"]
        self.refresh_without("B-18")
        again = self.journal().retired()
        self.assertEqual(len(again), 1)
        self.assertEqual(again[0]["retired_at"], first)

    def test_a_bottle_that_comes_back_is_owned_again(self):
        """Deleted by mistake and typed back in: the live workbook row wins over the record."""
        j = self.journal()
        j.write_tasting(spirit_id="B-18", scores=dict(EXAMPLE_CARD))
        self.refresh_without("B-18")
        rows = self.c.get("/api/table/collection").get_json()["rows"]   # snapshot still lacks it
        self.assertFalse(next(r for r in rows if r["code"] == "B-18")["owned"])
        self.snap.write_text(json.dumps(FIXTURE_SNAPSHOT), encoding="utf-8")
        self.app.config["_catalog"].load() if "_catalog" in self.app.config else None
        fresh = app_mod.create_app(
            "config.yaml", app_folder=str(self.tmp / "journal"), snapshot_path=str(self.snap),
            master="Z:/nonexistent/x.xlsx", rollup=str(self.tmp / "r.xlsx"),
            backups=str(self.tmp / "b")).test_client()
        row = next(r for r in fresh.get("/api/table/collection").get_json()["rows"]
                   if r["code"] == "B-18")
        self.assertTrue(row["owned"], "it is in the workbook again; it is owned again")
        self.assertEqual(row["n"], 1, "and it keeps the review it already had")


class TestWhatThePhoneIsGiven(AppCase):
    """The phone has no server, so anything it cannot work out for itself has to be published."""

    def publish(self):
        import collection as collection_mod
        j = store_mod.Journal(self.tmp / "journal", rubric_mod.load_rubric()).ensure()
        j.write_tasting(spirit_id="B-18", scores=dict(EXAMPLE_CARD), date="2026-05-04")
        j.write_tasting(spirit_id="B-18", scores=dict(EXAMPLE_CARD), date="2026-06-11")
        stub = types.SimpleNamespace(errors=[], rows={"Bottle": FIXTURE_SNAPSHOT["spirits"]},
                                     snapshot=lambda: FIXTURE_SNAPSHOT)
        with mock.patch.object(collection_mod, "load", return_value=stub):
            self.assertEqual(self.c.post("/api/refresh").status_code, 200)
        return json.loads((self.tmp / "journal" / "snapshot" / "careers.json")
                          .read_text(encoding="utf-8"))

    def test_per_category_means_are_published(self):
        """Without them the phone can only compare totals, and comparing whiskies by one number
        is what the ten categories exist to avoid."""
        cats = self.publish()["careers"]["B-18"]["categories"]
        self.assertEqual(set(cats), {c.key for c in rubric_mod.load_rubric().categories})
        self.assertAlmostEqual(cats["flavor"], EXAMPLE_CARD["flavor"], places=2)

    def test_the_calibration_series_is_published(self):
        """One mean per month over every counted sitting. The phone holds its own cards, not the
        journal, so this is the one thing on that screen it cannot derive."""
        series = self.publish()["calibration"]
        self.assertEqual([m["month"] for m in series], ["2026-05", "2026-06"])
        self.assertTrue(all(m["n"] >= 1 for m in series))


class StatusCase(AppCase):
    """Serve from a snapshot in which one spirit carries a given Status."""

    def journal(self):
        return store_mod.Journal(self.tmp / "journal", rubric_mod.load_rubric()).ensure()

    def with_status(self, status, code="B-18"):
        """Rewrite the snapshot so that one spirit carries `status`, and serve from it."""
        spirits = [dict(sp, status=status) if sp["code"] == code else sp
                   for sp in FIXTURE_SNAPSHOT["spirits"]]
        self.snap.write_text(json.dumps(dict(FIXTURE_SNAPSHOT, spirits=spirits)), encoding="utf-8")
        return app_mod.create_app(
            "config.yaml", app_folder=str(self.tmp / "journal"), snapshot_path=str(self.snap),
            master="Z:/nonexistent/x.xlsx", rollup=str(self.tmp / "r.xlsx"),
            backups=str(self.tmp / "b")).test_client()

    def row(self, client, code="B-18"):
        return next(r for r in client.get("/api/table/collection").get_json()["rows"]
                    if r["code"] == code)


class TestAFinishedBottleTakesNoNewScores(StatusCase):
    """Nothing can be poured from an empty bottle, so nothing can be scored against it. What was
    scored while it lasted is a different matter: those sittings stay, and stay correctable."""

    def test_a_new_card_is_refused_and_says_why(self):
        for status in ("Finished", "Removed"):
            c = self.with_status(status)
            r = c.post("/api/tasting", json={"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD)})
            self.assertEqual(r.status_code, 409, status)
            self.assertIn(status, r.get_json()["error"])
            self.assertEqual(r.get_json()["spirit_status"], status)
        self.assertEqual(self.journal().tastings(), [], "nothing reached the journal")

    def test_the_first_autosave_is_a_new_card_even_though_it_carries_an_id(self):
        """The desktop mints the tasting_id before its first draft goes up, so an id alone cannot
        be what tells a correction from a fresh card."""
        c = self.with_status("Finished")
        r = c.post("/api/tasting", json={"spirit_id": "B-18", "status": "draft",
                                         "tasting_id": "T-fresh-B-18-0000",
                                         "scores": {"aroma": 7}})
        self.assertEqual(r.status_code, 409)

    def test_a_sitting_from_when_it_was_full_can_still_be_corrected(self):
        old = self.journal().write_tasting(spirit_id="B-18", scores=dict(EXAMPLE_CARD))
        c = self.with_status("Finished")
        r = c.post("/api/tasting", json={"spirit_id": "B-18", "tasting_id": old["tasting_id"],
                                         "scores": dict(EXAMPLE_CARD, aroma=7)})
        self.assertEqual(r.status_code, 201, r.get_json())
        self.assertEqual(r.get_json()["tasting"]["revision"], 2)

    def test_held_and_unmarked_bottles_are_untouched(self):
        for status in ("Opened", "Unopened", ""):
            c = self.with_status(status)
            r = c.post("/api/tasting", json={"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD)})
            self.assertEqual(r.status_code, 201, status or "blank")

    def test_a_bar_pour_has_no_row_to_be_finished(self):
        """Encounters are scored by uid before they have a code; there is no status to read."""
        r = self._post({"spirit_id": "E-20260916-somewhere-0001", "scores": dict(EXAMPLE_CARD)})
        self.assertEqual(r.status_code, 201)


class TestTheSpiritListCountsSittings(AppCase):
    """The picker keeps a finished bottle only if it was scored, so the list has to say."""

    def spirit(self, code):
        return next(s for s in self.c.get("/api/spirits").get_json()["spirits"]
                    if s["code"] == code)

    def test_none_then_one_then_none_again(self):
        self.assertEqual(self.spirit("B-18")["sittings"], 0)
        made = self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD)}).get_json()["tasting"]
        self.assertEqual(self.spirit("B-18")["sittings"], 1)
        self.c.delete(f"/api/tasting/{made['tasting_id']}")
        self.assertEqual(self.spirit("B-18")["sittings"], 0, "a tombstone is not a sitting")

    def test_a_draft_counts(self):
        """A card half-written before the bottle was finished is still a record of it."""
        self._post({"spirit_id": "B-18", "status": "draft", "scores": {"aroma": 6}})
        self.assertEqual(self.spirit("B-18")["sittings"], 1)

    def test_owned_is_derived_when_the_snapshot_did_not_carry_it(self):
        """The fixture predates the column, as the snapshot on an un-refreshed machine may."""
        self.assertTrue(self.spirit("B-18")["owned"])
        self.assertTrue(self.spirit("S-1")["owned"])


class TestStatus(StatusCase):
    """All three sheets carry a Status column. Finished and Removed mean the spirit has left the
    collection; Opened and Unopened mean it is still there. Marking a row is better than deleting
    it — the reviews keep something to belong to — so the app has to read the difference."""

    def test_finished_is_not_owned(self):
        self.assertFalse(self.row(self.with_status("Finished"))["owned"])

    def test_removed_is_not_owned(self):
        self.assertFalse(self.row(self.with_status("Removed"))["owned"])

    def test_opened_and_unopened_still_are(self):
        for held in ("Opened", "Unopened"):
            self.assertTrue(self.row(self.with_status(held))["owned"], held)

    def test_the_match_is_forgiving_about_typing(self):
        """These are typed into Excel by hand."""
        for spelling in ("finished", "FINISHED", " Finished "):
            self.assertFalse(self.row(self.with_status(spelling))["owned"], spelling)

    def test_a_blank_status_is_not_assumed_to_be_gone(self):
        """Rows predate the column. Assuming the worst of them would hide real bottles."""
        self.assertTrue(self.row(self.with_status(""))["owned"])

    def test_a_finished_bottle_keeps_its_row_and_its_reviews(self):
        j = self.journal()
        j.write_tasting(spirit_id="B-18", scores=dict(EXAMPLE_CARD))
        row = self.row(self.with_status("Finished"))
        self.assertEqual(row["n"], 1, "the reviews went with the bottle")
        self.assertEqual(row["source"], "Bottle", "it is still a workbook row, not a tombstone")
        self.assertIsNotNone(row["career_score"])

    def test_refresh_dates_the_bottle_being_finished(self):
        """The workbook records no date for it, and "how long did that bottle last" is worth
        keeping. Written once, so it is when the mark was first seen."""
        import collection as collection_mod
        spirits = [dict(sp, status="Finished") if sp["code"] == "B-18" else sp
                   for sp in FIXTURE_SNAPSHOT["spirits"]]
        stub = types.SimpleNamespace(errors=[], rows={"Bottle": spirits},
                                     snapshot=lambda: dict(FIXTURE_SNAPSHOT, spirits=spirits))
        with mock.patch.object(collection_mod, "load", return_value=stub):
            r = self.c.post("/api/refresh")
        self.assertEqual(r.status_code, 200)
        self.assertIn("B-18", r.get_json()["retired"])
        rec = next(x for x in self.journal().retired() if x["code"] == "B-18")
        self.assertEqual(rec["reason"], "marked Finished")
        self.assertTrue(rec["retired_at"])

    def test_an_unrecognised_status_is_reported(self):
        """A typo would otherwise leave an empty bottle counted as owned for ever, silently."""
        import collection as collection_mod
        coll = collection_mod.Collection.__new__(collection_mod.Collection)
        coll.rows = {"Bottle": [{"code": "B-1", "_row": 9, "status": "Finsihed"}]}
        coll.issues = []
        coll.first_empty_row = lambda sheet: 99
        coll._check()
        self.assertTrue(any("not recognised" in i.message for i in coll.issues),
                        "a misspelled status passed without comment")


class TestCodesAreNeverReissued(AppCase):
    """The quiet danger in deleting rows. next_code is highest-present + 1, so finishing the
    newest bottle and deleting it would free its code for the next one — and every review of the
    bottle that held it would silently become a review of a different whiskey."""

    def journal(self):
        return store_mod.Journal(self.tmp / "journal", rubric_mod.load_rubric()).ensure()

    def bottles(self, numbers):
        return types.SimpleNamespace(
            errors=[],
            rows={"Bottle": [{"code": "B-%d" % n, "_row": 8 + n} for n in numbers]},
            snapshot=lambda: dict(FIXTURE_SNAPSHOT, spirits=[
                {"_sheet": "Bottle", "_row": 8 + n, "code": "B-%d" % n} for n in numbers]))

    def refresh_with(self, numbers):
        import collection as collection_mod
        with mock.patch.object(collection_mod, "load", return_value=self.bottles(numbers)):
            return self.c.post("/api/refresh")

    def test_the_mark_is_taken_when_the_workbook_is_read(self):
        self.refresh_with([1, 2, 3])
        self.assertEqual(self.journal().highest_seen("Bottle"), 3)

    def test_it_never_falls_when_the_newest_bottle_is_finished(self):
        self.refresh_with([1, 2, 3])
        self.refresh_with([1, 2])                     # B-3 emptied and its row deleted
        self.assertEqual(self.journal().highest_seen("Bottle"), 3,
                         "the mark went backwards; B-3 would be handed out again")

    def test_the_next_code_clears_the_deleted_one(self):
        import collection as collection_mod
        self.refresh_with([1, 2, 3])
        self.refresh_with([1, 2])
        coll = self.bottles([1, 2])
        coll.next_code = lambda sheet, floor=0: collection_mod.Collection.next_code(
            coll, sheet, floor=floor)
        coll.rows = {"Bottle": [{"code": "B-1", "_row": 9}, {"code": "B-2", "_row": 10}]}
        self.assertEqual(coll.next_code("Bottle", floor=self.journal().highest_seen("Bottle")),
                         "B-4")

    def test_without_the_mark_the_code_would_be_reused(self):
        """Stated plainly so the fix is not quietly removed as redundant."""
        import collection as collection_mod
        coll = collection_mod.Collection.__new__(collection_mod.Collection)
        coll.rows = {"Bottle": [{"code": "B-1", "_row": 9}, {"code": "B-2", "_row": 10}]}
        self.assertEqual(coll.next_code("Bottle"), "B-3")


class TestBarPours(AppCase):
    """A pour at a bar is scored on the phone before it has a code — X- numbers are handed out
    here, afterwards — so the card names the encounter by its uid and can never be rewritten to
    say anything else. If the two are not put back together the score simply disappears: the
    encounter shows on the table unscored, and the card belongs to a spirit that does not exist."""

    def journal(self):
        return store_mod.Journal(self.tmp / "journal", rubric_mod.load_rubric()).ensure()

    def bar_pour(self, name="Something From The Back Bar", pours=1, **fields):
        """Exactly what the phone uploads: an encounter file, then cards naming it by uid."""
        j = self.journal()
        enc = j.write_encounter(name=name, entered_from="phone", **fields)
        for _ in range(pours):
            j.write_tasting(spirit_id=enc["encounter_uid"], scores=dict(EXAMPLE_CARD),
                            entered_from="phone", venue=fields.get("venue"))
        return enc

    def test_an_age_that_is_a_word_stays_out_of_the_number_column(self):
        """The phone offers NAS and N/A where a number of years would go, and the encounter file
        holds whichever it was in its one field. Left there, the word sorts in among the years
        and the row reads "NAS yr" — so the rows carry years and label apart, as the
        collection's own do."""
        self.bar_pour(name="No Statement", age="NAS")
        self.bar_pour(name="A Gin", age="N/A")
        self.bar_pour(name="Twelve", age=12)
        self.bar_pour(name="Typed Twelve", age="12")
        self.bar_pour(name="Unsaid")
        want = {"No Statement": (None, "NAS"), "A Gin": (None, "N/A"),
                "Twelve": (12, None), "Typed Twelve": (12, None), "Unsaid": (None, None)}
        pours = self.c.get("/api/spirits").get_json()["encounters"]
        self.assertEqual({p["name"]: (p["age"], p["age_label"]) for p in pours}, want)
        rows = [r for r in self.c.get("/api/table/collection").get_json()["rows"]
                if r["source"] == "Encounter"]
        self.assertEqual({r["name"]: (r["age"], r["age_label"]) for r in rows}, want)

    def test_the_score_picker_can_find_a_bar_pour(self):
        """It was on the table and in the analysis and could not be found from the first screen:
        the picker listed only what is in the workbook. Listed apart from the spirits, with the
        sittings counted through the uid the card carries."""
        self.bar_pour(distillery="A Distillery", type="Bourbon", venue="A Bar", pours=2)
        d = self.c.get("/api/spirits").get_json()
        self.assertEqual(len(d["encounters"]), 1)
        pour = d["encounters"][0]
        self.assertEqual((pour["code"], pour["sittings"], pour["_sheet"], pour["owned"]),
                         ("X-1", 2, "Encounter", False))
        self.assertEqual(pour["display_name"], "A Distillery Something From The Back Bar")
        self.assertNotIn("X-1", {s["code"] for s in d["spirits"]},
                         "a bar pour among the spirits would be offered for scoring at a desk")
        static = Path(app_mod.__file__).parent / "static"
        src = (static / "app.js").read_text(encoding="utf-8")
        self.assertIn('data-source="Encounter"', (static / "index.html").read_text(encoding="utf-8"))
        self.assertIn("state.encounters = data.encounters || []", src)
        self.assertIn("record ? showSittingsFor(s.code) : addPour(s.code)", src)

    def test_the_score_reaches_the_encounter(self):
        self.bar_pour(distillery="A Distillery", type="Bourbon", venue="A Bar")
        rows = self.c.get("/api/table/collection").get_json()["rows"]
        pours = [r for r in rows if r["source"] == "Encounter"]
        self.assertEqual(len(pours), 1, "the bar pour is missing from the table")
        self.assertEqual(pours[0]["n"], 1, "the card did not attach to the encounter")
        self.assertIsNotNone(pours[0]["career_score"])
        self.assertTrue(str(pours[0]["code"]).startswith("X-"))

    def test_it_is_not_owned(self):
        """The point of the distinction: "have I had this" is not "do I own this"."""
        self.bar_pour()
        row = [r for r in self.c.get("/api/table/collection").get_json()["rows"]
               if r["source"] == "Encounter"][0]
        self.assertFalse(row["owned"])

    def test_a_card_by_uid_is_not_left_stranded(self):
        """Before this was joined up the card grouped under its own uid, which matches no spirit
        at all, so the sitting existed and counted towards nothing."""
        self.bar_pour()
        rows = self.c.get("/api/table/tastings").get_json()["rows"]
        self.assertEqual(len(rows), 1)
        self.assertTrue(str(rows[0]["code"]).startswith("X-"),
                        "the sitting still names the raw uid: %r" % (rows[0]["code"],))

    def test_two_pours_of_the_same_thing_average(self):
        self.bar_pour(name="Twice", pours=2)
        row = [r for r in self.c.get("/api/table/collection").get_json()["rows"]
               if r["source"] == "Encounter"][0]
        self.assertEqual(row["n"], 2)


class TestScoringSheetIdentifiesTheBottle(unittest.TestCase):
    """You cannot judge what you cannot identify. "Double Oaked" is several different whiskies
    without the distillery beside it, and the sheet used to show only that."""

    def source(self, name="app.js"):
        src = (ROOT / "static" / name).read_text(encoding="utf-8")
        src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
        return re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)

    def header(self):
        src = self.source()
        return src[src.index("const hidden = isBlind(p)"):src.index('class: "sheet-head"')]

    def test_it_names_the_distillery_and_the_code(self):
        head = self.header()
        self.assertIn("sp.distillery", head)
        self.assertIn("sp.code", head)

    def test_it_carries_the_rest_of_what_the_workbook_knows(self):
        head = self.header()
        for field in ("sp.release_year", "sp.rarity", "sp.status", "sp.entry_proof", "sp.paid"):
            self.assertIn(field, head, f"{field} is not shown while scoring")

    def test_it_shows_the_workbook_note_about_the_bottle(self):
        """Barrel numbers and provenance, which is exactly what you want in front of you."""
        head = self.header()
        for field in ("sp.notes", "sp.comment", "sp.special_note"):
            self.assertIn(field, head)

    def test_blind_hides_every_one_of_them(self):
        """A release year and a price identify a bottle as surely as its name does. Each new
        element must be built only when the identity is not hidden."""
        head = self.header()
        for built in ("const detailEl", "const bookEl"):
            line = head[head.index(built):]
            self.assertRegex(line[:60], r"=\s*!hidden",
                             f"{built} is not gated on the identity being visible")
        self.assertIn("hidden || !sp.distillery", head,
                      "the distillery would show through blind mode")


class TestThePickerKeepsWhatYouTyped(unittest.TestCase):
    """Opening one bottle out of a search and coming back used to hand you an empty box, so the
    search had to be retyped every time — over a 375-row list, once per bottle looked at."""

    def source(self):
        src = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
        return re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)

    def test_showing_the_picker_does_not_blank_the_search(self):
        src = self.source()
        block = src[src.index("function showPicker()"):]
        block = block[:block.index("function renderResults()")]
        self.assertNotIn('input.value = ""', block)
        self.assertIn("input.value = state.query", block)

    def test_the_search_lives_on_state_beside_the_filter_it_sits_next_to(self):
        """The source filter already survived the trip; holding the text only in the DOM is what
        made the two behave differently."""
        src = self.source()
        block = src[src.index("const state = {"):]
        self.assertIn("query:", block[:block.index("\n};")])
        block = src[src.index("function renderResults()"):]
        self.assertIn("state.query", block[:400])


class TestThePageUsesTheWindowItIsGiven(unittest.TestCase):
    """The window is resizable. A 2000-pixel screen showing a 940-pixel column with the table
    scrolling sideways inside it is the window being resizable for nothing."""

    def css(self):
        return (ROOT / "static" / "style.css").read_text(encoding="utf-8")

    def test_the_view_is_stamped_on_the_body_so_the_stylesheet_can_tell(self):
        src = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        block = src[src.index("function showView("):]
        self.assertIn("classList.toggle(`view-${name}`, v === name)", block[:600])

    def test_the_table_and_the_comparison_take_the_whole_window(self):
        css = self.css()
        self.assertRegex(css, r"body\.view-table #main[^{]*\{[^}]*max-width:\s*none")
        self.assertRegex(css, r"body\.view-compare #main[^{]*\{[^}]*max-width:\s*none")

    def test_the_header_wraps_rather_than_widening_the_page(self):
        """Below about 860 px the New flight / Refresh / count group ran past the window edge and
        gave the whole page a sideways scrollbar — the one place it still did."""
        css = self.css()
        rule = css[css.index(".topbar {"):]
        rule = rule[:rule.index("}")]
        self.assertIn("flex-wrap: wrap", rule)

    def test_the_charts_go_side_by_side_rather_than_growing_their_type(self):
        """An SVG drawn at 720 units and scaled by width scales its text with it. Two abreast
        keeps each near its drawn size; one across a wide screen would be a poster."""
        css = self.css()
        rule = css[css.index(".analysis-view {"):]
        rule = rule[:rule.index("}")]
        self.assertIn("auto-fit", rule)
        self.assertIn("min(640px, 100%)", rule, "a narrow window must not overflow")


class TestTheTableFormatsTwoDecimalNumbers(unittest.TestCase):
    """A concentration ratio of 1.15 shown by the one-decimal formatter is 1.1 or 1.2 — a
    different number. The cell type has to exist in the formatter, be right-aligned like the
    other numbers, and have its header aligned the same way."""

    def test_num2_is_known_everywhere_a_type_is_looked_up(self):
        src = (ROOT / "static" / "table.js").read_text(encoding="utf-8")
        self.assertIn('case "num2":   return Number(v).toFixed(2);', src)
        self.assertIn('num2: "t-num"', src)
        head = src[src.index("const head = el("):]
        self.assertIn('"num2"', head[:400], "the header of a num2 column is not right-aligned")


class TestTheStripHasAZeroCell(unittest.TestCase):
    """0 is the bottom of every category. It used to be reachable only through a 2 % dead zone at
    the left edge of the strip — about seven points on a phone, with nothing drawn there to find —
    so in practice the phone could never score it. Both clients, one rule."""

    def strip(self, folder):
        src = (ROOT / folder / "app.js").read_text(encoding="utf-8")
        src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
        src = re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)
        start = src.index("function wireStrip(" if folder == "static" else "function renderScore(")
        return src[start:start + 5000]

    def test_both_strips_draw_a_cell_for_zero(self):
        for folder in ("static", "docs"):
            block = self.strip(folder)
            self.assertIn("for (let i = 0; i <=", block, folder)
            self.assertIn("max + 1", block, f"{folder}: the grid still has max columns")

    def test_the_dead_zone_hack_is_gone(self):
        for folder in ("static", "docs"):
            self.assertNotIn("frac <= 0.02", self.strip(folder), folder)

    def test_the_zero_cell_is_lit_only_when_zero_is_the_score(self):
        """Otherwise every strip with anything on it would start with a brass block at 0."""
        for folder in ("static", "docs"):
            self.assertIn("n === 0 ? v === 0 : n <= v", self.strip(folder), folder)


class TestFinishedBottlesInThePicker(unittest.TestCase):
    """A Finished or Removed bottle is not offered for scoring. One that was scored while it
    lasted is listed under its own chip and opens its record; one that never was appears
    nowhere, because there is nothing to show."""

    def source(self, name="app.js"):
        src = (ROOT / "static" / name).read_text(encoding="utf-8")
        src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
        return re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)

    def block(self, start, name="app.js"):
        src = self.source(name)
        block = src[src.index(start):]
        return block[:block.index("\nfunction ")]

    def test_the_ordinary_lists_leave_finished_bottles_out(self):
        self.assertIn("state.spirits.filter((s) => !goneSpirit(s))",
                      self.block("function renderResults()"))

    def test_the_finished_chip_needs_a_sitting_to_list_one(self):
        self.assertIn("goneSpirit(s) && s.sittings > 0", self.block("function renderResults()"))
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-source="gone"', html)

    def test_a_finished_row_opens_the_record_not_a_card(self):
        block = self.block("function renderResults()")
        self.assertIn("const record = gone || bar", block, "a finished bottle and a bar pour alike")
        self.assertIn("record ? showSittingsFor(s.code) : addPour(s.code)", block)
        self.assertIn("focusTastings", self.source("table.js")[self.source("table.js").index("return {"):])

    def test_adding_a_pour_refuses_a_finished_bottle_whatever_the_road_in(self):
        block = self.block("function addPour(")
        self.assertIn("if (goneSpirit(sp))", block)
        self.assertLess(block.index("goneSpirit(sp)"), block.index("state.pours"),
                        "the guard has to come before anything is added")

    def test_the_verdict_is_read_from_the_status_not_from_owned_alone(self):
        """A bar pour is not owned either, and is scored all the time. Both clients, one line."""
        for folder in ("static", "docs"):
            src = (ROOT / folder / "app.js").read_text(encoding="utf-8")
            self.assertIn("const goneSpirit = (s) => s.owned === false && !!s.status;", src, folder)


class TestASubmittedCardIsNotADeadEnd(unittest.TestCase):
    """Submitting removed the Change button and put nothing in its place, so a standalone card
    ended with a finished sheet and no way onward — the only escape was the top navigation."""

    def source(self):
        src = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
        return re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)

    def test_the_footer_offers_the_next_card(self):
        self.assertIn('id: "score-another"', self.source())

    def test_the_header_offers_a_way_back_whether_or_not_it_is_submitted(self):
        """One control, one label, both states. It used to be "Change" before submitting and
        "Back" after, which are the same trip described two ways."""
        src = self.source()
        block = src[src.index('const actions = el("div", { class: "sheet-actions" })'):]
        block = block[:block.index('sheet.append(el("div", { class: "sheet-head" }')]
        self.assertEqual(block.count("returnButton()"), 2, block)
        self.assertNotIn('"Change"', src)

    def test_the_way_back_is_not_dressed_as_a_caption(self):
        """Muted grey on a ghost button read as a label rather than a control, and was missed."""
        src = self.source()
        self.assertIn('class: "ghost back"', src)
        css = (ROOT / "static" / "style.css").read_text(encoding="utf-8")
        rule = css[css.index("button.ghost.back {"):]
        rule = rule[:rule.index("}")]
        self.assertIn("var(--text)", rule, "it is still wearing the muted colour")
        self.assertIn("brass", rule, "nothing marks it out from a plain ghost button")

    def test_both_go_through_the_one_function_that_knows_how_to_leave(self):
        """backToPicker also drops an unsubmitted pour from a flight rather than leaving a ghost
        in the switcher; hand-rolling the navigation here would skip that."""
        src = self.source()
        block = src[src.index('id: "score-another"'):]
        self.assertIn("onclick: backToPicker", block[:200])


class TestReviseAndDelete(AppCase):
    """Journal files are immutable, so a correction is a new revision and a deletion is a
    tombstone. Nothing is ever edited in place and nothing is ever unlinked (SPEC.md 1.3)."""

    def card(self, **over):
        body = {"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD), **over}
        r = self._post(body)
        self.assertIn(r.status_code, (200, 201), r.get_json())
        return r.get_json()["tasting"]

    def journal(self):
        return store_mod.Journal(self.tmp / "journal", rubric_mod.load_rubric()).ensure()

    def test_a_correction_is_a_new_revision(self):
        first = self.card()
        fixed = dict(EXAMPLE_CARD, flavor=EXAMPLE_CARD["flavor"] - 3)
        again = self.card(tasting_id=first["tasting_id"], scores=fixed)
        self.assertEqual(again["tasting_id"], first["tasting_id"])
        self.assertEqual(again["revision"], first["revision"] + 1)
        live = self.journal().tastings()
        self.assertEqual(len(live), 1, "a revision must not read as a second sitting")
        self.assertEqual(live[0]["scores"]["flavor"], fixed["flavor"])

    def test_a_corrected_card_is_one_file_the_new_one(self):
        """Written as the next revision, never over the last — and then the last is removed."""
        first = self.card()
        self.card(tasting_id=first["tasting_id"], scores=dict(EXAMPLE_CARD, body=1))
        files = sorted(p.name for p in (self.tmp / "journal" / "tastings").glob("*.json"))
        self.assertEqual(files, ["%s-r2.json" % first["tasting_id"]])

    def test_deleting_leaves_a_marker_and_none_of_the_card(self):
        made = self.card(notes={"nose": "toffee"})
        r = self.c.delete("/api/tasting/%s" % made["tasting_id"])
        self.assertEqual(r.status_code, 200, r.get_json())
        files = list((self.tmp / "journal" / "tastings").glob("*.json"))
        self.assertEqual([p.name for p in files], ["%s-r2.json" % made["tasting_id"]])
        marker = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertTrue(marker["deleted"])
        self.assertNotIn("scores", marker)
        self.assertNotIn("notes", marker)
        self.assertEqual(self.journal().tastings(), [], "it still reads as live")

    def test_refresh_sweeps_the_copies_a_phone_left_behind(self):
        """The phone uploads a correction as a new file and cannot take the old one away."""
        import collection as collection_mod
        made = self.card()
        folder = self.tmp / "journal" / "tastings"
        from_phone = dict(made, revision=2, scores=dict(EXAMPLE_CARD, body=1), entered_from="phone")
        (folder / ("%s-r2.json" % made["tasting_id"])).write_text(json.dumps(from_phone), encoding="utf-8")
        self.assertEqual(len(list(folder.glob("*.json"))), 2)
        stub = types.SimpleNamespace(errors=[], rows={"Bottle": FIXTURE_SNAPSHOT["spirits"]},
                                     snapshot=lambda: FIXTURE_SNAPSHOT)
        with mock.patch.object(collection_mod, "load", return_value=stub):
            r = self.c.post("/api/refresh")
        self.assertEqual((r.status_code, r.get_json()["pruned"]), (200, 1))
        self.assertEqual([p.name for p in folder.glob("*.json")], ["%s-r2.json" % made["tasting_id"]])
        self.assertEqual(self.journal().tastings()[0]["scores"]["body"], 1)
        page = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("r.pruned ? ` Cleared ${r.pruned} earlier version", page,
                      "the page says what Refresh cleared away")

    def test_a_deleted_card_stops_counting(self):
        made = self.card()
        before = self.c.get("/api/table/collection").get_json()["rows"]
        self.assertEqual(next(r for r in before if r["code"] == "B-18")["n"], 1)
        self.c.delete("/api/tasting/%s" % made["tasting_id"])
        after = self.c.get("/api/table/collection").get_json()["rows"]
        row = next(r for r in after if r["code"] == "B-18")
        self.assertEqual(row["n"], 0)
        self.assertIsNone(row["career_score"])

    def test_deleting_something_that_is_not_there(self):
        self.assertEqual(self.c.delete("/api/tasting/T-nope").status_code, 404)

    def test_a_draft_may_be_incomplete(self):
        """Autosave writes the card as it stands, half-scored, every few seconds."""
        partial = {k: v for i, (k, v) in enumerate(EXAMPLE_CARD.items()) if i < 3}
        r = self._post({"spirit_id": "B-18", "scores": partial, "status": "draft"})
        self.assertIn(r.status_code, (200, 201), r.get_json())
        self.assertEqual(r.get_json()["tasting"]["status"], "draft")

    def test_a_draft_does_not_count_towards_a_score(self):
        """Half a card is not an opinion yet."""
        self._post({"spirit_id": "B-18", "scores": {"aroma": 7}, "status": "draft"})
        row = next(r for r in self.c.get("/api/table/collection").get_json()["rows"]
                   if r["code"] == "B-18")
        self.assertEqual(row["n"], 0)

    def test_a_draft_still_cannot_hold_an_impossible_score(self):
        """Incomplete is fine; out of range is wrong whether the card is finished or not."""
        r = self._post({"spirit_id": "B-18", "scores": {"aroma": 99}, "status": "draft"})
        self.assertEqual(r.status_code, 400)

    def test_a_submitted_card_must_still_be_whole(self):
        r = self._post({"spirit_id": "B-18", "scores": {"aroma": 7}})
        self.assertEqual(r.status_code, 400)

    def test_a_draft_can_be_promoted_to_submitted(self):
        """Which is what autosave then finishing a card does."""
        draft = self.card(scores={"aroma": 7}, status="draft")
        done = self.card(tasting_id=draft["tasting_id"], scores=dict(EXAMPLE_CARD),
                         status="submitted")
        self.assertEqual(done["status"], "submitted")
        row = next(r for r in self.c.get("/api/table/collection").get_json()["rows"]
                   if r["code"] == "B-18")
        self.assertEqual(row["n"], 1, "promoting a draft should make it count exactly once")


class TestFilteringByKindOfSpirit(AppCase):
    """Bottle, miniature or sample. The value was already on every row as `source` — the name was
    taken by the ownership dropdown, which is a different question and was never the source of
    anything."""

    def source_js(self):
        src = (ROOT / "static" / "table.js").read_text(encoding="utf-8")
        src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
        return re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)

    def test_source_is_offered_as_a_filter(self):
        self.assertIn('FACETS = ["source"', self.source_js())

    def test_the_ownership_filter_no_longer_squats_on_that_name(self):
        """Both on f.source meant one silently overwrote the other."""
        src = self.source_js()
        self.assertIn("f.owned ===", src)
        self.assertNotIn('f.source = e.target.value', src)

    def test_the_collection_rows_carry_the_sheet_they_came_from(self):
        rows = self.c.get("/api/table/collection").get_json()["rows"]
        self.assertEqual({r["source"] for r in rows}, {"Bottle", "Sample"})

    def test_a_review_carries_it_too(self):
        """So "what did I think of my samples" is one dropdown, not a separate question."""
        self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD)})
        rows = self.c.get("/api/table/tastings").get_json()["rows"]
        self.assertEqual(rows[0]["source"], "Bottle")

    def test_the_filters_are_offered_on_the_review_list_as_well(self):
        src = self.source_js()
        self.assertIn("...FACETS.map(facetMenu).filter(Boolean),", src)
        self.assertNotIn('T.mode === "collection" ? FACETS.map', src)


class TestAFlightCanBeAmendedOrRemoved(AppCase):
    """A flight is a record like any other. It was the only one that could be created and never
    corrected or taken back."""

    def journal(self):
        return store_mod.Journal(self.tmp / "journal", rubric_mod.load_rubric()).ensure()

    def flight(self, pours=2, **fields):
        j = self.journal()
        s = j.write_session(**{"title": "A night", "date": "2026-09-12", **fields})
        for i in range(pours):
            j.write_tasting(spirit_id="B-18", session_id=s["session_id"], flight_pos=i + 1,
                            scores=dict(EXAMPLE_CARD))
        return s

    def test_amending_writes_a_revision(self):
        made = self.flight()
        r = self.c.post("/api/session", json={"session_id": made["session_id"],
                                              "title": "A better night"})
        self.assertIn(r.status_code, (200, 201), r.get_json())
        live = self.c.get("/api/sessions").get_json()["sessions"]
        self.assertEqual(len(live), 1, "a revision must not read as a second flight")
        self.assertEqual(live[0]["title"], "A better night")
        self.assertEqual(live[0]["revision"], 2)

    def test_the_first_version_is_still_on_disk(self):
        made = self.flight()
        self.c.post("/api/session", json={"session_id": made["session_id"], "title": "Changed"})
        files = list((self.tmp / "journal" / "sessions").glob("*.json"))
        self.assertEqual(len(files), 2)

    def test_deleting_writes_a_tombstone(self):
        made = self.flight()
        r = self.c.delete("/api/session/%s" % made["session_id"])
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.c.get("/api/sessions").get_json()["sessions"], [])
        self.assertEqual(len(list((self.tmp / "journal" / "sessions").glob("*.json"))), 2)

    def test_the_pours_survive_the_flight(self):
        """A flight is a grouping. The sittings in it happened whether or not the evening that
        gathered them is still on the books."""
        made = self.flight(pours=3)
        self.c.delete("/api/session/%s" % made["session_id"])
        rows = self.c.get("/api/table/tastings").get_json()["rows"]
        self.assertEqual(len(rows), 3)

    def test_deleting_one_that_is_not_there(self):
        self.assertEqual(self.c.delete("/api/session/F-nope").status_code, 404)

    def test_a_deleted_flight_cannot_be_compared(self):
        made = self.flight()
        self.c.delete("/api/session/%s" % made["session_id"])
        self.assertEqual(
            self.c.get("/api/compare?session=%s" % made["session_id"]).status_code, 404)

    def test_the_view_offers_both(self):
        src = (ROOT / "static" / "compare.js").read_text(encoding="utf-8")
        src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
        src = re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)
        self.assertIn("Edit flight", src)
        self.assertIn("Delete flight", src)
        self.assertIn('method: "DELETE"', src)


class TestTypingInTheFilterSurvivesTheRender(unittest.TestCase):
    """Every keystroke re-renders the table, which replaces the box being typed in — the element
    holding the caret is destroyed and a fresh one put in its place. One character per click into
    the box, which is unusable."""

    def source(self):
        src = (ROOT / "static" / "table.js").read_text(encoding="utf-8")
        src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
        return re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)

    def test_focus_is_carried_across_a_render(self):
        src = self.source()
        block = src[src.index("function render()"):src.index("function focusedWithin(")]
        self.assertIn("focusedWithin(host)", block)
        self.assertIn("restoreFocus(", block)

    def test_the_caret_goes_back_where_it_was(self):
        """Putting focus back but not the caret sends every character to the end, which breaks
        editing a word you have already typed."""
        src = self.source()
        self.assertIn("selectionStart", src)
        self.assertIn("setSelectionRange", src)

    def test_the_filter_box_can_be_found_again(self):
        """It is restored by id, so without one it is a fresh anonymous element every time."""
        self.assertIn('id: "t-filter"', self.source())

    def test_it_is_not_a_special_case_for_that_one_box(self):
        """Anything focused inside the view is restored, so the next control added here does not
        have to rediscover this."""
        src = self.source()
        block = src[src.index("function focusedWithin("):src.index("function restoreFocus(")]
        self.assertIn("document.activeElement", block)
        self.assertNotIn("t-filter", block)

    def test_the_rows_are_worked_out_once_per_render(self):
        """It filters and sorts every row in the collection; three times a keystroke is three
        times the work for the same answer."""
        src = self.source()
        block = src[src.index("function render()"):src.index("function focusedWithin(")]
        self.assertEqual(block.count("visibleRows()"), 1)


class TestTheReviewControlsAreOnScreen(unittest.TestCase):
    """The table is wider than the window and scrolls sideways, so the last column is off the
    right edge. A control put there is present, documented and invisible — which is what happened
    to the score, and then to these."""

    def source(self):
        src = (ROOT / "static" / "table.js").read_text(encoding="utf-8")
        src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
        return re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)

    def test_the_actions_and_ticks_are_prepended_not_appended(self):
        src = self.source()
        for cls in ("t-actions", "t-tick"):
            for line in [l for l in src.splitlines() if cls in l and ("prepend" in l or "append" in l)]:
                self.assertIn("prepend", line, f"{cls} would land off the right edge: {line.strip()}")

    def test_the_tick_ends_up_left_of_the_actions(self):
        """prepend puts things first, so whatever is prepended last is leftmost."""
        src = self.source()
        body = src[src.index("const body = el(\"tbody\""):]
        self.assertLess(body.index('t-actions'), body.index('t-tick'),
                        "the checkbox should be the leftmost cell")

    def test_the_score_is_not_the_last_column(self):
        import app as app_mod
        for columns, key in ((app_mod.COLLECTION_COLUMNS, "career_score"),
                             (app_mod.TASTING_COLUMNS, "total")):
            shown = [c["key"] for c in columns if c["default"]]
            self.assertLess(shown.index(key), 3, "the score is buried again: %s" % shown)

    def test_a_collection_row_opens_the_bottle_scored_or_not(self):
        """Otherwise finding the review behind a score means knowing to switch mode and filter —
        and a bottle with no review yet, which is most of an unscored shelf, could not be opened."""
        src = self.source()
        self.assertIn('const openable = T.mode === "collection";', src)
        self.assertIn("onclick: openable ? () => openSpirit(r) : null,", src)
        self.assertNotIn("function showReviewsOf(", src)


class TestSearchIsCaseInsensitiveEverywhere(unittest.TestCase):
    """`a + b.toLowerCase()` lowercases only b. The search terms are lowercased, so every field
    outside the brackets keeps its capitals and matches nothing — and it fails silently, as an
    empty result rather than an error. This was found once on the phone and was still here."""

    def sources(self):
        for folder in ("static", "docs"):
            for path in sorted((ROOT / folder).glob("*.js")):
                src = path.read_text(encoding="utf-8")
                src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
                yield path, re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)

    def test_no_haystack_lowercases_only_its_last_piece(self):
        offenders = []
        for path, src in self.sources():
            for match in re.finditer(r"const hay = (.+?);", src, re.DOTALL):
                expr = match.group(1).strip()
                if "+" not in expr:
                    continue                     # a single literal lowercases whole
                if not (expr.startswith("(") and expr.endswith(").toLowerCase()")):
                    offenders.append(f"{path.parent.name}/{path.name}: {expr[:70]}")
        self.assertEqual(offenders, [], "a concatenated haystack must be bracketed first")


class TestAnOldSittingCanBeReached(AppCase):
    """Edit and Delete existed but only on the card still on screen, which meant they were
    reachable for about as long as it took to press Score another. The list of sittings is the
    only list of individual cards there is, so that is where they belong."""

    def card(self, **over):
        r = self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD), **over})
        self.assertIn(r.status_code, (200, 201), r.get_json())
        return r.get_json()["tasting"]

    def test_one_sitting_can_be_fetched_by_id(self):
        """The table hands the id to the sheet; without this there is no way to load it back."""
        made = self.card()
        got = self.c.get("/api/tasting/%s" % made["tasting_id"])
        self.assertEqual(got.status_code, 200)
        self.assertEqual(got.get_json()["tasting"]["tasting_id"], made["tasting_id"])

    def test_fetching_gives_the_latest_revision(self):
        made = self.card()
        self.card(tasting_id=made["tasting_id"], scores=dict(EXAMPLE_CARD, flavor=3))
        got = self.c.get("/api/tasting/%s" % made["tasting_id"]).get_json()["tasting"]
        self.assertEqual(got["revision"], 2)
        self.assertEqual(got["scores"]["flavor"], 3)

    def test_a_deleted_sitting_cannot_be_fetched(self):
        made = self.card()
        self.c.delete("/api/tasting/%s" % made["tasting_id"])
        self.assertEqual(self.c.get("/api/tasting/%s" % made["tasting_id"]).status_code, 404)

    def test_an_unknown_id_is_not_found(self):
        self.assertEqual(self.c.get("/api/tasting/T-nope").status_code, 404)

    def test_the_sittings_table_carries_the_id_the_actions_need(self):
        self.card()
        rows = self.c.get("/api/table/tastings").get_json()["rows"]
        self.assertTrue(all(r.get("tasting_id") for r in rows))

    def test_every_sitting_is_published_for_the_phone(self):
        """The phone can only act on what it can see, and a collection scored at a desk leaves it
        nothing of its own."""
        import collection as collection_mod
        made = self.card()
        stub = types.SimpleNamespace(errors=[], rows={"Bottle": FIXTURE_SNAPSHOT["spirits"]},
                                     snapshot=lambda: FIXTURE_SNAPSHOT)
        with mock.patch.object(collection_mod, "load", return_value=stub):
            self.assertEqual(self.c.post("/api/refresh").status_code, 200)
        published = json.loads((self.tmp / "journal" / "snapshot" / "careers.json")
                               .read_text(encoding="utf-8"))
        sittings = published["sittings"]["B-18"]
        self.assertEqual(len(sittings), 1)
        self.assertEqual(sittings[0]["tasting_id"], made["tasting_id"])
        self.assertEqual(sittings[0]["scores"], dict(EXAMPLE_CARD))
        self.assertIn("revision", sittings[0], "without this the phone cannot write the next one")


class TestThePickersIdentifyTheRelease(unittest.TestCase):
    """A picker is where you choose *between* bottles, so it needs what tells them apart more than
    any finished view does. Three here are called George T. Stagg; the proof and the release year
    are the only things that separate them."""

    def source(self, name):
        src = (ROOT / "static" / name).read_text(encoding="utf-8")
        src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
        return re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)

    def body(self, src, name):
        """One function's text. Comments are stripped by then, so the section banners cannot be
        used as boundaries — the next function is."""
        start = src.index("function %s(" % name)
        nxt = src.find("function ", start + len(name) + 12)
        return src[start:nxt if nxt != -1 else len(src)]

    def test_the_score_picker_shows_proof_and_year(self):
        block = self.body(self.source("app.js"), "renderResults")
        self.assertIn("s.proof", block)
        self.assertIn("s.release_year", block)

    def test_the_compare_picker_shows_proof_and_year(self):
        block = self.body(self.source("compare.js"), "results")
        self.assertIn("s.proof", block)
        self.assertIn("s.release_year", block)


class TestAutosaveOnTheDesktop(unittest.TestCase):
    """The localStorage mirror lives in one browser profile. Autosave puts the work in the journal
    itself, as a draft, which is the thing that actually survives."""

    def source(self, name="app.js"):
        src = (ROOT / "static" / name).read_text(encoding="utf-8")
        src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
        return re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)

    def test_autosave_writes_a_draft(self):
        src = self.source()
        self.assertIn('cardBody(p, "draft")', src)

    def test_it_hangs_off_the_same_signal_as_the_local_draft(self):
        src = self.source()
        self.assertIn("scheduleAutosave()", src)

    def test_finishing_revises_the_autosaved_card(self):
        """Otherwise every autosaved card would be followed by a second, complete one beside it."""
        src = self.source()
        block = src[src.index("function cardBody("):src.index("let autosaveTimer")]
        self.assertIn("if (p.tasting_id) body.tasting_id = p.tasting_id;", block)

    def test_autosave_and_submit_describe_the_card_the_same_way(self):
        """One builder, so a draft cannot quietly differ from what finishing it would write."""
        src = self.source()
        self.assertEqual(src.count("function cardBody("), 1)
        self.assertIn('cardBody(p, "submitted")', src)

    def test_it_does_not_write_a_revision_that_says_nothing(self):
        src = self.source()
        self.assertIn("fingerprint === autosavedAs", src)

    def test_a_submitted_card_can_be_corrected_or_removed(self):
        src = self.source()
        self.assertIn('id: "edit-card"', src)
        self.assertIn('id: "delete-card"', src)
        self.assertIn('method: "DELETE"', src)


class TestCompareOffersOnlyWhatCanBeCompared(unittest.TestCase):
    """Comparing an unscored bottle produces an empty column, so offering the whole collection is
    offering hundreds of dead ends."""

    def source(self, name="compare.js"):
        src = (ROOT / "static" / name).read_text(encoding="utf-8")
        src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
        return re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)

    def test_the_picker_is_limited_to_scored_spirits(self):
        src = self.source()
        self.assertIn("C.scored.has(s.code)", src)

    def test_it_shows_everything_if_that_list_cannot_be_fetched(self):
        """Failing closed here would leave an empty picker and no way to compare at all."""
        src = self.source()
        block = src[src.index("async function loadScored"):]
        self.assertIn("C.scored = null", block[:400])
        self.assertIn("!C.scored ||", src)

    def test_the_scored_list_is_refetched_after_a_refresh(self):
        block = self.source()
        self.assertIn("C.data = null; C.scored = null;", block)

    def test_a_column_names_the_code_as_well_as_the_bottle(self):
        """Three bottles in this collection are called George T. Stagg. Two columns under the
        same heading is exactly when you need to tell them apart."""
        self.assertIn("it.code", self.source())


class TestNothingIsSilentlyTruncated(unittest.TestCase):
    """A `.slice(0, n)` in a picker hides bottles the collection really has. On a 375-bottle
    collection the score list simply ended at B-60 and the compare list at 25, with nothing on
    screen to say either had stopped early."""

    def source(self, name):
        src = (ROOT / "static" / name).read_text(encoding="utf-8")
        src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
        return re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)

    def test_the_score_picker_shows_every_match(self):
        self.assertNotIn("list.slice(", self.source("app.js"))

    def test_the_compare_picker_shows_every_match(self):
        self.assertNotIn("list.slice(", self.source("compare.js"))

    def test_the_score_picker_says_how_many_it_is_showing(self):
        """The count is what makes a future cap visible rather than silent."""
        self.assertIn("picker-count", self.source("app.js"))


class TestCompareOpensOnEveryScore(AppCase):
    """The Compare view opens on a table of everything that has been scored — the total, the
    medal and the whole breakdown across — sortable by any column, as the phone's now does. The
    columns of bars for a chosen few are its second view."""

    def source(self, name="compare.js"):
        src = (ROOT / "static" / name).read_text(encoding="utf-8")
        src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
        return re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)

    def test_the_server_already_sends_what_a_row_needs(self):
        """No endpoint of its own: the collection table's rows carry the career figures and the
        exact category means. If one of these went missing the column would be dashes for ever,
        so the values are checked, not the names."""
        self._post({"spirit_id": "B-18", "scores": EXAMPLE_CARD})
        row = {r["code"]: r for r in
               self.c.get("/api/table/collection").get_json()["rows"]}["B-18"]
        self.assertEqual((row["career_score"], row["n"], row["best"], row["worst"]), (66, 1, 66, 66))
        self.assertEqual(row["medal"], "Bronze")
        self.assertEqual(row["score_per_dollar"], 0.66, "66 points for 100 dollars")
        self.assertEqual(row["category_means"], {k: float(v) for k, v in EXAMPLE_CARD.items()})
        unscored = {r["code"]: r for r in
                    self.c.get("/api/table/collection").get_json()["rows"]}["S-1"]
        self.assertEqual(unscored["n"], 0, "and this is how an unscored row is told and left out")

    def test_the_view_opens_on_the_table(self):
        src = self.source()
        self.assertIn('view: "scores",', src)
        self.assertIn('if (C.view === "scores") { renderScores(); return; }', src)
        self.assertIn('way("scores", "All scores"), way("side", "Side by side")', src)
        self.assertIn('api("/api/table/collection")', src)
        self.assertIn("r.n > 0 && r.career_score !== null", src, "only what has a score")

    def test_a_flight_still_opens_side_by_side(self):
        """"Compare pours" on a flight is a head-to-head from one night; it must not land on a
        table of the whole collection."""
        src = self.source()
        opened = src[src.index("async function open("):src.index("function flightForm(")]
        self.assertIn('C.sessionId = opts.session; C.view = "side";', opened)
        pinned = src[src.index("function fromSession("):src.index("async function loadScored(")]
        self.assertIn('C.view = "side";', pinned)

    def test_every_category_in_the_rubric_has_a_column(self):
        src = self.source()
        cols = src[src.index("function scoreColumns("):src.index("const rowName")]
        self.assertIn("...cats.map((c) => ({ key: `cat:${c.key}`, label: c.label || c.key, max: c.max,", cols)
        for key in ('"total"', '"medal"', '"flavour"', '"n"', '"best"', '"worst"', '"per_dollar"'):
            self.assertIn("key: " + key, cols)
        for name in ("aesthetics", "value"):
            self.assertNotIn(f'"{name}"', cols, "what is not flavour is the rubric's to say")

    def test_the_flavor_total_is_summed_exactly_and_rounded_once(self):
        """Ten rounded means added up drift by as much as half a point (SPEC.md §3.6)."""
        src = self.source()
        cols = src[src.index("function scoreColumns("):src.index("const rowName")]
        self.assertIn("halfUp1(flavour.reduce((a, k) => a + mean(r, k), 0))", cols)
        self.assertIn("flavour.every((k) => mean(r, k) !== null)", cols,
                      "a spirit missing a category has no flavor total, not a low one")
        self.assertIn("flavour.length && flavour.length < cats.length", cols)

    def test_any_column_sorts_it_and_blanks_always_sink(self):
        src = self.source()
        self.assertIn("onclick: () => sortScores(c.key)", src)
        order = src[src.index("function orderScores("):src.index("function sortScores(")]
        self.assertLess(order.index("blank(x) || blank(y)"), order.index("C.desc ?"))
        self.assertIn("a.n !== b.n ? b.n - a.n", order, "a 90 from four nights outranks a 90 from one")
        pick = src[src.index("function sortScores("):src.index("function renderScores(")]
        self.assertIn('C.desc = key !== "name";', pick, "a score starts from the top, a name from A")

    def test_medals_sort_by_standing(self):
        src = self.source()
        self.assertIn("of: (r) => medalRank(r.medal)", src)
        self.assertIn("state.config.rubric.bands", src)

    def test_the_header_row_and_the_name_column_stay_put(self):
        css = (ROOT / "static" / "style.css").read_text(encoding="utf-8")

        def rule(selector):
            block = css[css.index(selector + " {"):]
            return block[:block.index("}")]
        self.assertIn("overflow: auto", rule(".sc-wrap"))
        self.assertIn("max-height: calc(100vh", rule(".sc-wrap"), "the pane scrolls, so the header has something to stick to")
        self.assertIn("position: sticky", rule(".sc-table th"))
        self.assertIn("position: sticky", rule(".sc-table .sc-name"))
        self.assertIn("left: 0", rule(".sc-table .sc-name"))
        self.assertIn("border-collapse: separate", rule(".sc-table"))

    def test_a_row_opens_its_sittings_and_typing_keeps_its_place(self):
        src = self.source()
        self.assertIn("onclick: () => showSittingsFor(r.code)", src)
        self.assertIn("oninput: (e) => { C.find = e.target.value; paintScores(); }", src)
        paint = src[src.index("function paintScores("):src.index("function addCode(")]
        self.assertNotIn('class: "t-search"', paint, "the box is not redrawn under the cursor")

    def test_a_new_score_is_in_the_table_the_next_time_it_is_opened(self):
        src = self.source()
        self.assertIn("function invalidate() { C.data = null; C.scored = null; C.rows = null; }", src)


class TestTheDemoApp(unittest.TestCase):
    """tools/demo_app.py runs the desktop app on invented data so a screen can be looked at. It
    must not be able to reach anything real."""

    def test_everything_it_touches_is_temporary(self):
        src = (ROOT / "tools" / "demo_app.py").read_text(encoding="utf-8")
        self.assertIn("tempfile.TemporaryDirectory(", src)
        self.assertIn('master=str(folder / "no-such-workbook.xlsx")', src)
        self.assertIn('app_folder=str(folder / "journal")', src)
        self.assertNotIn("OneDrive", src.split('"""', 2)[2], "no real path appears in the code")

    def test_it_builds_a_table_worth_looking_at(self):
        import demo_app
        with tempfile.TemporaryDirectory(prefix="demo-test-") as tmp:
            client = demo_app.build(Path(tmp)).test_client()
            rows = client.get("/api/table/collection").get_json()["rows"]
        scored = [r for r in rows if r["n"]]
        self.assertGreater(len(scored), 15)
        self.assertIn("Encounter", {r["source"] for r in scored}, "a bar pour, scored")
        self.assertTrue(any(r["owned"] is False and r["source"] == "Bottle" for r in scored),
                        "a finished bottle that was scored while it lasted")


class TestTheTablesFiltersTakeSeveralValues(unittest.TestCase):
    """Each filter was a drop-down that took one value, so "bourbon or rye" could not be asked,
    and "scored only" had no opposite. A filter is a list of ticks now."""

    def source(self):
        src = (ROOT / "static" / "table.js").read_text(encoding="utf-8")
        src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
        return re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)

    def test_a_facet_holds_a_list(self):
        src = self.source()
        self.assertIn('filters: { q: "", type: [], region: [], rarity: [], status: [], source: [],', src)
        self.assertIn("for (const k of facets) if (f[k].length && !f[k].includes(r[k])) return false;", src)

    def test_a_tick_adds_a_value_and_another_takes_it_off(self):
        src = self.source()
        menu = src[src.index("const facetMenu = (key) =>"):src.index("const controls = ")]
        self.assertIn('type: "checkbox", checked: picked.includes(v)', menu)
        self.assertIn("f[key] = e.target.checked ? [...f[key], v] : f[key].filter((x) => x !== v);", menu)
        self.assertIn('onclick: () => { f[key] = []; render(); } }, "Clear")', menu)

    def test_the_list_stays_open_while_it_is_being_ticked(self):
        """The table is redrawn on every tick, toolbar and all. A list that shut each time would
        make two choices four clicks."""
        src = self.source()
        menu = src[src.index("const facetMenu = (key) =>"):src.index("const controls = ")]
        self.assertIn('open: T.openFacet === key ? "" : null', menu)
        self.assertIn("again.scrollTop = at;", menu, "and it keeps its place if it had been scrolled")
        self.assertIn('if (!T.openFacet || e.target.closest(".t-facet")) return;', src,
                      "a click anywhere else is what closes it")

    def test_the_button_says_what_is_ticked(self):
        src = self.source()
        menu = src[src.index("const facetMenu = (key) =>"):src.index("const controls = ")]
        self.assertIn('shown.length <= 2 ? `${name}: ${shown.join(", ")}` : `${name} · ${shown.length}`', menu)

    def test_not_scored_can_be_asked_for(self):
        src = self.source()
        self.assertIn('el("option", { value: "unscored" }, "Not scored")', src)
        self.assertIn('if (f.scored === "unscored" && isScored(r)) return false;', src)
        self.assertIn("const isScored = (r) => r.n > 0 || (r.total !== undefined && r.total !== null);", src,
                      "a draft review has no total yet, and is not scored")

    def test_a_filter_with_no_control_on_this_list_is_not_applied_to_it(self):
        """A review has no status or rarity. Ticking Opened on the collection used to empty
        "Every review" with nothing on screen to say why."""
        src = self.source()
        block = src[src.index("function filtered("):src.index("function sorted(")]
        self.assertIn("const facets = FACETS.filter((k) => rows().some((r) => r[k]));", block)

    def test_opening_one_spirits_sittings_clears_every_tick(self):
        src = self.source()
        focus = src[src.index("function focus(code) {"):]
        self.assertIn("type: [], region: [], rarity: [], status: [], source: []", focus)
        self.assertIn('scored: "all"', focus)

    def test_the_list_of_ticks_floats_over_the_table(self):
        css = (ROOT / "static" / "style.css").read_text(encoding="utf-8")
        rule = css[css.index(".t-facet-menu {"):]
        rule = rule[:rule.index("}")]
        self.assertIn("position: absolute", rule)
        self.assertIn("max-height: 320px", rule)
        self.assertIn("overflow: auto", rule)


class TestMovingAReview(AppCase):
    """POST /api/tasting/<id>/move: a review scored against the wrong bottle goes to the right
    one, as the next revision of the same card. The desktop offers it beside Edit and Delete."""

    def card(self, **over):
        r = self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD), **over})
        self.assertIn(r.status_code, (200, 201), r.get_json())
        return r.get_json()["tasting"]

    def journal(self):
        return store_mod.Journal(self.tmp / "journal", rubric_mod.load_rubric()).ensure()

    def move(self, tasting_id, to, client=None):
        return (client or self.c).post("/api/tasting/%s/move" % tasting_id, json={"spirit_id": to})

    def rows(self, client=None):
        got = (client or self.c).get("/api/table/collection").get_json()["rows"]
        return {r["code"]: r for r in got}

    def test_the_review_and_its_score_go_to_the_other_bottle(self):
        made = self.card()
        r = self.move(made["tasting_id"], "S-1")
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertEqual((body["moved_from"], body["moved_to"]), ("B-18", "S-1"))
        self.assertEqual(body["tasting"]["revision"], made["revision"] + 1)
        rows = self.rows()
        self.assertFalse(rows["B-18"]["n"], "the bottle it left must stop counting it")
        self.assertEqual((rows["S-1"]["n"], rows["S-1"]["career_score"]), (1, made["total"]))
        reviews = self.c.get("/api/table/tastings").get_json()["rows"]
        self.assertEqual([(t["tasting_id"], t["code"]) for t in reviews], [(made["tasting_id"], "S-1")])

    def test_nothing_on_the_card_is_retyped(self):
        made = self.card(venue="The back bar", notes={"nose": "toffee", "overall": "again, please"})
        self.move(made["tasting_id"], "S-1")
        live = self.journal().tastings()[0]
        for key in ("scores", "notes", "venue", "date", "total", "medal"):
            self.assertEqual(live[key], made[key], key)
        self.assertEqual(live["moved_from"], "B-18", "the card says where it came from")
        files = sorted(p.name for p in (self.tmp / "journal" / "tastings").glob("*.json"))
        self.assertEqual(files, ["%s-r2.json" % made["tasting_id"]],
                         "no copy is left under the bottle it was moved from")

    def test_what_cannot_be_moved_is_refused_with_the_reason(self):
        made = self.card()
        self.assertEqual(self.move(made["tasting_id"], "B-18").status_code, 400, "already there")
        self.assertEqual(self.move(made["tasting_id"], "B-999").status_code, 404, "no such bottle")
        self.assertEqual(self.move(made["tasting_id"], "").status_code, 400, "nowhere to go")
        self.assertEqual(self.move("T-never-was", "S-1").status_code, 404)
        self.c.delete("/api/tasting/%s" % made["tasting_id"])
        self.assertEqual(self.move(made["tasting_id"], "S-1").status_code, 404, "deleted")
        self.assertEqual(self.journal().tastings(), [])

    def test_a_finished_bottle_can_receive_one(self):
        """It takes no new pours, but this is not a pour: it is where the card always belonged."""
        made = self.card()
        spirits = [dict(sp, status="Finished", owned=False) if sp["code"] == "S-1" else sp
                   for sp in FIXTURE_SNAPSHOT["spirits"]]
        self.snap.write_text(json.dumps(dict(FIXTURE_SNAPSHOT, spirits=spirits)), encoding="utf-8")
        client = app_mod.create_app(
            "config.yaml", app_folder=str(self.tmp / "journal"), snapshot_path=str(self.snap),
            master="Z:/nonexistent/x.xlsx", rollup=str(self.tmp / "r.xlsx"),
            backups=str(self.tmp / "b")).test_client()
        self.assertEqual(client.post("/api/tasting", json={"spirit_id": "S-1",
                         "scores": dict(EXAMPLE_CARD)}).status_code, 409, "the rule this is not")
        self.assertEqual(self.move(made["tasting_id"], "S-1", client).status_code, 200)

    def test_a_bar_pour_is_named_by_its_code_and_stored_by_its_uid(self):
        """The table shows X- codes; cards name a pour by its uid. The server does the turning."""
        j = self.journal()
        enc = j.write_encounter(name="Something From The Back Bar", entered_from="phone")
        j.write_tasting(spirit_id=enc["encounter_uid"], scores=dict(EXAMPLE_CARD), entered_from="phone")
        made = self.card()
        pour = self.c.get("/api/spirits").get_json()["encounters"][0]["code"]
        self.assertTrue(pour.startswith("X-"), pour)

        r = self.move(made["tasting_id"], pour)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["moved_to"], pour)
        self.assertEqual({t["spirit_id"] for t in self.journal().tastings()}, {enc["encounter_uid"]})
        back = self.move(made["tasting_id"], "B-18")              # and out again, by the same door
        self.assertEqual((back.status_code, back.get_json()["moved_from"]), (200, pour))

    def test_the_phone_is_given_what_a_correction_must_not_lose(self):
        """The phone writes a whole card when it revises or moves one, from the published copy.
        A copy without the flight and the pour price cost a moved sitting both."""
        import collection as collection_mod
        self.card(pour_price=18.0, pour_size_oz=1.5, tags=["neat"])
        stub = types.SimpleNamespace(errors=[], rows={"Bottle": FIXTURE_SNAPSHOT["spirits"]},
                                     snapshot=lambda: FIXTURE_SNAPSHOT)
        with mock.patch.object(collection_mod, "load", return_value=stub):
            self.assertEqual(self.c.post("/api/refresh").status_code, 200)
        published = json.loads((self.tmp / "journal" / "snapshot" / "careers.json")
                               .read_text(encoding="utf-8"))["sittings"]["B-18"][0]
        for key in app_mod.PUBLISHED_CARD_EXTRAS:
            self.assertIn(key, published)
        self.assertEqual((published["pour_price"], published["pour_size_oz"], published["tags"],
                          published["status"]), (18.0, 1.5, ["neat"], "submitted"))


class TestTheDesktopMovesAndGathers(unittest.TestCase):
    """The wiring on the desktop page: Move beside Edit and Delete, and the Score picker showing
    one row for a name held more than once."""

    def setUp(self):
        self.table = (ROOT / "static" / "table.js").read_text(encoding="utf-8")
        self.app = (ROOT / "static" / "app.js").read_text(encoding="utf-8")

    def test_every_review_row_offers_move(self):
        actions = self.table[self.table.index('tr.prepend(el("td", { class: "t-actions" }'):]
        actions = actions[:actions.index('tr.prepend(el("td", { class: "t-tick" }')]
        self.assertLess(actions.index("editSitting(r)"), actions.index("moveSitting(r)"))
        self.assertLess(actions.index("moveSitting(r)"), actions.index("removeSitting(r)"))

    def test_a_move_goes_to_the_server_and_everything_derived_is_read_again(self):
        fn = self.table[self.table.index("function moveSitting(row)"):]
        fn = fn[:fn.index("async function removeSitting(row)")]
        self.assertIn("postJSON(`/api/tasting/${encodeURIComponent(row.tasting_id)}/move`", fn)
        for call in ("invalidate();", "CompareView.invalidate();", "AnalysisView.invalidate();",
                     "await load(true);", "loadSpirits();"):
            self.assertIn(call, fn)
        self.assertIn("window.confirm(", fn, "a row in a long list is easy to mis-click")
        self.assertIn("send(r.moved_from, true)", fn, "and a mistake has to be undoable")
        self.assertIn("sameBottleKey(s) === sameAs", fn, "the other bottles of the name come first")

    def test_the_picker_gathers_same_named_bottles(self):
        fn = self.app[self.app.index("function renderResults()"):]
        fn = fn[:fn.index("\nfunction ")]
        self.assertIn("for (const g of groupSameBottles(list))", fn)
        self.assertIn("if (g.members.length === 1) { ul.append(row(g.members[0])); continue; }", fn)
        self.assertIn("bottleLabel(s)", fn, "a member is named by its special note, year and status")

    def test_the_two_front_ends_agree_on_what_the_same_bottle_is(self):
        """Same distillery, same name, same sheet — a bottle and a sample are never put together.
        The phone's copy of the rule is run for real in test_phone_js.py."""
        phone = (ROOT / "docs" / "store.js").read_text(encoding="utf-8")
        for src in (self.app, phone):
            self.assertIn('const GROUPED_SHEETS = ["Bottle", "Miniature", "Sample"];', src)
        self.assertIn("const parts = [s.type, s.special_note || s.notes,", self.app)
        self.assertIn('const specialNote = (s) => String((s && (s.special_note || s.notes)) ?? "").trim();',
                      phone)
        self.assertIn("const parts = [s.type, specialNote(s),", phone)
        self.assertIn("return name ? `${s._sheet}|${foldedName(s.distillery)}|${name}` : null;", self.app)
        self.assertIn("return name ? `${s._sheet}|${folded(s.distillery)}|${name}` : null;", phone)

class TestRankByHasTwoPresets(unittest.TestCase):
    """Rank by: Everything, and Flavor only. There were six presets built from every combination,
    and on a machine whose config marked nothing "Flavour 100" and "Everything 100" were the same
    ranking under two names."""

    def setUp(self):
        src = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.fn = src[src.index("function lensPresets()"):]
        self.fn = self.fn[:self.fn.index("\n}\n")]
        self.table = (ROOT / "static" / "table.js").read_text(encoding="utf-8")

    def test_the_presets_are_everything_then_flavor_only(self):
        self.assertEqual(re.findall(r'id: "?([^",]+)"?,', self.fn), ["all", "flavour"])
        self.assertLess(self.fn.index("Everything ${total(cats)}"), self.fn.index("Flavor only ${total(flavour)}"))
        self.assertNotIn("flavour+", self.fn, "the in-between mixes are what Custom is for")

    def test_flavor_only_is_not_offered_when_it_would_be_everything(self):
        self.assertIn("if (flavour.length && flavour.length < cats.length) {", self.fn)

    def test_the_table_opens_on_the_whole_card(self):
        self.assertIn("if (!T.lens) T.lens = { ...lensPresets()[0], custom: false };", self.table)

    def test_the_page_is_told_which_categories_are_flavour(self):
        import yaml
        cfg = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
        cats = rubric_mod.Rubric(cfg["rubric"]).as_config()["categories"]
        self.assertEqual(sum(c["max"] for c in cats if c["flavour"]), 90)
        self.assertEqual(sum(c["max"] for c in cats), 100)

class TestNoSettingDoesNothing(unittest.TestCase):
    """config.example.yaml is what a new machine's settings are written from. It carried an `auth`
    block left from the browser sign-in and an `aggregate` block offering a choice of rounding —
    neither read by anything. A setting that does nothing is a promise the app does not keep."""

    def setUp(self):
        import yaml
        self.example = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
        self.code = "\n".join(p.read_text(encoding="utf-8")
                              for p in list(ROOT.glob("*.py")) + list((ROOT / "tools").glob("*.py")))

    def test_every_section_is_one_the_app_reads(self):
        for section in self.example:
            self.assertRegex(self.code, r"""cfg(\.get\(|\[)\s*["']%s["']""" % section,
                             "%s: is in the template and nothing reads it" % section)

    def test_every_setting_in_a_section_is_named_somewhere_in_the_code(self):
        for section, body in self.example.items():
            for key in (body if isinstance(body, dict) else {}):
                self.assertRegex(self.code, r"""["']%s["']""" % key, "%s.%s is never read" % (section, key))

    def test_the_desktop_rounds_the_way_the_server_does(self):
        """One helper, used for every figure the page sums itself."""
        app_js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("const halfUp1 = (v) => Math.round(Math.round(v * 1000) / 100) / 10;", app_js)
        self.assertIn("return halfUp1(sum);", app_js)
        self.assertNotIn("Math.round(sum * 10) / 10", app_js)

class TestTheReviewsSayWhoseTheyAre(unittest.TestCase):
    """Opening a spirit from the table, the scores or the picker listed its reviews and nothing
    about the spirit — not even the workbook's note that tells one bottle of a name from the next."""

    def setUp(self):
        self.table = (ROOT / "static" / "table.js").read_text(encoding="utf-8")
        self.css = (ROOT / "static" / "style.css").read_text(encoding="utf-8")
        fn = self.table[self.table.index("function spiritCard(list)"):]
        self.card = fn[:fn.index("\n  function ")]

    def test_the_card_stands_above_the_table(self):
        self.assertIn("[toolbar(list), spiritCard(list), tableEl(list), footer(list)].filter(Boolean)",
                      self.table)

    def test_it_shows_the_special_note_and_the_comment(self):
        self.assertIn('note("Special note", sp.special_note || sp.notes)', self.card)
        self.assertIn('note("Comment", sp.comment)', self.card)

    def test_it_is_shown_only_for_one_spirits_reviews(self):
        self.assertIn('if (T.mode !== "tastings") return null;', self.card)
        self.assertIn("if (!sp || (!T.back && !list.every((r) => r.code === code))) return null;", self.card)

    def test_the_score_sheets_fields_keep_their_widths(self):
        """Built as `field-${key}`, so a search for the class name finds no use of it — which is
        how these three rules came to be deleted as unused, and the fields to lose their size."""
        app_js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("class: `field field-${extra.cls || key}`", app_js)
        for rule in (".field-date input { width: 150px; }", ".field-venue input { width: 220px; }",
                     ".field-price input, .field-size input { width: 96px; }"):
            self.assertIn(rule, self.css)

class TestBookOrderOnTheDesktop(unittest.TestCase):
    """The workbook's own sort — distillery, type, name, year, size — offered beside the orders
    that were there: in the Score list, and over the collection in the Table."""

    def setUp(self):
        self.app = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.table = (ROOT / "static" / "table.js").read_text(encoding="utf-8")
        self.html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")

    @staticmethod
    def rule(src):
        """The rule's text with its indentation taken off, so the two copies can be compared."""
        block = src[src.index("function bookOrder(a, b) {"):]
        block = block[:block.index("\n}") if block.index("\n}") < block.index("\n  }") else block.index("\n  }")]
        return [line.strip() for line in block.splitlines()]

    def test_the_phone_and_the_desktop_sort_by_the_same_rule(self):
        phone = (ROOT / "docs" / "store.js").read_text(encoding="utf-8")
        self.assertEqual(self.rule(self.app), self.rule(phone))
        for src in (self.app, phone):
            self.assertIn('const BOOK_ORDER = "distillery, type, name, year, size";', src)

    def test_the_rule_is_distillery_type_name_year_size(self):
        rule = " ".join(self.rule(self.app))
        keys = ["a.distillery, b.distillery", "a.type, b.type", "a.name, b.name",
                "a.release_year", "size(a), size(b)", "a.code"]
        at = [rule.index(k) for k in keys]
        self.assertEqual(at, sorted(at), "the levels are in the workbook's order")

    def test_the_score_list_can_be_put_in_book_order_and_remembers_it(self):
        self.assertIn('<option value="shelf">Shelf order</option>', self.html)
        self.assertIn('<option value="book">Book order</option>', self.html)
        self.assertIn('if (state.order === "book") list = [...list].sort(bookOrder);', self.app)
        self.assertIn("localStorage.setItem(ORDER_KEY, state.order)", self.app)

    def test_the_table_sorts_the_collection_in_book_order(self):
        self.assertIn('if (key === "book") return [...list].sort((a, b) => bookOrder(a, b) * mult);',
                      self.table)
        self.assertIn('T.sort.collection = { key: "book", dir: "asc" };', self.table)
        self.assertIn("T.sort.collection = T.sortBeforeBook || { ...DEFAULT_SORT.collection };", self.table,
                      "a second press puts back the order that was there")

    def test_the_rows_carry_what_the_rule_reads(self):
        """A level the row does not carry is a blank on every row, and silently sorts nothing."""
        client = AppCase()
        client.setUp()
        try:
            row = client.c.get("/api/table/collection").get_json()["rows"][0]
        finally:
            client.tearDown()
        for key in ("distillery", "type", "name", "release_year", "size_oz", "code"):
            self.assertIn(key, row)

class TestTheTableShowsAge(AppCase):
    """A house's 15, 20 and 23 year share every other word of their name. Age stands beside the
    name, in the collection and in the list of reviews."""

    def test_age_is_shown_by_default_right_after_the_name(self):
        for path in ("/api/table/collection", "/api/table/tastings"):
            cols = self.c.get(path).get_json()["columns"]
            keys = [c["key"] for c in cols]
            self.assertEqual(keys[keys.index("display_name") + 1], "age", path)
            self.assertTrue(next(c for c in cols if c["key"] == "age")["default"], path)
            self.assertEqual(keys.count("age"), 1, path)

    def test_a_review_row_carries_its_bottles_age(self):
        """Declared is not enough: a column the row builder does not copy is a dash for ever."""
        self._post({"spirit_id": "S-1", "scores": dict(EXAMPLE_CARD)})
        self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD)})
        rows = {r["code"]: r for r in self.c.get("/api/table/tastings").get_json()["rows"]}
        self.assertEqual(rows["S-1"]["age"], 8.0)
        self.assertEqual((rows["B-18"]["age"], rows["B-18"]["age_label"]), (None, "NAS"))

    def test_a_bar_pours_age_is_split_the_same_way(self):
        j = store_mod.Journal(self.tmp / "journal", rubric_mod.load_rubric()).ensure()
        for name, age in (("Twelve", 12), ("No Statement", "NAS")):
            enc = j.write_encounter(name=name, age=age, entered_from="phone")
            j.write_tasting(spirit_id=enc["encounter_uid"], scores=dict(EXAMPLE_CARD), entered_from="phone")
        rows = {r["display_name"]: r for r in self.c.get("/api/table/tastings").get_json()["rows"]}
        self.assertEqual(rows["Twelve"]["age"], 12)
        self.assertEqual((rows["No Statement"]["age"], rows["No Statement"]["age_label"]), (None, "NAS"))

    def test_the_cell_says_years_or_the_workbooks_word(self):
        src = (ROOT / "static" / "table.js").read_text(encoding="utf-8")
        self.assertIn('return years !== null ? `${years} yr` : (row.age_label || null);', src)
        self.assertIn('if (col.key === "age") {', src)
        self.assertIn('c.key === "age" ? (r.age ?? r.age_label)', src, "and the CSV carries it too")


class TestOpeningABottleAndComingBack(unittest.TestCase):
    """Click a bottle in the collection: its details, its reviews under them — and Back puts the
    table back exactly: the filters, the order, the place. Opening one used to write its code
    over the search box and leave the way back to be rebuilt by hand."""

    def setUp(self):
        self.src = (ROOT / "static" / "table.js").read_text(encoding="utf-8")

    def fn(self, start):
        block = self.src[self.src.index(start):]
        return block[:block.index("\n  }\n") + 5]

    def test_opening_keeps_a_copy_of_what_the_table_was_showing(self):
        opened = self.fn("async function openSpirit(row) {")
        for kept in ("filters: { ...f, type: [...f.type], region: [...f.region], rarity: [...f.rarity],",
                     "sort: { ...T.sort.collection },", "y: window.scrollY"):
            self.assertIn(kept, opened)
        self.assertLess(opened.index("T.back = {"), opened.index("focus(row.code);"),
                        "the copy is taken before the filters are replaced")

    def test_back_puts_the_filters_the_order_and_the_place_back(self):
        closed = self.fn('async function closeSpirit(mode = "collection") {')
        for restored in ("T.filters = back.filters;", "T.sort.collection = back.sort;",
                         "window.scrollTo(0, back.y);", "T.back = null;"):
            self.assertIn(restored, closed)

    def test_the_way_back_stands_above_the_bottle_whatever_else_is_true(self):
        bar = self.fn("function bottleBar(list) {")
        self.assertIn('onclick: () => closeSpirit() }, "← Back to the table")', bar)
        self.assertIn("if (T.back) return bottleBar(list);", self.fn("function toolbar(list) {"))
        card = self.fn("function spiritCard(list) {")
        self.assertIn("(T.back && T.back.row.code === code ? T.back.row : null)", card,
                      "the card is there even for a bottle since deleted from the workbook")
        self.assertIn("const code = T.back ? T.back.row.code : (T.filters.q || \"\").trim();", card)

    def test_an_opened_bottle_has_none_of_the_tables_filters_on_its_page(self):
        """A search box left there was a way to wander off the bottle with it still "open": no
        card, no way back, no Clear filters, and the old filters waiting to reappear."""
        bar = self.fn("function bottleBar(list) {")
        for control in ("t-search", "facetMenu", 'aria-label": "Scored"', "t-clear", "modeBtn", "Book order"):
            self.assertNotIn(control, bar)
        self.assertIn('"Columns"', bar)

    def test_a_bottle_is_opened_once(self):
        """A double click's second press saved the bottle's own filters as the table's."""
        opened = self.fn("async function openSpirit(row) {")
        self.assertLess(opened.index("if (T.back) return;"), opened.index("T.back = {"))

    def test_leaving_by_a_chip_is_still_leaving_with_the_filters_intact(self):
        self.assertIn("if (T.back) return closeSpirit(mode);", self.fn("async function setMode(mode) {"))

    def test_the_way_in_from_another_view_does_not_strand_a_saved_table(self):
        focus = self.fn("function focusTastings(code) {")
        self.assertIn("if (T.back) { T.filters = T.back.filters; T.sort.collection = T.back.sort; T.back = null; }",
                      focus)

    def test_a_bottle_with_no_review_says_so_rather_than_nothing_matches(self):
        self.assertIn('T.back ? "Not scored yet." : "Nothing matches those filters."', self.src)

    def test_the_card_shows_more_of_what_the_book_knows(self):
        card = self.fn("function spiritCard(list) {")
        for fact in ("sp.rarity", "paid ${money(sp.paid)}", "% ABV", "entry ${sp.entry_proof} proof"):
            self.assertIn(fact, card)


class TestClearFilters(unittest.TestCase):
    """One button takes every filter off: the search, every tick, owned and scored."""

    def setUp(self):
        self.src = (ROOT / "static" / "table.js").read_text(encoding="utf-8")

    def test_it_resets_every_filter_and_nothing_else(self):
        block = self.src[self.src.index("function clearFilters() {"):]
        block = block[:block.index("\n  }\n")]
        self.assertIn('T.filters = { q: "", type: [], region: [], rarity: [], status: [], source: [],', block)
        self.assertIn('owned: "all", scored: "all" };', block)
        self.assertNotIn("T.sort", block, "the order is not a filter")
        self.assertNotIn("T.lens", block)

    def test_it_is_offered_only_when_something_is_filtered_and_no_bottle_is_open(self):
        toolbar = self.src[self.src.index("function toolbar(list) {"):]
        self.assertLess(toolbar.index("if (T.back) return bottleBar(list);"), toolbar.index("anyFilter()"),
                        "an opened bottle's page has its own bar, and Clear filters is not on it")
        any_filter = self.src[self.src.index("function anyFilter() {"):]
        any_filter = any_filter[:any_filter.index("\n  }\n")]
        for part in ("f.q.trim()", "FACETS.some((k) => f[k].length)", 'f.scored !== "all"', 'f.owned !== "all"'):
            self.assertIn(part, any_filter)

class TestExportRatings(AppCase):
    """Export ratings: every review as one row a person can read without the app — the bottle,
    the ten scores, the total and medal, the notes — written to one file beside the workbook."""

    def export(self, client=None):
        return (client or self.c).post("/api/export/reviews")

    def table(self):
        import csv
        with open(self.tmp / "Tasting reviews.csv", newline="", encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))
        return rows[0], [dict(zip(rows[0], r)) for r in rows[1:]]

    def test_it_writes_one_file_beside_the_workbook_and_says_where(self):
        self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD)})
        r = self.export()
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertEqual((body["count"], body["name"]), (1, "Tasting reviews.csv"))
        self.assertEqual(Path(body["path"]), self.tmp / "Tasting reviews.csv",
                         "the folder the rollup workbook is configured to live in")
        self.assertTrue(Path(body["path"]).exists())

    def test_a_row_is_the_bottle_the_scores_and_the_notes(self):
        self._post({"spirit_id": "S-1", "scores": dict(EXAMPLE_CARD), "date": "2026-10-02",
                    "venue": "Home", "notes": {"aroma": "toffee", "finish": "long", "overall": "again"}})
        self.export()
        header, rows = self.table()
        row = rows[0]
        self.assertEqual((row["date"], row["code"], row["kind"], row["distillery"], row["name"]),
                         ("2026-10-02", "S-1", "Sample", "Sample Co", "Test Rye"))
        self.assertEqual((row["age"], row["type"], row["proof"]), ("8", "Rye", "120.0"))
        self.assertEqual(row["Flavor (/20)"], str(EXAMPLE_CARD["flavor"]))
        self.assertEqual((row["total (/100)"], row["medal"], row["counted_in_average"]), ("66", "Bronze", "yes"))
        self.assertEqual((row["overall_note"], row["category_notes"]), ("again", "Aroma: toffee | Finish: long"))
        self.assertEqual(sum(1 for h in header if h.endswith(")") and "(/" in h), 11, "ten scores and the total")

    def test_an_age_in_words_and_a_bar_pour_are_both_named(self):
        self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD), "date": "2026-10-01"})
        j = store_mod.Journal(self.tmp / "journal", rubric_mod.load_rubric()).ensure()
        enc = j.write_encounter(name="Back Bar Cask", distillery="Somewhere", age=12, entered_from="phone")
        j.write_tasting(spirit_id=enc["encounter_uid"], scores=dict(EXAMPLE_CARD), date="2026-10-03",
                        entered_from="phone")
        self.export()
        _, rows = self.table()
        self.assertEqual([(r["code"][:2], r["kind"], r["name"], r["age"]) for r in rows],
                         [("B-", "Bottle", "Single Barrel", "NAS"), ("X-", "Bar pour", "Back Bar Cask", "12")],
                         "oldest first; the pour by its X- code, never the id the card holds")

    def test_exporting_again_writes_over_the_one_file(self):
        self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD)})
        self.export()
        self._post({"spirit_id": "S-1", "scores": dict(EXAMPLE_CARD)})
        self.assertEqual(self.export().get_json()["count"], 2)
        self.assertEqual(len(self.table()[1]), 2)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir() if p.is_file() and "export" in p.name.lower()
                                or p.name.endswith(".csv")), ["Tasting reviews.csv"],
                         "one current copy, and no temporary file left behind")

    def test_a_deleted_review_is_not_exported(self):
        made = self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD)}).get_json()["tasting"]
        self.c.delete("/api/tasting/%s" % made["tasting_id"])
        self.assertEqual(self.export().get_json()["count"], 0)
        self.assertEqual(self.table()[1], [])

    def test_a_file_open_in_excel_is_said_plainly_and_nothing_is_left_behind(self):
        self._post({"spirit_id": "B-18", "scores": dict(EXAMPLE_CARD)})
        with mock.patch.object(app_mod.os, "replace", side_effect=PermissionError("in use")):
            r = self.export()
        self.assertEqual(r.status_code, 409)
        self.assertIn("Close it there", r.get_json()["error"])
        self.assertEqual([p.name for p in self.tmp.iterdir() if p.name.startswith(".export-")], [])

    def test_the_file_is_never_one_the_workbook_could_be_mistaken_for(self):
        self.assertNotIn("collection", app_mod.EXPORT_NAME.lower())
        self.assertTrue(app_mod.EXPORT_NAME.endswith(".csv"))

    def test_show_in_folder_takes_no_path_from_the_page(self):
        self.assertEqual(self.c.post("/api/export/reviews/reveal").status_code, 404, "nothing exported yet")
        self.export()
        with mock.patch.object(app_mod.subprocess, "Popen") as popen:
            r = self.c.post("/api/export/reviews/reveal", json={"path": "C:/Windows/System32"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Path(r.get_json()["path"]), self.tmp / "Tasting reviews.csv")
        if popen.called:                                       # only on Windows
            self.assertIn("Tasting reviews.csv", popen.call_args[0][0])
            self.assertNotIn("System32", popen.call_args[0][0])

    def test_the_table_offers_it(self):
        src = (ROOT / "static" / "table.js").read_text(encoding="utf-8")
        self.assertIn('id: "t-export", onclick: exportRatings,', src)
        self.assertIn('api("/api/export/reviews", { method: "POST" })', src)
        self.assertIn('"Show in folder"', src)

class TestWhiskeyInTheDesktopsTypeFilter(unittest.TestCase):
    """The same family, by the same rule, at the head of the desktop table's Type filter."""

    def setUp(self):
        self.app = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.table = (ROOT / "static" / "table.js").read_text(encoding="utf-8")

    @staticmethod
    def rule(src):
        start = src.index("const WHISKEY_TYPES = [")
        end = src.index("return [...chosen, ...family.filter(", start)
        return [line.strip() for line in src[start:end].splitlines()]

    def test_the_phone_and_the_desktop_mean_the_same_thing_by_whiskey(self):
        phone = (ROOT / "docs" / "store.js").read_text(encoding="utf-8")
        self.assertEqual(self.rule(self.app), self.rule(phone))
        self.assertIn('"Bourbon", "Rye", "Wheated", "BourRye", "Wheat", "Blended", "Finished",',
                      " ".join(self.rule(self.app)))

    def test_one_tick_stands_for_every_whiskey_type_in_the_list(self):
        self.assertIn('const family = key === "type" ? values.filter(isWhiskey) : [];', self.table)
        self.assertIn("onchange: () => { f.type = toggleWhiskey(f.type, values); keepPlace(); } })", self.table)
        self.assertIn("whiskeyBox.indeterminate = !whiskey && family.some((t) => picked.includes(t));",
                      self.table, "half-set while only some of them are ticked")

    def test_its_types_hang_under_it_and_the_others_follow(self):
        """A master type is drawn as one: what the tick stands for can be read off the menu."""
        menu = self.table[self.table.index('const menu = el("div", { class: "t-facet-menu" },'):]
        menu = menu[:menu.index("picked.length")]
        master = menu.index('el("label", { class: "t-choice t-master" }, whiskeyBox,')
        sub = menu.index("...family.map(choice)),")
        rest = menu.index("...values.filter((v) => !isWhiskey(v)).map(choice)]")
        self.assertLess(master, sub)
        self.assertLess(sub, rest)
        self.assertIn(": values.map(choice)),", menu, "a list with no family is the plain list it was")
        css = (ROOT / "static" / "style.css").read_text(encoding="utf-8")
        self.assertIn(".t-facet-menu .t-sub {", css)

    def test_the_button_says_whiskey_rather_than_a_count(self):
        self.assertIn('const shown = whiskey ? ["Whiskey", ...picked.filter((v) => !isWhiskey(v))] : picked;',
                      self.table)
        self.assertIn("shown.length <= 2 ? `${name}: ${shown.join(\", \")}` : `${name} · ${shown.length}`",
                      self.table)

class TestSelectAllInTheDesktopsLongFilters(unittest.TestCase):
    """The same in the desktop table: a filter with a lot of values can be ticked whole."""

    def setUp(self):
        self.table = (ROOT / "static" / "table.js").read_text(encoding="utf-8")

    def test_a_long_list_opens_with_select_all(self):
        self.assertIn("const MANY_CHOICES = 6;", self.table)
        self.assertIn("const selectAll = values.length >= MANY_CHOICES && !everything", self.table)
        self.assertIn("onclick: () => { f[key] = [...values]; keepPlace(); } }, \"Select all\")", self.table)
        menu = self.table[self.table.index('const menu = el("div", { class: "t-facet-menu" },'):]
        self.assertLess(menu.index("selectAll,"), menu.index("...(whiskeyBox"), "at the head of the list")

    def test_the_button_outside_says_all_rather_than_a_count(self):
        self.assertIn("everything && values.length >= MANY_CHOICES ? `${name}: all`", self.table)

class TestTheTableShowsSizeAndQuantity(AppCase):
    """Size and Qty stand in the collection's table by default: how big a sample is, and how many
    of the same one are held — the workbook's own count, which is how a duplicate is seen."""

    def serve(self, **sample):
        spirits = [dict(sp, **sample) if sp["code"] == "S-1" else sp for sp in FIXTURE_SNAPSHOT["spirits"]]
        self.snap.write_text(json.dumps(dict(FIXTURE_SNAPSHOT, spirits=spirits)), encoding="utf-8")
        return app_mod.create_app(
            "config.yaml", app_folder=str(self.tmp / "journal"), snapshot_path=str(self.snap),
            master="Z:/nonexistent/x.xlsx", rollup=str(self.tmp / "r.xlsx"),
            backups=str(self.tmp / "b")).test_client()

    def test_both_are_shown_by_default_after_the_year(self):
        cols = self.c.get("/api/table/collection").get_json()["columns"]
        keys = [c["key"] for c in cols]
        at = keys.index("release_year")
        self.assertEqual(keys[at + 1:at + 3], ["size_oz", "quantity"])
        by = {c["key"]: c for c in cols}
        self.assertEqual((by["size_oz"]["label"], by["size_oz"]["default"]), ("Size", True))
        self.assertEqual((by["quantity"]["label"], by["quantity"]["default"]), ("Qty", True))
        self.assertEqual(keys.count("size_oz"), 1)

    def test_a_row_carries_the_count_and_the_size_in_its_own_unit(self):
        """Declared is not enough: a column the row builder does not copy is a dash for ever."""
        rows = {r["code"]: r for r in self.serve(quantity=2.0).get("/api/table/collection").get_json()["rows"]}
        self.assertEqual((rows["S-1"]["quantity"], rows["S-1"]["sizeoz"], rows["S-1"]["size_oz"]), (2.0, 1.0, 1.0))
        self.assertEqual((rows["B-18"]["quantity"], rows["B-18"]["size_ml"]), (None, 750.0),
                         "a bottle has a size and no count: a second bottle is a second row")
        self.assertAlmostEqual(rows["B-18"]["size_oz"], 25.36, places=2)

    def test_the_page_shows_the_workbooks_unit_and_sorts_in_ounces(self):
        table = (ROOT / "static" / "table.js").read_text(encoding="utf-8")
        page = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('if (col.key === "size_oz") {', table)
        self.assertIn("const shown = sizeText(row);", table)
        self.assertIn('c.key === "size_oz" ? sizeText(r) : r[c.key]', table, "and the CSV says the same")
        self.assertIn("if (n(s.size_ml)) return `${n(s.size_ml)} ml`;", page)

    def test_the_phone_and_the_desktop_read_them_the_same_way(self):
        def rule(src):
            block = src[src.index("function sizeText(s) {"):]
            return [line.strip() for line in block[:block.index("return s.quantity === null")].splitlines()]
        page = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        phone = (ROOT / "docs" / "store.js").read_text(encoding="utf-8")
        self.assertEqual(rule(page), rule(phone))

    def test_an_opened_names_rows_in_the_score_list_say_how_much(self):
        page = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("...(member ? [sizeText(s), held > 1 ? `×${held}` : null] : [])];", page)

class TestTheFiltersKeepTheirPlace(unittest.TestCase):
    """The filter controls take a row of their own from the left edge. Beside the chips when they
    fitted and under them when they did not, they sat at the right of a wide window in one list
    and the left in the other."""

    def test_the_controls_always_start_a_row_of_their_own(self):
        css = (ROOT / "static" / "style.css").read_text(encoding="utf-8")
        rule = css[css.index("\n.t-controls {"):]
        rule = rule[:rule.index("}")]
        self.assertIn("flex: 1 1 100%;", rule)
        self.assertNotIn("margin-left: auto", rule)

if __name__ == "__main__":
    unittest.main(verbosity=2)
