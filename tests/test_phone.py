"""
test_phone.py — the iPhone bundle in docs/, checked from Python.

    python tests/test_phone.py

The screens themselves need a phone to judge, but plenty about this bundle is checkable without
one: that every file the service worker promises to cache exists, that the iOS rules in SPEC.md
§9.2 are actually in the markup and the stylesheet, that the rubric shipped to the phone still
matches the one the PC scores with, and that no client ID has been committed by accident.

These are the failures that would only show up on a phone, in a bar, with no signal.
"""

# Run straight from the shell, only tests/ is on the path; discovered from the repo root, only
# the root is. Put all three where imports can find them so both ways of running behave alike.
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT), str(ROOT / "tools")]

import io
import json
import re
import struct
import unittest

import rubric as rubric_mod

DOCS = ROOT / "docs"
REQUIRED = ["index.html", "style.css", "app.js", "store.js", "graph.js", "sync.js", "config.js",
            "analysis.js", "compare.js", "table.js", "xlsx.js",
            "native.js", "rubric.json"]


def text(name):
    return (DOCS / name).read_text(encoding="utf-8")


def code(name):
    """The file with its comments stripped. The rules below are about what the code does;
    the comments deliberately *name* the things being avoided in order to explain why."""
    src = text(name)
    src = re.sub(r"/\*.*?\*/", " ", src, flags=re.DOTALL)
    return re.sub(r"^\s*//.*$", " ", src, flags=re.MULTILINE)


class TestBundle(unittest.TestCase):
    def test_every_file_is_present(self):
        for name in REQUIRED:
            self.assertTrue((DOCS / name).exists(), f"docs/{name} is missing")

    def test_nothing_of_the_web_install_is_left(self):
        """The phone client was once installable from a web address. It is the iPhone app now,
        and the files that existed only to install it are gone."""
        for name in ("manifest.webmanifest", "icon-180.png"):
            self.assertFalse((DOCS / name).exists(), f"docs/{name} is back")
        html = text("index.html")
        for tag in ("manifest", "apple-touch-icon", "apple-mobile-web-app", "mobile-web-app-capable"):
            self.assertNotIn(tag, html)
    def test_the_service_worker_only_takes_itself_away(self):
        """An old install's service worker would serve the copy it cached for ever, and that copy
        can no longer sign in. What is left at sw.js replaces it, empties its cache and removes
        itself — and caches nothing, or it would be the thing it is there to end."""
        sw = code("sw.js")
        self.assertIn("self.skipWaiting()", sw)
        self.assertIn("caches.delete(key)", sw)
        self.assertIn("self.registration.unregister()", sw)
        self.assertIn("client.navigate(client.url)", sw)
        for kept in ('"fetch"', "addAll", "caches.open", "SHELL_FILES", "VERSION"):
            self.assertNotIn(kept, sw)
    def test_nothing_registers_a_service_worker(self):
        for name in ("app.js", "store.js", "graph.js", "native.js", "sync.js"):
            self.assertNotIn("serviceWorker", code(name), f"{name} registers one")


class TestIosRules(unittest.TestCase):
    """SPEC.md §9.2 — the ones that break in specific ways rather than looking slightly off."""

    def setUp(self):
        self.html = text("index.html")
        self.css = text("style.css")

    def test_the_viewport_covers_the_safe_areas(self):
        self.assertIn("viewport-fit=cover", self.html,
                      "without this the safe-area insets resolve to zero")

    def test_the_page_does_not_zoom(self):
        """An app, not a page: a double-tap that magnified the screen was the one gesture that
        gave the web away. WKWebView honours the viewport's two flags; touch-action covers Safari,
        which ignores them, and also removes WebKit's double-tap wait before a click."""
        viewport = re.search(r'name="viewport" content="([^"]*)"', self.html).group(1)
        self.assertIn("maximum-scale=1", viewport)
        self.assertIn("user-scalable=no", viewport)
        root = re.search(r"\nhtml\s*\{[^}]*\}", self.css).group(0)
        self.assertIn("touch-action: pan-x pan-y", root,
                      "the one layer Safari honours; it must deny pinch-zoom, not just double-tap")
        for weaker in ("pinch-zoom", "manipulation", "touch-action: auto"):
            self.assertNotIn(weaker, root)
        strip = re.search(r"\.strip\s*\{[^}]*\}", self.css).group(0)
        self.assertIn("touch-action: none", strip, "the drag still needs none, not the page rule")

    def test_the_screen_title_reads_as_a_title(self):
        """The h1 names the screen. It was caption-sized; it must now be larger than the spirit
        names in the rows beneath it, which are 1rem."""
        h1 = re.search(r"\.bar h1\s*\{[^}]*\}", self.css).group(0)
        size = float(re.search(r"font-size:\s*([\d.]+)rem", h1).group(1))
        lh = float(re.search(r"line-height:\s*([\d.]+)", h1).group(1))
        bar = float(re.search(r"--bar-h:\s*(\d+)px", self.css).group(1))
        self.assertGreaterEqual(size, 1.4)
        self.assertIn("font-weight: 600", h1)
        self.assertLessEqual(size * 16 * lh, bar - 8, "the title no longer fits the bar")
        for keep in ("white-space: nowrap", "text-overflow: ellipsis", "min-width: 0"):
            self.assertIn(keep, h1, "a long name would wrap the bar taller than --bar-h")
        main = re.search(r"\n#main\s*\{[^}]*\}", self.css).group(0)
        self.assertIn("var(--bar-h)", main, "the content offset must follow the bar height")

    def test_safe_area_insets_are_used_on_every_edge(self):
        for edge in ("safe-area-inset-top", "safe-area-inset-bottom",
                     "safe-area-inset-left", "safe-area-inset-right"):
            self.assertIn(edge, self.css, f"{edge} unused")

    def test_no_hundred_vh(self):
        """100vh is wrong on iOS Safari with a visible URL bar; 100dvh is the fix."""
        self.assertNotIn("100vh", code("style.css"))
        self.assertIn("100dvh", self.css)

    def test_inputs_are_sixteen_pixels(self):
        """Anything smaller and Safari zooms the page on focus and never zooms back."""
        block = re.search(r"textarea, input\[type=\"text\"\][^{]*\{[^}]*\}", self.css)
        self.assertIsNotNone(block, "the shared input rule went missing")
        self.assertIn("font-size: 16px", block.group(0))
        self.assertIn("font-size: 16px", re.search(r"\.search\s*\{[^}]*\}", self.css).group(0))

    def test_the_score_strip_is_a_touch_target(self):
        """44 px tall on a phone, not the 26 px used on the desktop sheet."""
        strip = re.search(r"\.strip\s*\{[^}]*\}", self.css).group(0)
        self.assertIn("height: 44px", strip)
        self.assertIn("touch-action: none", strip, "drag needs this or the page scrolls instead")

    def test_the_tab_bar_hides_while_the_keyboard_is_up(self):
        self.assertIn("body.keyboard .tabs", self.css)
        self.assertIn('classList.add("keyboard")', text("app.js"))

    def test_every_pushed_screen_has_its_own_back_control(self):
        """Standalone has no browser back button and no edge-swipe."""
        self.assertIn('id="back"', self.html)
        self.assertIn("function back()", text("app.js"))

    def test_number_fields_ask_for_the_right_keyboard(self):
        js = text("app.js")
        self.assertIn('inputmode: "decimal"', js)
        self.assertIn('inputmode: "numeric"', js)

    def test_notes_fields_behave_like_prose(self):
        js = text("app.js")
        self.assertIn('autocapitalize: "sentences"', js)
        self.assertIn('autocorrect: "on"', js)


class TestSafety(unittest.TestCase):
    def test_no_client_secret_is_committed(self):
        """A single-page app must not have a secret — adding one would actually break the PKCE
        flow this uses. The client ID is a different thing: it is public by design once the app
        is deployed, so filling it in is expected and must not fail the suite."""
        cfg = text("config.js")
        for bad in ("client_secret", "clientSecret", "CLIENT_SECRET", "password"):
            self.assertNotIn(bad, cfg)

    def test_the_client_id_is_blank_or_a_real_one(self):
        """Blank until you deploy. Once filled in it has to be an actual Application (client) ID
        rather than a leftover placeholder, which would fail at sign-in with a confusing error."""
        m = re.search(r'CLIENT_ID:\s*"([^"]*)"', text("config.js"))
        self.assertIsNotNone(m, "config.js lost its CLIENT_ID line")
        value = m.group(1).strip()
        if value:
            self.assertRegex(
                value.lower(),
                r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
                "that does not look like an Application (client) ID from the Entra portal")

    def test_the_only_scope_requested_is_the_app_folder(self):
        """This scope is what makes the collection workbook invisible to the phone (§9.1)."""
        cfg = code("config.js")
        self.assertIn("Files.ReadWrite.AppFolder", cfg)
        for wider in ("Files.ReadWrite.All", "Files.Read.All", "Sites.", "User.ReadWrite"):
            self.assertNotIn(wider, cfg, f"{wider} would reach beyond the app folder")

    def test_the_phone_never_names_the_collection_workbook(self):
        for name in ("app.js", "store.js", "graph.js", "config.js"):
            self.assertNotIn("Whiskey Collection", code(name),
                             f"{name} refers to the master workbook in code")

    def test_uploads_go_only_to_the_app_folder_root(self):
        self.assertIn("/me/drive/special/approot:", text("graph.js"))


class TestRubricStaysInStep(unittest.TestCase):
    def test_the_shipped_rubric_matches_the_one_the_pc_scores_with(self):
        """The phone computes its own totals and medals, so a drifted copy would score
        differently from the desktop against the same card."""
        shipped = json.loads(text("rubric.json"))
        self.assertEqual(shipped, rubric_mod.load_rubric().as_config(),
                         "regenerate docs/rubric.json from config.yaml")

    def test_the_phone_reads_bands_not_medals(self):
        shipped = json.loads(text("rubric.json"))
        self.assertIn("bands", shipped)
        self.assertIn("rub.bands", text("store.js"))


class TestQueueRules(unittest.TestCase):
    """The filename rules have to match store.py or two devices will collide (SPEC.md §0)."""

    def test_ids_carry_a_random_suffix(self):
        js = text("store.js")
        self.assertIn("rand4()", js)
        self.assertIn("T-${stamp()}-${fields.spirit_id}-${rand4()}", js)
        self.assertIn("P-${stamp()}-${rand4()}", js)

    def test_a_tasting_is_written_as_revision_one(self):
        self.assertIn("tastings/${id}-r1.json", text("store.js"))

    def test_the_stamp_is_utc_like_store_py(self):
        js = text("store.js")
        for part in ("getUTCFullYear", "getUTCMonth", "getUTCHours", "getUTCSeconds"):
            self.assertIn(part, js)

    def test_the_card_is_saved_before_it_is_queued(self):
        """Scoring with no connection must work exactly as it does with one."""
        js = text("store.js")
        body = js[js.index("function submitScorecard"):]
        self.assertLess(body.index("addCard("), body.index("enqueue("))

    def test_storage_access_is_guarded(self):
        """Private browsing and a full quota both throw; a lost draft must not take the app down."""
        js = text("store.js")
        self.assertGreaterEqual(js.count("catch"), 2)


