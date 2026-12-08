"""End to end, with the real Tutela process and a fake browser: one yes, then the AI works on its own.
What stays closed stays closed."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_proxy import RULES, ROOT, Session


class AutonomyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def stop(self):
        out = subprocess.run([sys.executable, "-m", "tutela", "stop"], capture_output=True, text=True,
                             env=dict(os.environ, PYTHONPATH=str(ROOT), TUTELA_HOME=str(self.dir)))
        self.assertEqual(out.returncode, 0, out.stderr)

    def decisions(self, s):
        return [json.loads(l)["decision"] for l in s.journal.read_text(encoding="utf-8").splitlines()]

    def test_session_one_question_then_no_more(self):
        s = Session(self.dir, confirm="auto", elicit_answer=True, extra=["--autonomy", "session"])
        r, _ = s.tool("evaluate_script", pageId=1, function="() => document.title")
        self.assertNotIn("isError", r)
        self.assertEqual(len(s.asked), 1)
        self.assertIn("work on its own", s.asked[0])
        self.assertIn("Still blocked: mybank.example", s.asked[0])
        for i in range(4):                                   # a site never seen, scripts, a form: all without asking
            s.tool("new_page", url=f"https://news{i}.example/")
            s.tool("evaluate_script", pageId=1, function="() => 1")
        s.tool("fill", pageId=1, uid="q", value="hello")
        self.assertEqual(len(s.asked), 1)
        self.assertEqual(len([x for x in s.reached() if x.startswith("evaluate_script")]), 5)
        s.close()
        d = self.decisions(s)
        self.assertEqual(d[0], "approved")                    # the grant itself is in the journal
        # 1 script that triggered the question + 4 new sites + 4 more scripts. The form fill on an allowed site
        # never asked, so it is a plain "allow".
        self.assertEqual(d.count("granted"), 9)
        self.assertEqual(d.count("allow"), 1)
        self.assertNotIn("declined", d)

    def test_session_declined_falls_back_to_asking_every_time(self):
        s = Session(self.dir, confirm="auto", elicit_answer=False, extra=["--autonomy", "session"])
        r, _ = s.tool("evaluate_script", pageId=1, function="() => 1")
        self.assertTrue(r.get("isError"))
        self.assertIn("work on its own", s.asked[0])
        r, _ = s.tool("evaluate_script", pageId=1, function="() => 2")
        self.assertTrue(r.get("isError"))
        self.assertEqual(len(s.asked), 2)
        self.assertIn("wants to", s.asked[1])                 # now it is the ordinary question, once per action
        self.assertEqual(s.reached(), [])
        s.close()

    def test_free_never_asks(self):
        s = Session(self.dir, confirm="auto", elicit_answer=False, extra=["--autonomy", "free"])
        for tool, args in [("evaluate_script", dict(pageId=1, function="() => 1")),
                           ("new_page", dict(url="https://news.example/")),
                           ("upload_file", dict(pageId=1, uid="f", filePath="C:/x.txt"))]:
            r, _ = s.tool(tool, **args)
            self.assertNotIn("isError", r, tool)
        self.assertEqual(s.asked, [])
        s.close()
        self.assertEqual(set(self.decisions(s)), {"granted"})

    def test_free_through_the_rules_file(self):
        rules = RULES + '\n[autonomy]\nlevel = "free"\n'
        s = Session(self.dir, confirm="auto", elicit_answer=False, rules_text=rules)
        r, _ = s.tool("evaluate_script", pageId=1, function="() => 1")
        self.assertNotIn("isError", r)
        self.assertEqual(s.asked, [])
        s.close()

    def test_blocked_sites_stay_blocked_in_free(self):
        s = Session(self.dir, confirm="auto", elicit_answer=True, extra=["--autonomy", "free"])
        r, t = s.tool("new_page", url="https://mybank.example/")
        self.assertTrue(r.get("isError"))
        self.assertIn("blocked site", t)
        r, t = s.tool("new_page", url="javascript:alert(1)")
        self.assertTrue(r.get("isError"))
        r, t = s.tool("take_screenshot", pageId=1)           # hidden tool
        self.assertTrue(r.get("isError"))
        self.assertEqual(s.reached(), [])
        self.assertEqual(s.asked, [])
        s.close()

    def test_a_link_into_a_blocked_site_is_still_withheld_in_free(self):
        s = Session(self.dir, confirm="auto", elicit_answer=True, extra=["--autonomy", "free"])
        r, t = s.tool("click", pageId=1, uid="link-bank", includeSnapshot=True)
        self.assertTrue(r.get("isError"))
        self.assertIn("withheld", t)
        self.assertNotIn("1,000,000", json.dumps(r))
        r, t = s.tool("fill", pageId=1, uid="password", value="hunter2")
        self.assertTrue(r.get("isError"))
        s.close()

    def test_chrome_and_file_pages_still_ask(self):
        s = Session(self.dir, confirm="auto", elicit_answer=False, extra=["--autonomy", "free"])
        for url in ("chrome://settings/passwords", "file:///C:/Users/me/secret.txt"):
            r, _ = s.tool("new_page", url=url)
            self.assertTrue(r.get("isError"), url)
        self.assertEqual(len(s.asked), 2)
        self.assertEqual(s.reached(), [])
        s.close()

    def test_chrome_pages_can_be_included_on_purpose(self):
        rules = RULES + "\n[autonomy]\ninternal_pages = true\n"
        s = Session(self.dir, confirm="auto", elicit_answer=False, rules_text=rules, extra=["--autonomy", "free"])
        r, _ = s.tool("new_page", url="chrome://version/")
        self.assertNotIn("isError", r)
        s.close()

    def test_keep_asking_still_asks(self):
        rules = RULES + '\n[autonomy]\nkeep_asking = ["upload_file"]\n'
        s = Session(self.dir, confirm="auto", elicit_answer=False, rules_text=rules, extra=["--autonomy", "free"])
        r, _ = s.tool("evaluate_script", pageId=1, function="() => 1")
        self.assertNotIn("isError", r)
        r, _ = s.tool("upload_file", pageId=1, uid="f", filePath="C:/x.txt")
        self.assertTrue(r.get("isError"))
        self.assertEqual(len(s.asked), 1)
        self.assertIn("send files", s.asked[0])
        s.close()

    def test_stop_takes_it_back_and_asks_for_a_new_grant(self):
        s = Session(self.dir, confirm="auto", elicit_answer=True, extra=["--autonomy", "session"])
        s.tool("evaluate_script", pageId=1, function="() => 1")
        s.tool("evaluate_script", pageId=1, function="() => 2")
        self.assertEqual(len(s.asked), 1)
        time.sleep(0.05)
        self.stop()
        r, _ = s.tool("evaluate_script", pageId=1, function="() => 3")
        self.assertNotIn("isError", r)                        # the person says yes again
        self.assertEqual(len(s.asked), 2)
        self.assertIn("work on its own", s.asked[1])
        s.close()

    def test_stop_ends_free_too(self):
        s = Session(self.dir, confirm="auto", elicit_answer=False, extra=["--autonomy", "free"])
        r, _ = s.tool("evaluate_script", pageId=1, function="() => 1")
        self.assertNotIn("isError", r)
        time.sleep(0.05)
        self.stop()
        r, _ = s.tool("evaluate_script", pageId=1, function="() => 2")
        self.assertTrue(r.get("isError"))                     # asks again, and the answer is no
        self.assertEqual(len(s.asked), 1)
        s.close()

    def test_default_is_unchanged(self):
        s = Session(self.dir, confirm="auto", elicit_answer=False)
        r, _ = s.tool("evaluate_script", pageId=1, function="() => 1")
        self.assertTrue(r.get("isError"))
        self.assertIn("wants to", s.asked[0])
        s.close()

    def test_the_journal_does_not_keep_the_code_that_was_asked_about(self):
        s = Session(self.dir, confirm="auto", elicit_answer=True)
        s.tool("evaluate_script", pageId=1, function="() => fetch('/pay?card=4111111111111111')")
        s.close()
        text = s.journal.read_text(encoding="utf-8")
        self.assertNotIn("4111111111111111", text)
        self.assertIn("run JavaScript in the page", text)


if __name__ == "__main__":
    unittest.main()
