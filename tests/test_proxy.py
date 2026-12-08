"""End to end: a client talks to the real Tutela process, which talks to a fake browser.
The fake browser logs every call it receives, so we check what actually got through."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

RULES = """
[sites]
allow = ["github.com", "wikipedia.org"]
deny = ["mybank.example"]
unknown = "ask"
[tools]
deny = ["take_screenshot"]
[confirm]
timeout = 5
"""


class Session:
    def __init__(self, tmp: Path, confirm="deny", elicit_answer=None, rules_text=None, extra=()):
        self.log = tmp / "browser.log"
        self.journal = tmp / "journal.jsonl"
        rules = tmp / "rules.toml"
        rules.write_text(rules_text or RULES, encoding="utf-8")
        self.tmp = tmp
        env = dict(os.environ, PYTHONPATH=str(ROOT), TUTELA_HOME=str(tmp))
        self.p = subprocess.Popen(
            [sys.executable, "-m", "tutela", "run", "--rules", str(rules), "--journal", str(self.journal),
             "--confirm", confirm, *extra, "--", sys.executable, str(HERE / "fake_browser.py"), str(self.log)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        self.elicit_answer = elicit_answer
        self.asked = []
        self.nid = 0
        caps = {"elicitation": {}} if elicit_answer is not None else {}
        self.call_raw("initialize", {"protocolVersion": "2025-06-18", "capabilities": caps,
                                     "clientInfo": {"name": "test", "version": "0"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, msg):
        self.p.stdin.write((json.dumps(msg) + "\n").encode())
        self.p.stdin.flush()

    def call_raw(self, method, params):
        self.nid += 1
        mid = self.nid
        self.send({"jsonrpc": "2.0", "id": mid, "method": method, "params": params})
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("tutela exited")
            msg = json.loads(line)
            if msg.get("method") == "elicitation/create":
                self.asked.append(msg["params"]["message"])
                self.send({"jsonrpc": "2.0", "id": msg["id"],
                           "result": {"action": "accept", "content": {"allow": bool(self.elicit_answer)}}})
                continue
            if msg.get("id") == mid:
                return msg

    def tool(self, name, **args):
        r = self.call_raw("tools/call", {"name": name, "arguments": args})["result"]
        return r, r["content"][0]["text"]

    def reached(self):
        if not self.log.exists():
            return []
        return [json.loads(l)["tool"] + ":" + json.dumps(json.loads(l)["args"], sort_keys=True)
                for l in self.log.read_text().splitlines()]

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=10)
        self.p.stdout.close()


class ProxyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_allowed_site_goes_through(self):
        s = Session(self.dir)
        r, t = s.tool("new_page", url="https://github.com/lumantir/tutela")
        self.assertNotIn("isError", r)
        self.assertTrue(any("new_page" in x for x in s.reached()))
        s.close()

    def test_blocked_site_never_reaches_the_browser(self):
        s = Session(self.dir)
        r, t = s.tool("new_page", url="https://mybank.example/")
        self.assertTrue(r.get("isError"))
        self.assertIn("blocked site", t)
        self.assertEqual(s.reached(), [])
        s.close()

    def test_unknown_site_without_a_person_is_declined(self):
        s = Session(self.dir, confirm="deny")
        r, t = s.tool("new_page", url="https://news.example/")
        self.assertTrue(r.get("isError"))
        self.assertIn("declined", t)
        self.assertEqual(s.reached(), [])
        s.close()

    def test_person_says_yes_once_per_site(self):
        s = Session(self.dir, confirm="auto", elicit_answer=True)
        r, _ = s.tool("new_page", url="https://news.example/a")
        self.assertNotIn("isError", r)
        r, _ = s.tool("new_page", url="https://news.example/b")
        self.assertNotIn("isError", r)
        self.assertEqual(len(s.asked), 1)
        self.assertIn("news.example", s.asked[0])
        s.close()

    def test_person_says_no(self):
        s = Session(self.dir, confirm="auto", elicit_answer=False)
        r, t = s.tool("evaluate_script", pageId=1, function="() => document.cookie")
        self.assertTrue(r.get("isError"))
        self.assertIn("document.cookie", s.asked[0])
        self.assertEqual(s.reached(), [])
        s.close()

    def test_a_click_that_lands_on_a_blocked_site_stops_the_next_action(self):
        s = Session(self.dir)
        r, t = s.tool("click", pageId=1, uid="link-bank")      # allowed on github.com, lands on the bank
        self.assertTrue(r.get("isError"))
        self.assertIn("mybank.example", t)                     # the agent is told at once
        r, t = s.tool("fill", pageId=1, uid="password", value="hunter2")  # now on mybank.example
        self.assertTrue(r.get("isError"))
        self.assertIn("mybank.example", t)
        r, t = s.tool("take_snapshot", pageId=1)
        self.assertTrue(r.get("isError"))
        self.assertFalse(any(x.startswith("fill:") or x.startswith("take_snapshot:") for x in s.reached()))
        s.close()

    def test_content_of_a_blocked_page_is_withheld(self):
        s = Session(self.dir)
        r, t = s.tool("click", pageId=1, uid="link-bank", includeSnapshot=True)
        self.assertTrue(r.get("isError"))
        self.assertIn("withheld", t)
        self.assertNotIn("1,000,000", json.dumps(r))
        r, t = s.tool("navigate_page", pageId=1, type="back")   # leaving is allowed
        self.assertNotIn("isError", r)
        s.close()
        self.assertIn("withheld", s.journal.read_text(encoding="utf-8"))

    def test_hidden_tool_is_not_listed_and_refused(self):
        s = Session(self.dir)
        names = [t["name"] for t in s.call_raw("tools/list", {})["result"]["tools"]]
        self.assertNotIn("take_screenshot", names)
        self.assertIn("click", names)
        r, t = s.tool("take_screenshot", pageId=1)
        self.assertTrue(r.get("isError"))
        s.close()

    def test_journal_records_everything_and_verifies(self):
        s = Session(self.dir)
        s.tool("new_page", url="https://github.com/")
        s.tool("new_page", url="https://mybank.example/")
        s.tool("fill", pageId=1, uid="u", value="my-password")
        s.close()
        lines = [json.loads(l) for l in s.journal.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([l["decision"] for l in lines], ["allow", "deny", "allow"])
        self.assertNotIn("my-password", s.journal.read_text(encoding="utf-8"))
        out = subprocess.run([sys.executable, "-m", "tutela", "verify", "--journal", str(s.journal)],
                             capture_output=True, text=True, env=dict(os.environ, PYTHONPATH=str(ROOT)))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)


if __name__ == "__main__":
    unittest.main()