class TestPhoneTable(unittest.TestCase):
    """The desktop table is wide and sortable. A phone is 375 points across, so the sorting stays
    and the column chooser goes."""

    def test_it_is_a_view_of_the_collection_not_a_tab(self):
        html = text("index.html")
        self.assertNotIn("screen-table", html)
        self.assertNotIn('data-tab="table"', html)
        self.assertLess(html.index("table.js"), html.index('src="app.js"'))

    def test_it_carries_proof_and_year(self):
        """What separates one release from the next when three share a name."""
        src = code("table.js")
        self.assertIn('key: "proof"', src)
        self.assertIn('key: "year"', src)

    def test_blanks_sort_to_the_bottom_either_way(self):
        """A bottle with no price is not a cheap one, and an unscored one is not a low score.
        Floating the blanks to the top of an ascending sort would bury everything that has a
        value, so the test for one comes before the direction is applied — in both tables."""
        src = code("table.js")
        block = src[src.index("function compare("):src.index("function tieBreak(")]
        self.assertLess(block.index("x === null"), block.index("desc ?"),
                        "blanks are ordered by the sort direction instead of always sinking")
        self.assertIn("return 1;", block)
        self.assertIn("return -1;", block)
        scores = code("compare.js")
        block = scores[scores.index("function ordered("):scores.index("function sortBy(")]
        self.assertLess(block.index("blank(x) || blank(y)"), block.index("desc ?"))
    def test_it_sorts_on_every_fact_about_a_bottle(self):
        """The desktop sorts on all of these; a phone that only sorts on what happens to be on
        screen is a different, smaller thing."""
        src = code("table.js")
        for key in ("name", "code", "type", "proof", "year", "n", "region", "age", "paid",
                    "value_per_oz", "rarity", "status", "conc_ratio", "proof_diff"):
            self.assertIn('key: "%s"' % key, src, "cannot sort by %s" % key)

    def test_it_says_nothing_about_how_a_bottle_scored(self):
        """Score and medal were one thin column here and are a whole table under Compare. Two
        places to rank from would be two places to disagree."""
        src = code("table.js")
        for gone in ('key: "score"', 'key: "medal"', 'key: "best"', 'key: "worst"',
                     'key: "score_per_dollar"', "lens", "categoryMeansFor", "medalRank"):
            self.assertNotIn(gone, src)
        self.assertIn('let sort = "name";', src, "with no score to lead with, it opens by name")
    def test_the_sorted_field_is_always_shown(self):
        """Sorting by something you cannot see is a list silently reordered by a number that is
        nowhere on the screen."""
        src = code("table.js")
        block = src[src.index("function columns("):src.index("function pick(")]
        self.assertIn("core.concat([chosen])", block)

    def test_medals_sort_by_standing_not_alphabetically(self):
        """Bronze before Diamond would be nonsense."""
        src = code("compare.js")
        self.assertIn("function medalRank(", src)
        self.assertIn("app.rubric.bands", src)
        self.assertIn('{ key: "medal", label: "Medal", word: true, of: (r) => r.medalRank', src)
    def test_the_first_tap_on_a_score_leads_with_the_best(self):
        """Every column of the scores table is a figure asked from the top — the highest total,
        the best medal. Only the name starts from A."""
        src = code("compare.js")
        block = src[src.index("function sortBy("):src.index("function switcher(")]
        self.assertIn("if (sortKey === key) desc = !desc;", block)
        self.assertIn('desc = key !== "name";', block)
    def test_equal_scores_are_broken_the_way_the_desktop_breaks_them(self):
        """A 90 from four nights outranks a 90 from one."""
        src = code("compare.js")
        block = src[src.index("function ordered("):src.index("function sortBy(")]
        self.assertIn("if (a.n !== b.n) return b.n - a.n;", block)
        self.assertIn("a.code.localeCompare(b.code", block, "and then by code, so it never shuffles")
    def test_the_two_derived_columns_are_worked_out_on_the_phone(self):
        """$ / oz and score / $ are the two the spreadsheet could never produce, and the phone is
        not sent them — it has the price and the size, so it computes them. The first is a fact
        about the bottle; the second is about its score, and lives with the scores."""
        self.assertIn("paid / oz", code("table.js"))
        self.assertIn("career.score / paid", code("compare.js"))
    def test_the_strip_scrolls_rather_than_being_squeezed(self):
        self.assertIn("overflow-x: auto", text("style.css"))
        self.assertIn("ptable-wrap", code("table.js"))


class TestEditingAndDeletingOnThePhone(unittest.TestCase):
    """Journal files are immutable on the phone too: a correction is a new revision file and a
    deletion is a tombstone, both queued like any other upload so they work with no signal."""

    def test_a_correction_writes_the_next_revision(self):
        src = code("store.js")
        block = src[src.index("function reviseCard("):src.index("function deleteCard(")]
        self.assertIn("(previous.revision || 1) + 1", block)
        self.assertIn("-r${revision}.json", block)
        self.assertIn("enqueue(", block)

    def test_a_deletion_is_a_tombstone_not_an_unlink(self):
        src = code("store.js")
        block = src[src.index("function deleteCard("):src.index("function submitScorecard(")]
        self.assertIn("deleted: true", block)
        self.assertIn("enqueue(", block)

    def test_editing_revises_rather_than_adding_a_second_sitting(self):
        """Otherwise correcting a typo would double the spirit's average."""
        src = code("app.js")
        self.assertIn("d.revising", src)
        self.assertIn("Store.reviseCard(d.revising", src)

    def test_a_sitting_opens_rather_than_carrying_its_controls(self):
        """Two buttons squeezed beside a date is a poor tap target, and the card behind them had
        nowhere to be read."""
        src = code("app.js")
        self.assertIn("openSitting(c, s)", src)

    def test_both_are_offered_on_the_sitting_itself(self):
        src = code("app.js")
        block = src[src.index("function openSitting("):src.index("function editSitting(")]
        self.assertIn("editSitting(card)", block)
        self.assertIn("removeSitting(card, spirit)", block)

    def test_the_breakdown_shows_every_category(self):
        """The scores and the notes written against them are the sitting; a total alone is not."""
        block = code("app.js")
        block = block[block.index("function openSitting("):block.index("function editSitting(")]
        self.assertIn("rub.categories", block)
        self.assertIn("card.scores", block)
        self.assertIn("notes[cat.key]", block)
        self.assertIn("overall", block)

    def test_an_uncounted_sitting_says_so(self):
        block = code("app.js")
        block = block[block.index("function openSitting("):block.index("function editSitting(")]
        self.assertIn("include_in_average === false", block)

    def test_deleting_from_the_breakdown_does_not_go_back_to_it(self):
        """The screen behind the chevron would be a sitting that no longer exists."""
        src = code("app.js")
        self.assertIn('currentScreen() === "sitting"', src)

    def test_the_screen_exists(self):
        self.assertIn("screen-sitting", text("index.html"))
        self.assertIn('sitting: document.getElementById("screen-sitting")', code("app.js"))

    def test_deleting_asks_first(self):
        self.assertIn("window.confirm(", code("app.js"))


class TestAnalysisAndCompare(unittest.TestCase):
    """Both screens work from what the phone already holds, because the whole app is built to
    open in a bar basement with no signal."""

    def test_the_screens_and_tabs_exist(self):
        html = text("index.html")
        for screen in ("screen-compare", "screen-analysis"):
            self.assertIn(screen, html)
        for tab in ('data-tab="compare"', 'data-tab="analysis"'):
            self.assertIn(tab, html)

    def test_they_are_loaded_before_the_app_that_calls_them(self):
        html = text("index.html")
        self.assertLess(html.index("analysis.js"), html.index('src="app.js"'))
        self.assertLess(html.index("compare.js"), html.index('src="app.js"'))

    def test_nothing_is_fetched_to_draw_them(self):
        """A chart that needs the network is useless where this app is used."""
        for name in ("analysis.js", "compare.js"):
            src = code(name)
            self.assertNotIn("fetch(", src, f"{name} reaches for the network")
            self.assertNotIn("Graph.", src, f"{name} depends on being signed in")

    def test_no_charting_library_is_pulled_in(self):
        """Hand-written SVG. A library would be a large download for a page whose point is
        opening instantly without one."""
        html = text("index.html")
        for bad in ("cdn.", "chart.js", "d3.", "unpkg", "jsdelivr"):
            self.assertNotIn(bad, html.lower())
        self.assertIn("createElementNS", code("analysis.js"))

    def test_careers_survive_the_app_being_closed(self):
        """They used to live only in memory, so closing the app threw away every score the PC had
        reconciled — and analysis would open blank until the next sync, which needs a connection."""
        store = code("store.js")
        self.assertIn('careers: "wtb.careers"', store)
        self.assertIn("setCareers", store)
        boot = code("app.js")
        self.assertIn("Store.careers()", boot)

    def test_both_views_of_compare_fold_the_figures_the_same_way(self):
        """One helper, so the table of every score and the bars side by side cannot disagree
        about the same spirit."""
        src = code("compare.js")
        self.assertIn("const categoriesFor = (code) => categoryMeansFor(code);", src)
        self.assertEqual(src.count("categoriesFor("), 2, "the table's rows, and the bars")
        shared = code("app.js")
        self.assertIn("function categoryMeansFor(", shared)
        self.assertIn("pc.categories", shared)


class TestRemovingASittingFromThePhone(unittest.TestCase):
    """Listing only the phone's own cards meant a collection scored at a desk showed none, so
    nothing could be corrected or removed from here at all."""

    def test_the_detail_lists_the_published_sittings_too(self):
        src = code("app.js")
        self.assertIn("function sittingsFor(", src)
        block = src[src.index("function sittingsFor("):src.index("function openDetail(")]
        self.assertIn("Store.cardsFor(code)", block)
        self.assertIn("Store.careers().sittings", block)

    def test_a_local_copy_wins_over_the_published_one(self):
        """The phone's is the newer of the two whenever it has scored since the PC last summed."""
        src = code("app.js")
        block = src[src.index("function sittingsFor("):src.index("function openDetail(")]
        self.assertIn("seen.has(t.tasting_id)", block)

    def test_deleting_one_it_never_held_still_takes_effect_here(self):
        """A card scored on the PC has no local copy to drop, so the tombstone is remembered
        separately — otherwise the published list would show it again on the next reload."""
        store = code("store.js")
        self.assertIn('buried: "wtb.buried"', store)
        block = store[store.index("function deleteCard("):]
        self.assertIn("K.buried", block[:900])
        app_src = code("app.js")
        self.assertIn("Store.buried()", app_src)

    def test_the_score_drops_a_deleted_sitting_at_once(self):
        """The PC's figure still counts it until the PC reads the tombstone. The page used to say
        so in a note; it now leaves the sitting out of the sum (Store.publishedCareer, which
        test_phone_js.py runs), because a score that had not moved looked like a deletion that
        had not worked."""
        app_src = code("app.js")
        self.assertIn("const publishedFor = (code) => Store.publishedCareer(code, app.rubric);", app_src)
        self.assertIn("const fromPc = publishedFor(code);", app_src)
        self.assertIn("const pc = publishedFor(code) || {};", app_src)
        self.assertNotIn("still counted", app_src)
        self.assertNotIn("app.careers[code]", app_src, "every reader goes through the adjusted figure")


