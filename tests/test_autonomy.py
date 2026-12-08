import tempfile
import unittest
from pathlib import Path

from tutela.autonomy import Autonomy, grant_question, write_stop
from tutela.guard import Guard
from tutela.rules import AutonomyRules, Rules, RulesError


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class State(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.stop = Path(self.tmp.name) / "stop"
        self.clock = Clock()

    def tearDown(self):
        self.tmp.cleanup()

    def auto(self, **kw):
        return Autonomy(AutonomyRules(**kw), self.stop, self.clock)

    def test_ask_is_never_active_and_never_asks_for_a_grant(self):
        a = self.auto(level="ask")
        self.assertFalse(a.active())
        self.assertFalse(a.needs_grant())
        self.assertFalse(a.covers("click", strict=False))

    def test_session_needs_one_grant_then_stays_active(self):
        a = self.auto(level="session")
        self.assertFalse(a.active())
        self.assertTrue(a.needs_grant())
        a.grant()
        self.assertTrue(a.active())
        self.assertFalse(a.needs_grant())
        self.clock.t += 10 * 3600                      # no limit set: hours later it still holds
        self.assertTrue(a.active())

    def test_a_declined_grant_means_every_action_asks_as_usual(self):
        a = self.auto(level="session")
        a.decline()
        self.assertFalse(a.needs_grant())
        self.assertFalse(a.active())

    def test_grant_runs_out_after_the_minutes(self):
        a = self.auto(level="session", minutes=30)
        a.grant()
        self.clock.t += 29 * 60
        self.assertTrue(a.active())
        self.clock.t += 2 * 60
        self.assertFalse(a.active())
        self.assertTrue(a.needs_grant())               # a new question, not a silent renewal

    def test_stop_voids_a_session_grant_and_a_new_one_is_asked(self):
        a = self.auto(level="session")
        a.grant()
        self.clock.t += 5
        write_stop(self.stop, now=self.clock.t + 1)
        self.assertFalse(a.active())
        self.assertTrue(a.needs_grant())
        self.clock.t += 10
        a.grant()                                      # granted after the stop: valid again
        self.assertTrue(a.active())

    def test_free_is_on_until_stop(self):
        a = self.auto(level="free")
        self.assertTrue(a.active())
        write_stop(self.stop, now=self.clock.t + 1)
        self.assertFalse(a.active())

    def test_a_stop_from_before_this_session_does_not_cancel_it(self):
        write_stop(self.stop, now=self.clock.t - 500)
        self.assertTrue(self.auto(level="free").active())

    def test_a_broken_stop_file_does_not_cancel_anything(self):
        self.stop.write_text("not a number")
        self.assertTrue(self.auto(level="free").active())

    def test_what_a_grant_covers(self):
        a = self.auto(level="free", keep_asking=["upload_file"])
        self.assertTrue(a.covers("evaluate_script", strict=False))
        self.assertFalse(a.covers("upload_file", strict=False))            # kept asking
        self.assertFalse(a.covers("new_page", strict=True))                # chrome://, file://
        self.assertTrue(self.auto(level="free", internal_pages=True).covers("new_page", strict=True))


class Question(unittest.TestCase):
    def test_it_names_what_is_blocked(self):
        q = grant_question(AutonomyRules(level="session"), ["mybank.example", "mail.example"])
        self.assertIn("Still blocked: mybank.example, mail.example", q)
        self.assertIn("until this session ends", q)
        self.assertIn("tutela stop", q)
        self.assertIn("chrome://", q)

    def test_it_warns_when_nothing_is_blocked(self):
        q = grant_question(AutonomyRules(level="session"), [])
        self.assertIn("NO SITE IS BLOCKED", q)

    def test_it_states_the_time_limit_and_what_still_asks(self):
        q = grant_question(AutonomyRules(level="session", minutes=45, keep_asking=["upload_file"]), ["x.example"])
        self.assertIn("45 minutes", q)
        self.assertIn("upload_file", q)


class GuardMarksStrictQuestions(unittest.TestCase):
    def setUp(self):
        self.g = Guard(Rules.from_toml('[sites]\nallow=["github.com"]\ndeny=["mybank.example"]'))

    def test_unknown_site_is_not_strict(self):
        d = self.g.decide("new_page", {"url": "https://news.example/"}, None)
        self.assertEqual(d.action, "ask")
        self.assertFalse(d.strict)

    def test_script_on_an_allowed_page_is_not_strict(self):
        d = self.g.decide("evaluate_script", {"pageId": 1, "function": "() => 1"}, "https://github.com/")
        self.assertEqual(d.action, "ask")
        self.assertFalse(d.strict)

    def test_chrome_and_file_pages_are_strict(self):
        for url in ("chrome://settings/passwords", "file:///C:/Users/me/secret.txt"):
            d = self.g.decide("new_page", {"url": url}, None)
            self.assertEqual(d.action, "ask", url)
            self.assertTrue(d.strict, url)

    def test_acting_on_a_chrome_page_is_strict(self):
        d = self.g.decide("click", {"pageId": 1, "uid": "x"}, "chrome://settings/")
        self.assertEqual(d.action, "ask")
        self.assertTrue(d.strict)

    def test_a_page_tutela_cannot_identify_is_strict(self):
        d = self.g.decide("click", {"pageId": 9, "uid": "x"}, None)
        self.assertEqual(d.action, "ask")
        self.assertTrue(d.strict)           # it could be a blocked site: only a person decides

    def test_blocked_sites_are_refused_not_asked(self):
        self.assertEqual(self.g.decide("new_page", {"url": "https://mybank.example/"}, None).action, "deny")
        self.assertEqual(self.g.decide("click", {"pageId": 1, "uid": "x"}, "https://mybank.example/").action, "deny")

    def test_labels_keep_what_was_asked_but_not_your_words(self):
        d = self.g.decide("evaluate_script", {"pageId": 1, "function": "() => fetch('/pay?card=4111')"},
                          "https://github.com/")
        self.assertEqual(d.labels, ["run JavaScript in the page"])
        self.assertNotIn("4111", " ".join(d.labels))
        d = self.g.decide("new_page", {"url": "https://news.example/a?token=abc"}, None)
        self.assertEqual(d.labels, ["open news.example, which is not on your list"])
        d = self.g.decide("new_page", {"url": "chrome://settings/passwords"}, None)
        self.assertEqual(d.labels, ["open chrome://settings/passwords"])


if __name__ == "__main__":
    unittest.main()