class TestAnOlderPcOverwritingTheData(unittest.TestCase):
    """Two computers share the OneDrive folder, so whichever refreshed last wins — and an older
    copy of the app wins by *removing* fields the phone is looking for. That is silent: the phone
    finds nothing where the sittings were and has no way to say why."""

    def test_the_published_file_carries_a_version(self):
        import app as app_mod
        self.assertGreaterEqual(app_mod.PUBLISHED_VERSION, 2)

    def test_the_phone_knows_which_version_it_needs(self):
        src = code("app.js")
        self.assertIn("NEEDS_PUBLISHED_VERSION", src)
        self.assertIn("function staleSource", src.replace("const staleSource", "function staleSource"))

    def test_the_two_numbers_agree(self):
        """If the phone asks for a version the PC never publishes, every screen says the PC is
        out of date for ever."""
        import app as app_mod
        m = re.search(r"NEEDS_PUBLISHED_VERSION = (\d+)", code("app.js"))
        self.assertIsNotNone(m)
        self.assertLessEqual(int(m.group(1)), app_mod.PUBLISHED_VERSION)

    def test_an_empty_sitting_list_explains_itself(self):
        """Rendering nothing is indistinguishable from a screen that failed to draw."""
        src = code("app.js")
        self.assertIn("sittings.length ? null :", src)
        self.assertIn("staleSource()", src)

    def test_the_sync_screen_says_what_it_holds(self):
        """So an empty screen elsewhere can be traced rather than guessed at."""
        src = code("app.js")
        self.assertIn("scored ·", src.replace("` · ", "` · "))
        self.assertIn("sittings`", src)


class TestAFinishedBottleIsLeftOutOnThePhone(unittest.TestCase):
    """The desktop's rule, held here too: an empty bottle is not offered for scoring, the ones
    scored while they lasted sit under a Finished chip, and the rest are not listed at all."""

    def block(self, start):
        src = code("app.js")
        block = src[src.index(start):]
        return block[:block.index("\nfunction ")]

    def test_the_ordinary_lists_leave_finished_bottles_out(self):
        """The rule is Store.passes's, and the collection asks it of every spirit."""
        self.assertIn("Store.passes(s, app.filters, {", self.block("function shownSpirits("))
        rule = code("store.js")
        rule = rule[rule.index("function passes("):rule.index("const RARITY_ORDER")]
        self.assertIn("if (gone) {", rule)
        self.assertIn('if (!f.status.some((v) => sameWord(v, "Finished")) || !sittings) return false;', rule)
    def test_finished_needs_a_sitting(self):
        """A finished bottle never scored has nothing to show, under Finished or anywhere."""
        shown = self.block("function shownSpirits(")
        self.assertIn("sittings: gone ? sittingsFor(s.code).length > 0 : false", shown)
        self.assertIn('["Finished", "Finished"]', code("app.js"))
    def test_the_detail_screen_offers_no_card_for_one(self):
        block = self.block("function openDetail(")
        i = block.index('"Score a pour"')
        self.assertIn("goneSpirit(s)", block[max(0, i - 400):i],
                      "the Score button is offered unconditionally")

    def test_opening_a_card_for_one_is_turned_back(self):
        block = self.block("function openScore(")
        self.assertIn("goneSpirit(s)", block)
        self.assertLess(block.index("goneSpirit(s)"), block.index("openScoreFor("))


class TestPartScores(unittest.TestCase):
    """Aesthetics is the bottle and value is the price, so "which is the better whiskey" is a
    different question from "which was the better buy". The Compare table answers both: a total
    over the whole card, and one over the categories the rubric counts as flavour."""

    def test_what_counts_as_flavour_is_the_rubrics_to_say(self):
        """`flavour: false` in config.yaml, not a list of names in the code."""
        src = code("app.js")
        self.assertIn(".filter((c) => c.flavour).map((c) => c.key)", src)
        for name in ("aesthetics", "value"):
            self.assertNotIn(f'"{name}"', code("compare.js"), f"{name} is named in code")

    def test_the_flavour_total_is_offered_only_when_there_is_something_to_leave_out(self):
        src = code("compare.js")
        self.assertIn("flavour.length && flavour.length < cats.length", src)
        self.assertIn("max: lensMax(flavour)", src, "and says what it is out of")
        self.assertIn("flavour: lensScore(cats, flavour)", src)

    def test_a_partly_scored_spirit_scores_nothing_in_part(self):
        """Summing only the categories that happen to be filled in would read as a low score
        rather than an incomplete one."""
        block = code("app.js")
        block = block[block.index("function lensScore("):]
        self.assertIn("return null;", block[:400])

    def test_the_medal_is_always_the_whole_cards(self):
        """The bands are defined against 100. There is no medal for a part score to claim."""
        src = code("compare.js")
        self.assertIn("medal: career.medal || null, medalRank: medalRank(career.medal)", src)

    def test_every_figure_says_what_it_is_out_of(self):
        src = code("compare.js")
        self.assertIn('c.max ? el("span", { class: "s-max" }, "/ " + c.max) : null', src)
        self.assertIn("max: app.rubric ? app.rubric.max_total : 100", src)
        self.assertIn("max: c.max", src)


class TestFinishedBottlesOnThePhone(unittest.TestCase):
    """Standing at a bar believing you still own a bottle you finished is the failure this
    prevents. The snapshot carries the status; the phone has to show it."""

    def test_the_list_marks_what_is_gone(self):
        src = code("app.js")
        self.assertIn('s.owned === false', src)
        self.assertIn('class: "tag"', src)

    def test_there_is_a_filter_for_what_you_still_have(self):
        """In stock is the kinds that are owned: a bar pour was never on the shelf, and a
        finished bottle is left out already."""
        src = code("app.js")
        self.assertIn('["In stock", { kind: owned }]', src)
        self.assertIn('.kind.filter((k) => k !== "Encounter")', src)
    def test_a_missing_owned_flag_is_not_read_as_gone(self):
        """Older snapshots have no owned field, and hiding a real bottle is the worse mistake."""
        src = code("app.js")
        self.assertIn("s.owned === false", src)
        self.assertNotIn("!s.owned", src)
        for name in ("table.js", "compare.js"):
            self.assertIn("owned: s.owned !== false", code(name))
    def test_a_bar_pour_never_counts_as_stock(self):
        self.assertIn("owned: false", code("store.js"))


class TestTimeZones(unittest.TestCase):
    """The phone is the device that travels. Instants are stored in UTC; calendar days and
    anything shown to a person are local."""

    def test_no_calendar_date_comes_from_utc(self):
        """toISOString().slice(0, 10) is the UTC day. East of Greenwich an evening pour lands on
        tomorrow; west of it a late one lands on yesterday. The PC uses datetime.now(), so the
        two devices would also disagree about the same sitting."""
        for name in ("store.js", "app.js"):
            self.assertNotIn("toISOString().slice(0, 10)", code(name),
                             "%s still takes a calendar date from UTC" % name)

    def test_today_reads_the_local_clock(self):
        src = code("store.js")
        block = src[src.index("function today("):src.index("function localTime(")]
        for local, utc in (("getFullYear", "getUTCFullYear"), ("getMonth", "getUTCMonth"),
                           ("getDate", "getUTCDate")):
            self.assertIn(local, block)
            self.assertNotIn(utc, block)

    def test_the_card_is_dated_locally(self):
        src = code("store.js")
        block = src[src.index("function scorecard("):src.index("function encounter(")]
        self.assertIn("date: fields.date || today()", block)

    def test_nothing_shown_to_a_person_is_a_sliced_utc_string(self):
        """Slicing the stored ISO string prints UTC under a local-looking label, which is what
        made the sync time read five hours out."""
        src = code("app.js")
        self.assertNotIn('String(m.lastSync)', src)
        self.assertNotIn('String(m.offlineSince).slice', src)
        self.assertIn("Store.localTime(m.lastSync)", src)
        self.assertIn("Store.localClock(m.offlineSince)", src)

    def test_filenames_and_created_at_stay_utc(self):
        """Those are instants and sort keys shared with store.py, which stamps them in UTC.
        Making them local would break the ordering the whole journal relies on."""
        src = code("store.js")
        block = src[src.index("function stamp("):src.index("function rand4(")]
        for part in ("getUTCFullYear", "getUTCMonth", "getUTCDate", "getUTCHours"):
            self.assertIn(part, block)
        self.assertIn("new Date().toISOString()", src)      # nowIso, for created_at


class TestBarPours(unittest.TestCase):
    """Scoring something you do not own, standing at a bar. The phone writes the encounter file
    itself, so its shape is a contract with store.py rather than a convention."""

    def js_encounter_fields(self):
        """The keys docs/store.js puts in the encounter record."""
        src = code("store.js")
        start = src.index("function encounter(fields)")
        block = src[start:src.index("path: `encounters/", start)]
        return set(re.findall(r"^\s{8}(\w+):", block, re.MULTILINE))

    def test_the_phone_writes_the_record_store_py_reads(self):
        """Both halves write this file; only the PC reads it. A field named differently on the
        phone would not fail anywhere — it would just quietly never arrive."""
        import tempfile
        import store as store_mod
        with tempfile.TemporaryDirectory() as d:
            journal = store_mod.Journal(Path(d), rubric_mod.load_rubric()).ensure()
            written = journal.write_encounter(name="X", entered_from="phone")
        self.assertEqual(self.js_encounter_fields(), set(written),
                         "the phone and the PC disagree about an encounter's fields")

    def test_the_code_is_left_for_the_pc_to_assign(self):
        """X- numbers are handed out in order of first tasting, which only the PC can know."""
        src = code("store.js")
        block = src[src.index("function encounter(fields)"):src.index("function pendingBottle")]
        self.assertRegex(block, r"code:\s*null")

    def test_it_is_queued_like_everything_else(self):
        src = code("store.js")
        self.assertIn('kind: "encounter"', src)
        self.assertIn("`encounters/${uid}.json`", src)

    def test_the_uid_carries_a_random_suffix(self):
        """Same rule as every other generated filename: the timestamp is second-resolution, so
        two pours in one second would otherwise share a name (SPEC.md 0)."""
        src = code("store.js")
        block = src[src.index("function encounter(fields)"):src.index("function pendingBottle")]
        self.assertRegex(block, r"E-\$\{stamp\(\)\}-\$\{rand4\(\)\}")

    def test_the_card_names_the_encounter_by_uid(self):
        """The scorecard scores a spirit object, not a code, because a bar pour has no code yet.
        asSpirit puts the uid in `code`, and submitCard sends that as spirit_id."""
        self.assertRegex(code("store.js"), r"code:\s*e\.encounter_uid")
        self.assertIn("spirit_id: d.spirit.code", code("app.js"))

    def test_age_and_proof_are_stored_as_numbers(self):
        """A text field hands back a string, and a string sorts as text wherever the PC lists
        it - 9 after 18 - which nobody notices until the table looks wrong months later."""
        block = code("app.js")
        block = block[block.index("function startBarPour"):]
        block = block[:block.index("\n}")]
        self.assertIn("age: num(", block)
        self.assertIn("proof: num(", block)
        self.assertIn("Number.isFinite", block)

    def test_a_pour_stays_visible_on_the_phone(self):
        """The PC does not publish encounters back, so if the list only showed the snapshot a
        pour would vanish the moment it was submitted."""
        src = code("app.js")
        self.assertIn("Store.encounters().map(Store.asSpirit)", src)
        self.assertIn("knownSpirits()", src)

    def test_scoring_it_needs_no_connection(self):
        """The bar is the whole point: the encounter and the card are both stored before either
        is uploaded, and flush() is a separate, retryable step."""
        src = code("store.js")
        block = src[src.index("function submitEncounter"):src.index("function submitPending")]
        self.assertIn("addEncounter(rec)", block)
        self.assertIn("enqueue(", block)


class TestCollectionList(unittest.TestCase):
    """Two faults that only appear once a real collection is behind the screen."""

    def test_the_list_shows_every_spirit(self):
        """`spirits.slice(0, 200)` dropped 175 of 375 bottles off the end with no sign of it."""
        self.assertNotIn("spirits.slice(", code("app.js"))

    def test_the_whole_search_haystack_is_lowercased(self):
        """`a + b.toLowerCase()` lowercases only b. The search terms are lowercased, so every
        name and distillery that had a capital in it stopped matching anything."""
        found = re.findall(r"const hay = (.+?);", code("app.js"), re.DOTALL)
        self.assertTrue(found, "no search haystack found to check")
        for expr in found:
            if "+" not in expr:
                continue
            expr = expr.strip()
            self.assertTrue(expr.startswith("(") and expr.endswith(").toLowerCase()"),
                            "a concatenated haystack must be bracketed before lowercasing: " + expr)


class TestNativeShell(unittest.TestCase):
    """The same bundle also runs inside the native iOS app (guide/IOS-APP.md), where sign-in and
    a backup of local storage are done in Swift and reached over the bridge in native.js. Every
    rule here protects the GitHub Pages copy as much as the app: the browser must keep taking the
    paths it always took, and the two halves must agree on the messages between them.

    These read the source rather than run it — no JavaScript engine is installed on the machine
    that runs them — so they pin names, order and the agreement between the two halves, not
    behaviour. The phone is where behaviour is checked (ios/README.md, the three tests)."""

    # The protocol between docs/ and the shell. A message the web sends that is not here would be
    # ignored by Swift without a word; one here that the web never sends is dead weight.
    WEB_TO_NATIVE = {"ready", "auth.status", "auth.signIn", "auth.token", "auth.signOut",
                     "backup.save", "backup.load", "file.share"}

    def test_native_js_is_loaded_before_what_uses_it(self):
        html = text("index.html")
        self.assertLess(html.index('src="native.js"'), html.index('src="store.js"'))
        self.assertLess(html.index('src="native.js"'), html.index('src="graph.js"'))
    def test_the_bridge_is_a_plain_script(self):
        """The rest of the bundle is plain scripts; one ES module among them would load in a
        different order from the <script> tags and Native would not exist when store.js ran."""
        src = code("native.js")
        self.assertNotIn("export ", src)
        self.assertNotIn("import ", src)
        self.assertIn("const Native = (() => {", src)

    def test_outside_the_app_the_page_is_not_an_app(self):
        """The web version is retired. At any address but this machine's own, a browser is shown
        where the app went — before the bridge is asked for anything, and before a line of the
        app runs. The exception is how the screens are looked at while they are worked on."""
        src = code("app.js")
        boot = src[src.index("async function boot("):]
        gate = "if (!Native.available && !DEV_HOSTS.has(location.hostname)) { retired(); return; }"
        self.assertIn(gate, boot)
        self.assertLess(boot.index(gate), boot.index("await Native.init()"))
        self.assertIn('const DEV_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]", ""]);', src)

    def test_the_retired_page_lets_go_of_what_it_holds(self):
        """An old install may still hold cards it never sent. They can be taken away as a file."""
        src = code("app.js")
        block = src[src.index("function retired("):src.index("async function boot(")]
        self.assertIn("Store.exportAll()", block)
        self.assertIn("This is an iPhone app now", block)
        self.assertNotIn("setTab(", block, "no screen of the app is drawn")
    def test_boot_waits_for_the_shell_before_reading_storage(self):
        """A backup can only be restored into an empty store, so the restore has to run before
        the first read — and the bridge has to be up before the restore can ask for it."""
        block = code("app.js")
        block = block[block.index("async function boot("):]
        self.assertLess(block.index("await Native.init()"),
                        block.index("await Store.restoreFromNative()"))
        self.assertLess(block.index("await Store.restoreFromNative()"),
                        block.index("Store.careers()"))

    def test_init_cannot_hang_the_browser_path(self):
        """A shell that installs the handler but never answers must still produce a working app,
        so init() gives up rather than waiting on a hello that never comes — and within a few
        seconds, or the shell's first paint would visibly wait. The timer only ever runs inside
        the shell: the browser returns before it exists."""
        src = code("native.js")
        block = src[src.index("function init("):src.index("function request(")]
        self.assertIn("setTimeout(", block)
        self.assertIn("clearTimeout(timer)", block)
        self.assertIn("Promise.resolve(false)", block)
        m = re.search(r"const HELLO_TIMEOUT = (\d+)", src)
        self.assertIsNotNone(m, "the wait is not a named constant")
        self.assertTrue(1000 <= int(m.group(1)) <= 5000, m.group(1))

    def test_a_request_the_shell_never_answers_does_not_hang_the_page(self):
        """restoreFromNative is awaited before the first paint; a reply that never comes must
        become a rejection, not a blank screen. The sign-in sheet is the one request allowed to
        wait on a person, so it opts out with timeout 0."""
        src = code("native.js")
        block = src[src.index("function request("):src.index("const send")]
        self.assertIn("no reply to", block)
        self.assertRegex(src, r"const REQUEST_TIMEOUT = \d+")
        self.assertIn("timeout: 0", code("graph.js"))

    def test_the_two_replies_named_differently_are_handled_as_such(self):
        src = code("native.js")
        self.assertIn('"auth.signIn": "auth.result"', src)
        self.assertIn('"backup.load": "backup.result"', src)

    def test_sign_in_is_the_apps_and_only_the_apps(self):
        """There was a browser path here once — Microsoft's library, a redirect and back. It went
        with the web version; what is left asks the shell, or says it is not signed in."""
        src = code("graph.js")
        self.assertIn('Native.caps.has("auth")', src)
        for gone in ("msal", "MSAL", "loginRedirect", "handleRedirectPromise", "acquireTokenSilent",
                     "loadScript", "createElement"):
            self.assertNotIn(gone, src, f"the browser path left {gone} behind")
        self.assertNotIn("MSAL_SRC", text("config.js"))
        self.assertNotIn("cdn.jsdelivr.net", text("config.js"), "nothing is fetched from a CDN")
    def test_without_the_shell_nothing_is_asked_of_it(self):
        """A desktop browser opened to work on the screens has no bridge. Each entry point says
        so before it would post a message that nothing answers."""
        src = code("graph.js")
        resume = src[src.index("async function resume("):src.index("async function signIn(")]
        self.assertLess(resume.index("!native()"), resume.index("Native.request("))
        sign_in = src[src.index("async function signIn("):src.index("async function signOut(")]
        self.assertLess(sign_in.index("if (!native()) throw"), sign_in.index("Native.request("))
        token = src[src.index("async function acquireToken("):src.index("const url =")]
        self.assertLess(token.index("if (!native())"), token.index("Native.request("))
    def test_the_redirect_scheme_is_the_bundle_id(self):
        """What Entra has on file under Mobile and desktop applications; the bundle id and this
        string have to move together."""
        src = code("graph.js")
        self.assertIn('"msauth.com.mikeyang.whiskey"', src)
        block = src[src.index("async function signIn("):src.index("async function signOut(")]
        self.assertIn("redirectScheme: NATIVE_REDIRECT_SCHEME", block)
        for field in ("clientId: CONFIG.CLIENT_ID", "authority: CONFIG.AUTHORITY",
                      "scopes: CONFIG.SCOPES"):
            self.assertIn(field, block, "the shell is handed what config.js says, never its own copy")

    def test_a_token_refusal_reads_the_same_as_in_the_browser(self):
        """The queue tells a lapsed sign-in from a dropped connection by this message; a different
        one would be treated as the network and nobody would be asked to sign in again."""
        src = code("graph.js")
        block = src[src.index("function token("):src.index("const url =")]
        self.assertEqual(block.count('"sign-in required"'), 2,
                         "both branches of acquireToken() must throw the same error")
        self.assertIn("r.interactive", block)

    def test_the_store_mirrors_itself_to_the_shell(self):
        src = code("store.js")
        self.assertIn('"tasting-book.json"', src)
        self.assertIn('Native.send("backup.save"', src)
        block = src[src.index("function write("):src.index("const BACKUP_NAME")]
        self.assertIn("mirror()", block, "a write that is not mirrored is a write the shell loses")

    def test_a_backup_is_restored_only_into_an_empty_store(self):
        """The live store is always the newer of the two; a backup put over it would roll back
        every card scored since the last save."""
        src = code("store.js")
        block = src[src.index("async function restoreFromNative("):src.index("function present(")]
        ask = block.index('Native.request("backup.load")')
        self.assertLess(block.index("Object.values(K).some(present)"), ask)
        self.assertIn("return false", block[:ask])

    def test_every_message_the_web_sends_is_in_the_protocol(self):
        """Swift switches on the type string. A spelling the shell does not know is not an error
        anywhere — the request simply never comes back."""
        sent = set()
        for name in ("native.js", "graph.js", "store.js", "sync.js", "app.js"):
            sent.update(re.findall(r'Native\.(?:request|send)\(\s*"([^"]+)"', code(name)))
        sent.update(re.findall(r'\btype:\s*"([^"]+)"', code("native.js")))
        self.assertEqual(sent, self.WEB_TO_NATIVE)

    def test_coming_to_the_foreground_syncs(self):
        """The shell's foreground is the browser's online and visible at once: it pulls what the
        PC published if it has been a while, and tries the queue regardless."""
        src = code("app.js")
        self.assertIn('Native.on("foreground"', src)
        line = src[src.index('Native.on("foreground"'):]
        self.assertIn('autoSync("foreground")', line[:line.index("\n")])

    def test_signing_in_inside_the_shell_finishes_what_boot_would_have(self):
        """In the browser, sign-in leaves the page and boot() picks up on return. The shell's page
        never moves, so the pull and the upload have to happen where the sign-in resolves."""
        src = code("app.js")
        block = src[src.index("async function signInFlow("):src.index("async function signOutFlow(")]
        self.assertIn("await Graph.signIn()", block)
        # One call: a manual Sync.start pulls the snapshot and then pushes the queue.
        self.assertIn("await refresh()", block)
        self.assertIn("onclick: signInFlow", src)



class TestSyncWiring(unittest.TestCase):
    """docs/sync.js is the engine; app.js draws it and calls it. The engine's logic runs for
    real in test_phone_js.py; what is pinned here is the wiring the DOM-free tests cannot see."""

    def test_the_engine_is_loaded_between_graph_and_the_screens(self):
        html = text("index.html")
        order = [m for m in re.findall(r'<script src="([^"]+)">', html)]
        self.assertLess(order.index("graph.js"), order.index("sync.js"))
        self.assertLess(order.index("sync.js"), order.index("app.js"))

    def test_the_engine_needs_no_page(self):
        """So it can run in V8. The page's names stay in app.js."""
        src = code("sync.js")
        self.assertNotRegex(src, r"\bdocument\.")
        self.assertNotRegex(src, r"\bapp\.")
        self.assertNotRegex(src, r"\bscreens\b")
        self.assertNotIn("setTimeout", src, "the throttle is on the clock, not a timer")

    def test_a_quick_app_switch_is_throttled_but_not_for_long(self):
        m = re.search(r"MIN_INTERVAL = (\d+) \* 60 \* 1000", code("sync.js"))
        self.assertIsNotNone(m)
        self.assertTrue(1 <= int(m.group(1)) <= 15, "minutes, and a bottle approved on the PC "
                        "should show on the next real return")

    def test_the_downloads_run_together_and_one_failure_keeps_the_rest(self):
        self.assertIn("Promise.allSettled", code("sync.js"))

    def test_the_button_is_answered_before_the_first_byte(self):
        src = code("sync.js")
        block = src[src.index("async function run("):src.index("let uploaded")]
        self.assertIn("emit();", block, "the checklist must be published before any download")
        app_src = code("app.js")
        self.assertIn("disabled: S.running", app_src)
        self.assertIn('"Refreshing…"', app_src)

    def test_every_way_back_syncs(self):
        boot = code("app.js")
        boot = boot[boot.index("async function boot("):]
        for trigger in ('autoSync("online")', 'autoSync("visible")', 'autoSync("foreground")',
                        'autoSync("boot")'):
            self.assertIn(trigger, boot)
        self.assertIn("!document.hidden", boot, "visibilitychange fires for hiding too")
        self.assertLess(boot.index("Sync.onChange(onSync)"), boot.index('setTab("collection")'),
                        "subscribe before the first screen, or the first run's changes go unseen")
        self.assertNotIn("await refresh()", boot, "boot must not wait for the network")

    def test_nothing_ever_leaves_the_page_to_sign_in(self):
        """A half-scored card lives only in memory. The app's sign-in is a sheet over the page;
        there is no redirect left anywhere that could navigate away from one."""
        src = code("graph.js") + code("app.js")
        for word in ("Redirect(", "location.href =", "location.assign", "location.replace"):
            self.assertNotIn(word, src)
    def test_last_sync_means_everything_came_down(self):
        """A pull with a failed step must not move lastSync, or the next foreground would skip
        the retry — and the flush of old never set it at all after a failure."""
        src = code("sync.js")
        self.assertRegex(src, r"if \(pull && !pulls\.some\(.*failed.*\)\) meta\.lastSync")
        self.assertNotIn("lastSync:", code("app.js").replace("m.lastSync", ""))

    def test_a_refused_card_does_not_block_the_queue(self):
        src = code("sync.js")
        self.assertIn("Store.noteFailure(item.path, msg)", src)
        self.assertIn("function noteFailure(", code("store.js"))
        self.assertIn("i.error", code("app.js"), "the Sync screen shows which card and why")

    def test_one_token_serves_a_burst(self):
        src = code("graph.js")
        self.assertIn("tokenInflight", src)
        self.assertIn("listFolder", src)
        self.assertIn("$select=name,eTag,size,lastModifiedDateTime", src)

    def test_a_finished_sync_redraws_what_is_on_screen_not_the_tab(self):
        src = code("app.js")
        block = src[src.index("function onSync("):src.index("async function signInFlow(")]
        self.assertIn("currentScreen()", block)
        self.assertNotIn("app.tab", block)
        for screen in ("collection", "detail", "compare", "analysis", "sync"):
            self.assertIn(f'case "{screen}"', block)
        self.assertNotIn('case "score"', block, "a card being written is never redrawn under a finger")
        self.assertIn('classList.contains("keyboard")', block)
        self.assertIn("window.scrollY", block)



class TestPhoneOnlyWiring(unittest.TestCase):
    """The store's half of phone-only mode runs for real in test_phone_js.py. This pins what the
    page does with it, and that the OneDrive road is still there to be chosen."""

    def setUp(self):
        self.src = code("app.js")

    def test_both_arrangements_are_offered(self):
        block = self.src[self.src.index("function modeCard("):self.src.index("function modeChooser(")]
        self.assertIn('opt("local", "This phone only"', block)
        self.assertIn('opt("onedrive", "OneDrive"', block)
        sync = self.src[self.src.index("function renderSync("):self.src.index("const refresh =")]
        self.assertEqual(sync.count("modeCard()"), 2, "shown in both modes, so either can be left")
        self.assertIn("onclick: signInFlow", sync, "the OneDrive screen still signs in")
        self.assertIn("onclick: refresh", sync)

    def test_a_phone_that_has_not_chosen_is_asked_on_its_first_screen(self):
        block = self.src[self.src.index("function emptyCollectionNote("):self.src.index("function localCard(")]
        self.assertIn("return modeChooser()", block)
        self.assertIn("emptyCollectionNote()", self.src[self.src.index("function renderCollection("):])

    def test_leaving_onedrive_says_what_it_costs(self):
        block = self.src[self.src.index("function chooseMode("):self.src.index("function applyMode(")]
        self.assertEqual(block.count("window.confirm"), 2, "each direction is confirmed")
        self.assertIn("not sent to the PC later", block)

    def test_phone_only_adds_a_bottle_straight_in_and_onedrive_still_queues_it(self):
        block = self.src[self.src.index("function renderAdd("):self.src.index("function startBarPour(")]
        self.assertIn("Store.addLocalSpirit(bottleFields(fields))", block)
        self.assertIn('Store.submitPending("Bottle", filled)', block)
        self.assertLess(block.index("if (local) {"), block.index("Store.submitPending("),
                        "the phone-only branch must return before the approval queue")

    def test_a_phone_only_book_loads_no_sign_in_library(self):
        boot = self.src[self.src.index("async function boot("):]
        self.assertLess(boot.index("if (Store.isLocal()) return;"), boot.index("Graph.resume()"))

    def test_a_backup_can_be_taken_and_put_back(self):
        self.assertIn("Store.exportAll()", self.src)
        self.assertIn("Store.importAll(", self.src)
        block = self.src[self.src.index("function importBook("):self.src.index("function backupCard(")]
        self.assertLess(block.index("window.confirm"), block.index("Store.importAll("),
                        "an import overwrites the phone; it asks first")
        self.assertIn('id="tab-sync-label"', text("index.html"))

    def test_a_phone_only_card_is_not_waiting_for_anything(self):
        self.assertIn("!c._sent && !c._local", self.src)


class TestAddForm(unittest.TestCase):
    """Type is picked from the workbook's list, and an age can be a word. Both were plain text
    boxes: one let "Burbon" through, and the other had a digits-only keypad that could not type
    NAS at all."""

    def setUp(self):
        self.js = code("app.js")
        self.css = text("style.css")

    def test_type_is_chosen_from_the_list(self):
        self.assertIn("Store.types()", self.js)
        self.assertIn('el("select"', self.js)
        self.assertNotIn('input("Type"', self.js, "a free-text Type is how a misspelling gets in")
        self.assertIn("typeField(),", self.js)

    def test_there_is_room_for_a_type_the_list_does_not_hold(self):
        self.assertIn('el("option", { value: OTHER_TYPE }, "Other…")', self.js)
        self.assertIn("other.hidden = !typed", self.js)
        self.assertIn("Store.canonicalType(fields.Type)", self.js)

    def test_age_offers_the_two_words_a_label_may_carry(self):
        self.assertIn('[["NAS", "no age statement"], ["N/A", "not applicable"]]', self.js)
        self.assertNotIn('input("Age"', self.js)
        self.assertIn("ageField(),", self.js)
        self.assertIn('inputmode: "numeric"', self.js, "years are still typed on the number pad")

    def test_the_drop_down_does_not_zoom_the_page(self):
        """A select under 16 px zooms Safari on focus exactly as an input does."""
        block = re.search(r"textarea, input\[type=\"text\"\][^{]*\{[^}]*\}", self.css)
        self.assertIn("select", block.group(0).split("{")[0])
        self.assertIn("font-size: 16px", block.group(0))

    def test_the_age_words_are_big_enough_to_tap(self):
        rule = re.search(r"\.age-row \.chip\s*\{[^}]*\}", self.css)
        self.assertIsNotNone(rule)
        self.assertIn("min-height: 44px", rule.group(0))


class TestExcelExportWiring(unittest.TestCase):
    """A phone-only book can be taken out as an Excel workbook shaped like the PC's. What the
    file holds is checked by running the writer (test_phone_js.py); this is the wiring."""

    def setUp(self):
        self.js = code("app.js")
        self.xlsx = code("xlsx.js")

    def test_it_is_offered_to_a_phone_only_book_and_to_no_other(self):
        """With a PC behind the phone the PC's workbook is the collection. A second file of the
        same shape, without its photographs, is only something to mistake for it."""
        self.assertEqual(self.js.count("workbookCard()"), 2, "defined once, used once")
        self.assertIn("fill(screens.sync, localCard(q), workbookCard(), backupCard(), modeCard());", self.js)
        self.assertIn('"Export to Excel"', self.js)

    def test_the_file_is_not_given_the_master_s_name(self):
        self.assertIn("`Tasting Book Collection ${Store.today()}.xlsx`", self.js)

    def test_the_writer_is_synchronous_so_the_tests_can_run_it(self):
        """The platform's CompressionStream does not exist in the V8 the tests use. A writer that
        needed it would be a writer nobody had checked, so the DEFLATE is its own."""
        self.assertIn("function exportWorkbook() {", self.js)
        self.assertIn("Xlsx.collectionBook(Store.spirits(), { types: Store.types() })", self.js)
        for word in ("await ", "async ", "Promise", "CompressionStream"):
            self.assertNotIn(word, self.xlsx)
    def test_the_writer_needs_no_page_and_no_library(self):
        for word in ("TextEncoder", "import ", "require("):
            self.assertNotIn(word, self.xlsx)
        # Whole words: "officedocument." is in every content type an .xlsx declares.
        self.assertIsNone(re.search(r"(?<![A-Za-z])(document|window|navigator)\.", self.xlsx))
        html = text("index.html")
        self.assertLess(html.index('src="xlsx.js"'), html.index('src="app.js"'))

    def test_the_backup_still_goes_out_and_comes_back(self):
        """The workbook has no scores in it and cannot be imported. The backup is still the copy
        that restores a phone."""
        self.assertIn('"application/json", Store.exportAll())', self.js)
        self.assertIn("Store.importAll(", self.js)

    def test_a_file_leaves_through_the_app_and_no_other_way(self):
        """The browser's share sheet and its downloads went with the web version. One download
        is left, on the page the old address shows, and nowhere in the app."""
        hand = self.js[self.js.index("async function handOver("):self.js.index("function workbookCard(")]
        self.assertIn('if (!Native.caps.has("share"))', hand)
        self.assertIn('Native.request("file.share"', hand)
        for gone in ("navigator.share", "canShare", "createObjectURL", "download:"):
            self.assertNotIn(gone, hand)
        self.assertEqual(self.js.count("createObjectURL"), 1)
        self.assertNotIn("Home Screen", self.js)


class TestScreensAreLaidOutForHowTheyAreUsed(unittest.TestCase):
    """Three things the screens made harder than they needed to be: a scorecard nearly three
    screens long, half the collection's filters off the edge of the phone, and a Sync screen that
    opened on a setting chosen once."""

    def setUp(self):
        self.js = code("app.js")
        self.css = text("style.css")
        self.score = self.js[self.js.index("function renderScore()"):self.js.index("function fitNotes()")]

    def test_a_category_note_is_folded_until_it_is_wanted(self):
        """Ten note boxes open at once were a third of the card's height."""
        self.assertIn('class: "note-add", hidden: written ? "" : null', self.score)
        self.assertIn('spellcheck: "true", hidden: written ? null : ""', self.score)
        self.assertIn("addNote.hidden = true; notes.hidden = false; notes.focus();", self.score)
        self.assertLess(self.score.index("addNote,"), self.score.index("val),"), "in the head row, not a row of its own")

    def test_a_note_opened_and_left_empty_folds_back(self):
        blur = self.score[self.score.index('notes.addEventListener("blur"'):]
        blur = blur[:blur.index("});") + 3]
        self.assertIn("if (notes.value.trim()) return;", blur)
        self.assertIn("notes.hidden = true;", blur)
        self.assertIn("addNote.hidden = false;", blur)

    def test_the_small_button_is_still_a_whole_finger_wide(self):
        rule = re.search(r"\.note-add::before\s*\{[^}]*\}", self.css)
        self.assertIsNotNone(rule, "the visible pill is ~20 px; the hit area is what makes it tappable")
        self.assertIn("inset: -12px -10px", rule.group(0))

    def test_a_sitting_being_corrected_shows_what_it_already_says(self):
        """The boxes used to open empty on an edit: the notes and the venue were kept and sent
        back unchanged, but could be neither read nor corrected."""
        self.assertIn("}, written);", self.score)
        self.assertIn('}, d.overall || "");', self.score)
        self.assertIn("value: d.venue || null", self.score)
        for opener in ('show("score", "Scorecard", { push: true });', 'show("score", "Edit sitting", { push: true });'):
            after = self.js[self.js.index(opener) + len(opener):][:40]
            self.assertIn("fitNotes();", after, "measured only once the screen is showing")

    def test_two_labels_never_share_two_narrow_cells(self):
        """A 20-point strip has cells about 14 points wide. A score of 16 beside the tick at 15
        printed as "1516"."""
        self.assertIn("const crowded = !showAll && v !== null && Math.abs(n - v) === 1;", self.score)
        self.assertIn("(n % 5 === 0 && !crowded)", self.score)

    def test_venue_comes_after_the_scores(self):
        """Most pours are at home and leave it blank; it was the first thing on the card."""
        self.assertLess(self.score.index("cats,"), self.score.index('el("span", {}, "Venue"), venue)'))
        self.assertLess(self.score.index('el("span", {}, "Overall notes")'),
                        self.score.index('el("span", {}, "Venue"), venue)'))
        self.assertEqual(self.score.count('"Venue"'), 1)

    def test_the_filters_asked_most_are_one_tap_and_not_scored_is_one_of_them(self):
        """With nothing in force the row offers the three asked most, so they are still a single
        tap; each stands for the filters it sets."""
        short = self.js[self.js.index("function filterShortcuts("):self.js.index("function paintFilters(")]
        self.assertIn('["Not scored", { scored: "no" }]', short)
        self.assertIn('["Scored", { scored: "yes" }]', short)
        self.assertLess(short.index('"In stock"'), short.index('"Not scored"'))
        self.assertIn('"Everything you have has been scored."', self.js)
    def test_the_sync_screen_opens_on_what_it_is_for(self):
        """"Where your book lives" is chosen once. It used to sit above the status and the
        Refresh button on every visit."""
        sync = self.js[self.js.index("function renderSync()"):self.js.index("const refresh = ")]
        self.assertNotRegex(sync, r"fill\(screens\.sync,\s*modeCard\(\)")
        self.assertRegex(sync, r"backupCard\(\),\s*modeCard\(\)\);")
        self.assertLess(sync.index("waiting to upload"), sync.rindex("modeCard()"))

    def test_a_comparison_can_start_from_the_bottle(self):
        self.assertIn('CompareView.begin(code); setTab("compare");', self.js)
        cmp_js = code("compare.js")
        self.assertIn("return { render, begin, reset:", cmp_js)
        self.assertIn("picking = codes.length < 2;", cmp_js)
        self.assertIn('(up to " + MAX + ")', cmp_js, "the text said four where the limit is six")
        self.assertNotIn("two to four", cmp_js)


class TestOneCollectionTwoViews(unittest.TestCase):
    """Collection and Table were two tabs for the same bottles, each with its own search box and
    its own filters that did not know about the other's. They are one tab now: a list and a
    table over one search, one set of filters, and five tabs instead of six."""

    def setUp(self):
        self.js = code("app.js")
        self.table = code("table.js")
        self.html = text("index.html")
        self.css = text("style.css")

    def fn(self, start):
        block = self.js[self.js.index(start):]
        return block[:block.index("\nfunction ")]

    def test_there_are_five_tabs(self):
        tabs = re.findall('data-tab="([a-z]+)"', self.html)
        self.assertEqual(tabs, ["collection", "add", "compare", "analysis", "sync"])
        self.assertNotIn("Six tabs", self.css, "the labels were shrunk to fit six")

    def test_one_search_and_one_set_of_filters_serve_both(self):
        """The table is handed what the collection is showing — exactly what the list is handed.
        It has no search box, no filter and no idea what was typed."""
        paint = self.fn("function paintRows()")
        self.assertIn("TableView.render(body, shownSpirits())", paint)
        self.assertIn("listSorted(shownSpirits())", paint)
        for gone in ('class: "search"', "let query", "let filter", "knownSpirits()"):
            self.assertNotIn(gone, self.table)
        self.assertIn("function render(host, spirits)", self.table)
    def test_the_switch_is_remembered(self):
        bar = self.fn("function paintViewBar(")
        self.assertIn('way("list", "List"), way("table", "Table")', bar)
        self.assertIn("Store.setMeta({ view })", bar)
        self.assertIn('if (Store.meta().view === "table") app.view = "table";', self.js)

    def test_typing_repaints_the_rows_and_leaves_the_box_alone(self):
        """The bar and the body are repainted on a keystroke; the search box above them is not,
        or it would lose the cursor on every letter."""
        self.assertIn("oninput: (e) => { app.query = e.target.value; paintRows(); }", self.js)
        paint = self.fn("function paintRows()")
        self.assertIn('document.getElementById("cview")', paint)
        self.assertNotIn('class: "search"', paint)
        self.assertNotIn("renderCollection()", paint)

    def test_a_finished_bottle_is_left_out_of_both_views_alike(self):
        """While the table carried the score it kept finished bottles that had earned one, and
        showed five rows more than the list under the same chip. It is the bottles now, so it
        shows the list's rows; what a finished bottle scored is in the Compare tab's table."""
        shown = self.fn("function shownSpirits(")
        self.assertIn("Store.passes(s, app.filters, {", shown)
        self.assertNotIn("record", shown)
        self.assertIn("function shownSpirits() {", self.js)
    def test_one_picker_stands_where_a_row_of_chips_stood(self):
        """A chip for every field sat between the filters and the first row. It is one chip now,
        opening the phone's own picker."""
        controls = self.table[self.table.index("function controls("):self.table.index("function render(")]
        self.assertEqual(controls.count("pickerChip("), 1)
        self.assertIn("FIELDS.map((f) => [f.key, f.label])", controls, "every field, not only the columns")
        for old in ("sortbar", "lensbar", "sortlabel", "lenspicker"):
            self.assertNotIn(old, self.table)
            self.assertNotIn(old, self.css)
    def test_a_header_tap_still_sorts_and_turns_the_sort_round(self):
        self.assertIn("onclick: () => pick(mine ? sort : f.key)", self.table)
        pick = self.table[self.table.index("function pick("):self.table.index("function controls(")]
        self.assertIn("if (sort === key) { if (!field(key).cmp) desc = !desc; }", pick)
        self.assertIn("paintRows();", pick, "the bar above the table names the sort, so it repaints too")

    def test_the_picker_is_a_real_select_the_finger_can_reach(self):
        chip = self.fn("function pickerChip(")
        self.assertIn('el("select", { "aria-label": name }', chip)
        self.assertIn('class: "chip pick"', chip)
        rule = self.css[self.css.index(".chip.pick select {"):]
        rule = rule[:rule.index("}")]
        self.assertIn("opacity: 0", rule)
        self.assertIn("inset: 0", rule)
        self.assertIn("font-size: 16px", rule, "smaller, and Safari zooms the page when it opens")

    def test_the_list_can_be_put_in_order_too(self):
        self.assertIn('["", "Shelf order"], ["book", "Book order"], ["score", "Score"], ["name", "Name"]', self.js)
        ordered = self.fn("function listSorted(")
        self.assertIn("if (!of) return spirits;", ordered, "the shelf's order is the order it arrives in")
        self.assertIn("(a === null) - (b === null)", ordered, "no value is not a low value: it goes last")

    def test_a_finished_sync_repaints_whichever_view_is_up(self):
        """And the filters with it: a sync can change which types there are to choose from."""
        sync = self.js[self.js.index("function onSync("):self.js.index("async function signInFlow(")]
        self.assertIn("else { paintFilters(); paintRows(); }", sync)
        self.assertNotIn("TableView", sync)


class TestTheCompareKeyStaysInSight(unittest.TestCase):
    """The bars carry no names: each is told from the next by its place in the group. Two screens
    down, with the card of totals scrolled away, a category was four anonymous bars. A short key
    of the same bottles in the same order now stays under the header."""

    def setUp(self):
        self.js = code("compare.js")
        self.css = text("style.css")

    def rule(self, selector):
        block = self.css[self.css.index(selector + " {"):]
        return block[:block.index("}")]

    def test_the_key_is_the_same_bottles_in_the_same_order(self):
        key = self.js[self.js.index('class: "cmp-key"'):self.js.index("const frozen = ")]
        self.assertIn("...items.map((it) =>", key, "built from the list the bars are built from")
        self.assertIn("it.spirit.name || it.spirit.display_name || it.code", key)
        self.assertIn("it.career.score.toFixed(1)", key)
        self.assertIn("accentFor(it.spirit.type)", key, "the bar's own colour, under its name")

    def test_two_bottles_of_one_name_are_still_told_apart(self):
        """Three bottles in this collection share a name. The code goes beside the score while
        there is room for it — up to four across."""
        self.assertIn('(it.spirit._encounter ? "Bar" : it.code) + " · "', self.js)
        self.assertIn('(items.length > 4 ? " many" : "")', self.js)
        self.assertIn(".cmp-key.many .cmp-key-code { display: none; }", self.css)

    def test_it_takes_no_room_so_nothing_moves_when_it_appears(self):
        """A strip that pushed the page down as it arrived would jolt the bars being read."""
        frozen = self.rule(".cmp-frozen")
        self.assertIn("position: sticky", frozen)
        self.assertIn("top: calc(var(--bar-h) + var(--safe-t))", frozen, "directly under the header")
        self.assertIn("height: 0", frozen)
        self.assertIn("position: absolute", self.rule(".cmp-key"))

    def test_it_shows_only_while_the_card_above_is_out_of_sight(self):
        key = self.rule(".cmp-key")
        self.assertIn("opacity: 0", key)
        self.assertIn("visibility: hidden", key)
        self.assertIn(".cmp-frozen.on .cmp-key { opacity: 1; visibility: visible; }", self.css)
        self.assertLess(self.js.index("head, frozen, card, el("), self.js.index("watch(card, frozen);"))

    def test_the_card_is_watched_not_the_scroll(self):
        """Nothing runs while a finger is dragging: only as the card's last edge crosses."""
        watch = self.js[self.js.index("function watch("):]
        self.assertIn("new IntersectionObserver(", watch)
        self.assertIn("if (watcher) watcher.disconnect();", watch, "every repaint makes a new card")
        self.assertIn('rootMargin: "-" + under + "px 0px 0px 0px"', watch, "measured from the header's foot")
        self.assertIn("entry.boundingClientRect.height > 0", watch, "a hidden screen is not 'scrolled away'")
        self.assertNotIn('addEventListener("scroll"', self.js)

    def test_a_tap_on_it_goes_back_to_the_card(self):
        self.assertIn('onclick: () => window.scrollTo({ top: 0, behavior: "smooth" })', self.js)


class TestEveryScoreIsATable(unittest.TestCase):
    """The Compare tab opens on a table of everything that has been scored — the total, the
    medal, and the whole breakdown across — sortable by any column. The bars for a chosen few
    are its second view."""

    def setUp(self):
        self.js = code("compare.js")
        self.css = text("style.css")

    def rule(self, selector):
        block = self.css[self.css.index(selector + " {"):]
        return block[:block.index("}")]

    def test_the_tab_opens_on_the_table(self):
        self.assertIn('let view = "table";', self.js)
        render = self.js[self.js.index("function render(host)"):]
        self.assertIn('if (view === "table" && !picking) { renderScores(host); return; }', render[:260])
        self.assertIn('way("table", "All scores"), way("bars", "Side by side")', self.js)

    def test_a_bottles_own_page_still_opens_the_bars(self):
        begin = self.js[self.js.index("function begin("):]
        self.assertIn('view = "bars";', begin[:120])

    def test_every_category_in_the_rubric_has_a_column(self):
        """Built from the rubric, so a category added to it is a column here without a line of
        code — and can be sorted on like the rest."""
        cols = self.js[self.js.index("function columns("):self.js.index("function scoreRows(")]
        self.assertIn('...cats.map((c) => ({ key: "cat:" + c.key, label: c.label || c.key, max: c.max,', cols)
        for key in ('"total"', '"medal"', '"flavour"', '"n"', '"best"', '"worst"', '"per_dollar"'):
            self.assertIn("key: " + key, cols)

    def test_everything_scored_is_in_it(self):
        """A record of what was given: finished bottles and bar pours are not left out of it the
        way they are left out of a list of what can be poured."""
        rows = self.js[self.js.index("function scoreRows("):self.js.index("function ordered(")]
        self.assertIn("knownSpirits().map(", rows)
        self.assertIn("if (!career) return null;", rows)
        self.assertNotIn("goneSpirit", rows)

    def test_any_column_sorts_it_from_its_header_or_from_the_picker(self):
        paint = self.js[self.js.index("function paintScores("):self.js.index("function render(host)")]
        self.assertIn("onclick: () => sortBy(c.key)", paint)
        self.assertIn('onclick: () => sortBy("name")', paint)
        self.assertIn("pickerChip(", paint)
        self.assertIn('cols.map((c) => [c.key, c.pick || c.label]).concat([["name", "Name"]])', paint)

    def test_the_header_row_and_the_name_column_stay_put(self):
        """Forty rows down and eight columns across, a figure still has to say whose it is and
        what it is. The pane scrolls both ways; the page does not."""
        wrap = self.rule(".stable-wrap")
        self.assertIn("overflow: auto", wrap)
        self.assertIn("min-height: 0", wrap, "or the pane grows instead of scrolling")
        head = self.rule(".stable th")
        self.assertIn("position: sticky", head)
        self.assertIn("top: 0", head)
        name = self.rule(".stable .s-name")
        self.assertIn("position: sticky", name)
        self.assertIn("left: 0", name)
        self.assertIn(".stable th.s-name { z-index: 3; }", self.css, "the corner sits over both")
        self.assertIn("border-collapse: separate", self.rule(".stable"),
                      "collapsed borders do not travel with a sticky cell")

    def test_the_pane_fills_what_is_left_of_the_screen(self):
        scores = self.rule(".scores")
        self.assertIn("100dvh", scores)
        self.assertIn("var(--tabs-h)", scores)
        self.assertIn("var(--bar-h)", scores)
        self.assertIn("body.keyboard .scores", self.css, "the tab bar is gone while the keyboard is up")

    def test_two_bottles_of_one_name_are_told_apart(self):
        rows = self.js[self.js.index("function scoreRows("):self.js.index("function ordered(")]
        self.assertIn('s._encounter ? "Bar" : s.code', rows)
        self.assertIn('s.proof ? s.proof + " pf" : null', rows)
        self.assertIn("s.release_year ? String(Math.round(s.release_year)) : null", rows)

    def test_typing_repaints_the_table_and_leaves_the_box_alone(self):
        self.assertIn("oninput: (e) => { find = e.target.value; paintScores(); }", self.js)
        paint = self.js[self.js.index("function paintScores("):self.js.index("function render(host)")]
        self.assertNotIn('class: "search"', paint)

    def test_a_row_opens_the_bottle(self):
        self.assertIn('onclick: () => openDetail(r.code) },\n        el("td", { class: "s-name"', self.js)


class TestTheCollectionsFiltersCombine(unittest.TestCase):
    """One row of chips, one lit at a time, could not ask "bourbon or rye, opened, not scored
    yet" — which is how a pour is chosen. Each filter is a group of choices now: any of the
    choices in a group will do, and every group with a choice must hold. The rule itself is
    Store.passes, run for real in test_phone_js.py; this is the wiring."""

    def setUp(self):
        self.js = code("app.js")
        self.css = text("style.css")

    def fn(self, start):
        block = self.js[self.js.index(start):]
        return block[:block.index("\nfunction ")]

    def test_every_filter_is_a_group_built_from_what_the_phone_holds(self):
        groups = self.fn("function filterGroups(")
        self.assertIn("Store.filterChoices(knownSpirits())", groups, "a type nobody has is not a choice")
        for key in ("scored", "status", "type", "kind", "region", "rarity"):
            self.assertIn('key: "%s"' % key, groups)
        self.assertIn(".filter((g) => g.options.length)", groups, "an empty group is not drawn")

    def test_a_choice_is_a_toggle_and_scored_is_one_or_the_other(self):
        toggle = self.fn("function toggleFilter(")
        self.assertIn('if (key === "scored") f.scored = f.scored === value ? "" : value;', toggle)
        self.assertIn("f[key].includes(value) ? f[key].filter((v) => v !== value) : [...f[key], value]", toggle)
        self.assertIn("paintFilters();", toggle)
        self.assertIn("paintRows();", toggle)

    def test_what_is_in_force_is_on_the_row_and_comes_off_with_a_tap(self):
        paint = self.fn("function paintFilters(")
        self.assertIn("a.whiskey ? toggleWhiskey()", paint)
        self.assertIn(": toggleFilter(a.key, a.value)),", paint)
        self.assertIn("`Filters · ${active.length}`", paint)
        self.assertIn('onclick: () => set({}) }, "Clear")', paint)
        active = self.fn("function activeFilters(")
        self.assertIn("for (const value of f[key])", active,
                      "read from the filters, so a choice a sync removed can still be taken off")

    def test_the_panel_is_the_whole_set_and_says_how_they_combine(self):
        paint = self.fn("function paintFilters(")
        self.assertIn("panel.hidden = !app.filterOpen;", paint)
        self.assertIn("...filterGroups().map(", paint)
        self.assertIn('"aria-pressed": String(isOn(g, value))', paint)
        self.assertIn("Within a group, any of your choices will do. Across groups, all of them must hold.", paint)
        self.assertIn("`Show ${shownSpirits().length}`", paint, "the list is under the panel, out of sight")

    def test_both_views_are_narrowed_by_the_same_filters(self):
        paint = self.fn("function paintRows()")
        self.assertIn("TableView.render(body, shownSpirits())", paint)
        self.assertIn("listSorted(shownSpirits())", paint)
        self.assertNotIn("app.filter ", self.js)
        self.assertNotIn("app.filter=", self.js)

    def test_typing_does_not_redraw_the_filters(self):
        """The search box, the chips and the panel are not the rows'; a keystroke repaints rows."""
        self.assertNotIn("paintFilters()", self.fn("function paintRows()"))
        render = self.fn("function renderCollection(")
        self.assertLess(render.index("paintFilters();"), render.rindex("paintRows();"))

    def test_an_empty_list_says_why_when_one_filter_explains_it(self):
        why = self.fn("function emptyBecause(")
        self.assertIn('"No finished bottle was scored while it lasted."', why)
        self.assertIn('"Nothing matches these filters."', why)

    def test_a_filter_in_force_looks_different_from_one_being_chosen(self):
        self.assertIn(".chip.on { border-color: var(--brass); color: var(--brass-bright); }", self.css)
        self.assertIn(".fopts { display: flex; flex-wrap: wrap;", self.css)


class TestMovingASittingAndGatheringBottles(unittest.TestCase):
    """The wiring for two things Store does (and test_phone_js.py runs): a sitting scored against
    the wrong bottle is moved to the right one, and a name held more than once is one row."""

    def setUp(self):
        self.js = code("app.js")
        self.html = text("index.html")
        self.css = text("style.css")

    def fn(self, start):
        block = self.js[self.js.index(start):]
        return block[:block.index("\nfunction ")]

    def test_the_sitting_screen_offers_the_move(self):
        sitting = self.fn("function openSitting(")
        self.assertIn('onclick: () => openMove(card, spirit) }, "Move to another bottle")', sitting)
        self.assertIn('id="screen-move"', self.html)
        self.assertIn('move: document.getElementById("screen-move")', self.js)

    def test_choosing_a_bottle_moves_the_card_and_lands_on_that_bottle(self):
        move = self.fn("function openMove(")
        self.assertIn("window.confirm(", move)
        self.assertLess(move.index("Store.moveCard(card, s.code);"), move.index("flush();"))
        self.assertIn("openDetail(s.code, { push: false });", move,
                      "the chevron must not lead back to a sitting that is no longer there")
        self.assertIn('["sitting", "detail"].includes(', move)

    def test_every_bottle_is_a_possible_home_the_same_name_first(self):
        move = self.fn("function openMove(")
        self.assertIn("knownSpirits().filter((s) => s.code !== card.spirit_id)", move,
                      "finished bottles and bar pours included: this corrects a record")
        self.assertIn("Store.groupKey(s) === sameAs", move)
        self.assertLess(move.index('"Same name"'), move.index('"Everything else"'))

    def test_a_moved_sitting_is_listed_only_where_it_now_is(self):
        """The PC's published list still has it under the old bottle until it has read the move."""
        sittings = self.fn("function sittingsFor(")
        self.assertIn("new Set(Store.cards().map((c) => c.tasting_id))", sittings)

    def test_a_moved_card_counts_for_its_new_bottle_until_the_pc_lists_it_there(self):
        """Not by the clock: the PC may have done its sums after the move but before it arrived."""
        counted = self.js[self.js.index("const countedLocally = "):]
        counted = counted[:counted.index("\nfunction ")]
        self.assertIn("if (c.moved_from && listed) return !published.has(c.tasting_id);", counted)

    def test_the_list_shows_one_row_for_a_name_held_more_than_once(self):
        paint = self.fn("function paintRows()")
        self.assertIn("for (const g of Store.groupSpirits(spirits))", paint)
        self.assertIn("if (g.members.length === 1) { list.append(spiritRow(g.members[0])); continue; }", paint)
        self.assertIn("if (open) for (const s of g.members) list.append(spiritRow(s, true));", paint)
        self.assertNotIn("function groupKey", self.js, "the rule is Store's, so the tests can run it")

    def test_an_opened_row_names_each_bottle_by_what_tells_it_apart(self):
        row = self.fn("function spiritRow(")
        self.assertIn("member ? Store.memberLabel(s) : (s.name || s.display_name || s.code)", row)
        group = self.fn("function groupRow(")
        self.assertIn('"aria-expanded": String(open)', group)
        self.assertIn("paintRows();", group)
        self.assertIn(".row.group.open .chev { transform: rotate(90deg); }", self.css)
        self.assertIn(".row.member { margin-left: 18px;", self.css)

class TestThePhoneRoundsAsThePcDoes(unittest.TestCase):
    """One bottle must not read 85.2 on the desktop and 85.3 on the phone. Both round half-up; the
    phone does it on whole numbers (Store.meanHalfUp, run in test_phone_js.py) wherever it has the
    sittings' own totals to add up."""

    def setUp(self):
        self.js = code("app.js")
        block = self.js[self.js.index("function careerFor("):]
        self.career = block[:block.index("\nfunction ")]

    def test_a_folded_score_is_summed_exactly_where_the_pc_listed_its_sittings(self):
        self.assertIn("Store.meanHalfUp((fromPc?.sum || 0) + mine, n)", self.career)
        self.assertIn("halfUp1((fromPc.score * pcN + mine) / n)", self.career,
                      "an older PC publishes no list; its rounded mean is all there is")

    def test_the_medal_is_taken_from_the_score_as_shown(self):
        self.assertIn("Store.medalFor(Math.round(score), app.rubric)", self.career)
        self.assertIn("medal: rub ? medalFor(Math.round(score), rub) : pc.medal", code("store.js"))

    def test_nothing_rounds_a_score_by_multiplying_a_float_by_ten(self):
        for name in ("app.js", "store.js"):
            self.assertNotRegex(code(name), r"Math\.round\([^;\n]*\* 10\) / 10",
                                "%s: use Store.meanHalfUp or halfUp1" % name)

class TestABottleIsNamedInFull(unittest.TestCase):
    """The table's Name column read "8 Year", "8 Year", "8 Year": a name means nothing without
    its distillery. And a bottle's own page did not show the workbook's note about it."""

    def setUp(self):
        self.table = code("table.js")
        self.app = code("app.js")
        self.css = text("style.css")

    def test_the_tables_name_cell_carries_the_distillery(self):
        self.assertIn('el("div", { class: "t-title" }, r.name)', self.table)
        self.assertIn('r.distillery ? el("div", { class: "t-sub" }, r.distillery) : null', self.table)
        self.assertIn('distillery: String(s.distillery || "").trim(),', self.table)
        self.assertIn(".ptable .t-sub {", self.css)

    def test_the_columns_stand_code_name_year_type_proof_size_qty_n(self):
        """The order the owner reads a bottle in: its code, what it is, the year, then the rest —
        with how much of it there is (size, and how many of a sample) before the sittings."""
        core = re.findall(r'\{ key: "(\w+)", label: "[^"]+", core: true', self.table)
        self.assertEqual(core, ["code", "name", "year", "type", "proof", "size", "qty", "n"])
        self.assertIn("oz: oz || null, size: Store.sizeText(s), qty: Store.quantityOf(s),", self.table)
        self.assertIn('let sort = "name";', self.table, "it still opens in name order")

    def test_equal_names_fall_in_distillery_order(self):
        self.assertIn("of: (r) => `${r.name} ${r.distillery}`.toLowerCase()", self.table)

    def test_book_order_is_an_order_but_not_a_column(self):
        self.assertIn('{ key: "book", label: "Book order", within: "name",', self.table)
        self.assertIn("cmp: (a, b) => Store.bookOrder(a.spirit, b.spirit)", self.table)
        self.assertIn("if (f.cmp) return f.cmp(a, b);", self.table)
        self.assertIn("if (sort === key) { if (!field(key).cmp) desc = !desc; }", self.table,
                      "the book's order runs one way: turned round, its blanks would come first")
        self.assertNotIn('key: "distillery"', self.table,
                         "book order starts with the distillery; two such orders would be one")
        self.assertIn("return chosen.within || core.includes(chosen) ? core : core.concat([chosen]);",
                      self.table)
        self.assertIn("const mine = sort === f.key || chosen.within === f.key;", self.table,
                      "the name's header says Book order while the rows are in it")

    def test_the_list_offers_book_order_beside_the_orders_it_had(self):
        app_src = code("app.js")
        sorts = re.findall(r'\["(\w*)", "([^"]+)"\]', app_src[app_src.index("const LIST_SORTS"):][:300])
        self.assertEqual([label for _, label in sorts],
                         ["Shelf order", "Book order", "Score", "Name", "Type", "Age", "Proof", "Year"])
        self.assertIn('if (app.listSort === "book") return [...spirits].sort(Store.bookOrder);', app_src)

    def test_the_bottles_page_shows_the_special_note(self):
        block = self.app[self.app.index("function openDetail("):]
        detail = block[:block.index("\nfunction ")]
        self.assertIn('["Special note", Store.specialNote(s)]', detail)
        self.assertIn('["Comment", String(s.comment ?? "").trim()]', detail)
        self.assertIn(".filter(([, text]) => text)", detail, "no empty box for a bottle with no note")
        self.assertIn(".spirit-note {", self.css)

class TestTheTypeFilterOffersWhiskey(unittest.TestCase):
    """The wiring for Store.toggleWhiskey (run in test_phone_js.py): a chip at the head of the
    types that ticks every whiskey type, and one chip for them in the row of what is in force."""

    def setUp(self):
        self.js = code("app.js")
        self.css = text("style.css")

    def fn(self, start):
        block = self.js[self.js.index(start):]
        return block[:block.index("\nfunction ")]

    def test_the_type_group_opens_with_whiskey(self):
        paint = self.fn("function paintFilters()")
        self.assertIn('if (g.key !== "type" || family.length < 2) return null;', paint,
                      "only among the types, and only when it stands for more than one")
        self.assertIn("const master = whiskeyChip(g);", paint)
        self.assertIn("onclick: toggleWhiskey,", paint)
        self.assertIn(".chip.master { border-style: dashed; }", self.css)

    def test_its_types_hang_under_it_and_the_others_stand_apart(self):
        """A master type is drawn as one, so what "Whiskey" takes in can be read off the screen."""
        paint = self.fn("function paintFilters()")
        self.assertIn("const family = g.options.filter(([value]) => Store.isWhiskey(value));", paint)
        self.assertIn("const others = g.options.filter(([value]) => !Store.isWhiskey(value));", paint)
        master = paint.index('el("div", { class: "fopts" }, master),')
        sub = paint.index('class: `fopts fsub${master.classList.contains("active") ? " on" : ""}`')
        rest = paint.index("...others.map((o) => choice(g, o))")
        self.assertLess(master, sub)
        self.assertLess(sub, rest)
        self.assertIn(".fsub { margin: 8px 0 12px 10px; padding-left: 12px; border-left: 2px solid var(--line); }",
                      self.css)

    def test_a_group_with_no_master_is_one_row_of_choices_as_before(self):
        paint = self.fn("function paintFilters()")
        self.assertIn('if (!master) return [el("div", { class: "fopts" }, ...g.options.map((o) => choice(g, o)))];',
                      paint)

    def test_the_press_goes_through_the_stores_rule(self):
        toggle = self.fn("function toggleWhiskey()")
        self.assertIn("Store.toggleWhiskey(app.filters.type, Store.filterChoices(knownSpirits()).type)", toggle)
        self.assertLess(toggle.index("paintFilters();"), toggle.index("paintRows();"))

    def test_all_of_them_ticked_reads_as_one_chip(self):
        active = self.fn("function activeFilters()")
        self.assertIn('if (key === "type" && whiskey) mine.push({ key, whiskey: true, label: "Whiskey" });', active)
        self.assertIn('if (key === "type" && whiskey && Store.isWhiskey(value)) continue;', active)
        self.assertIn("a.whiskey ? toggleWhiskey()", self.fn("function paintFilters()"))

class TestSelectAllInTheBigFilterGroups(unittest.TestCase):
    """Type and Region have a lot in them. Select all ticks a whole group, so "everything but
    tequila and rum" is all of them and two taps — and the row above does not fill with chips."""

    def setUp(self):
        self.js = code("app.js")
        self.css = text("style.css")

    def fn(self, start):
        block = self.js[self.js.index(start):]
        return block[:block.index("\nfunction ")]

    def test_a_group_with_a_lot_in_it_offers_select_all_beside_its_name(self):
        paint = self.fn("function paintFilters()")
        self.assertIn("if (g.one || g.options.length < MANY_CHOICES) return null;", paint,
                      "not Scored, which takes one answer, and not the short groups")
        self.assertIn('el("div", { class: "flabel" }, el("span", {}, g.label), allButton(g))', paint)
        self.assertIn("const MANY_CHOICES = 6;", self.js)

    def test_it_ticks_every_choice_and_then_offers_to_clear_them(self):
        paint = self.fn("function paintFilters()")
        self.assertIn("onclick: () => setGroup(g.key, all ? [] : values) },", paint)
        self.assertIn('all ? "Clear" : "Select all");', paint)
        group = self.fn("function setGroup(")
        self.assertIn("app.filters[key] = [...values];", group)
        self.assertLess(group.index("paintFilters();"), group.index("paintRows();"))

    def test_a_group_ticked_nearly_whole_is_one_chip_in_the_row(self):
        active = self.fn("function activeFilters()")
        self.assertIn("if (mine.length > ROW_CHIPS) {", active)
        self.assertIn("`Every ${GROUP_NAMES[key].toLowerCase()}`", active)
        self.assertIn("`${GROUP_NAMES[key]} · ${f[key].length}`", active)
        self.assertIn("out.push(...mine);", active, "a few are still a chip each")
        self.assertIn("a.group ? setGroup(a.key, [])", self.fn("function paintFilters()"),
                      "and that one chip takes the whole group off")

    def test_the_button_is_words_with_a_full_size_target(self):
        self.assertIn(".fall::before { content: \"\"; position: absolute; inset: -14px -12px; }", self.css)
        self.assertIn(".flabel { display: flex; align-items: center; justify-content: space-between; }", self.css)

class TestHowMuchOfItThereIs(unittest.TestCase):
    """A sample held twice is one row in the workbook that says 2, and two samples of one thing
    differ in nothing but their size. Both are shown where a sample is told from the next."""

    def setUp(self):
        self.js = code("app.js")

    def fn(self, start):
        block = self.js[self.js.index(start):]
        return block[:block.index("\nfunction ")]

    def test_an_opened_names_rows_say_the_size_and_the_count(self):
        row = self.fn("function spiritRow(")
        self.assertIn("const amount = [Store.sizeText(s), held > 1 ? `×${held}` : null];", row)
        self.assertIn('? [s.code, ...facts, ...amount].filter(Boolean).join(" · ")', row)

    def test_the_name_stays_in_view_while_the_table_is_drawn_sideways(self):
        """Eight columns do not fit a phone; Size and Qty are past the edge, and a count with no
        name beside it says nothing."""
        css = text("style.css")
        rule = css[css.index(".ptable th.t-name, .ptable td.t-name {"):]
        rule = rule[:rule.index("}")]
        self.assertIn("position: sticky; left: 0;", rule)
        self.assertIn("background: var(--bg);", rule, "or the columns show through it as they pass")
        self.assertIn('(f.key === "name" ? " t-name" : "")', code("table.js"), "the heading with it")

    def test_the_bottles_page_says_them_too(self):
        detail = self.fn("function openDetail(")
        self.assertIn("Store.sizeText(s), held > 1 ? `${held} in stock` : null]", detail)

if __name__ == "__main__":
    unittest.main(verbosity=2)
