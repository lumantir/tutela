import unittest

from tutela.guard import Guard
from tutela.rules import Rules, RulesError

RULES = """
[sites]
allow = ["github.com", "wikipedia.org"]
deny = ["mybank.example", "mail.google.com"]
ask = ["linkedin.com"]
unknown = "ask"
[tools]
deny = ["take_heapsnapshot"]
"""


class SiteMatching(unittest.TestCase):
    def setUp(self):
        self.r = Rules.from_toml(RULES)

    def test_subdomains_are_covered(self):
        self.assertEqual(self.r.site_rule("https://github.com/x"), "allow")
        self.assertEqual(self.r.site_rule("https://gist.github.com/x"), "allow")
        self.assertEqual(self.r.site_rule("https://en.wikipedia.org/wiki/A"), "allow")

    def test_look_alikes_do_not_pass(self):
        for url in ["https://evilgithub.com/", "https://github.com.evil.io/", "https://github.co/"]:
            self.assertEqual(self.r.site_rule(url), "unknown", url)

    def test_user_info_disguise_is_not_trusted(self):
        self.assertEqual(self.r.site_rule("https://github.com@evil.io/"), "unknown")

    def test_deny_and_ask(self):
        self.assertEqual(self.r.site_rule("https://www.mybank.example/login"), "deny")
        self.assertEqual(self.r.site_rule("https://mail.google.com/mail/u/0"), "deny")
        self.assertEqual(self.r.site_rule("https://www.google.com/"), "unknown")
        self.assertEqual(self.r.site_rule("https://www.linkedin.com/feed"), "ask")

    def test_blank_and_other_schemes(self):
        self.assertEqual(self.r.site_rule("about:blank"), "allow")
        self.assertEqual(self.r.site_rule("chrome://settings"), "unknown")
        self.assertEqual(self.r.site_rule("file:///C:/secret.txt"), "unknown")

    def test_bad_rules_are_rejected(self):
        with self.assertRaises(RulesError):
            Rules.from_toml('[sites]\nallow=["a.com"]\ndeny=["a.com"]')
        with self.assertRaises(RulesError):
            Rules.from_toml('[sites]\nunknown="maybe"')
        with self.assertRaises(RulesError):
            Rules.from_toml('[oops]\nx=1')
        with self.assertRaises(RulesError):
            Rules.from_toml('[sites]\nallow=["a.com/path"]')


class Decisions(unittest.TestCase):
    def setUp(self):
        self.g = Guard(Rules.from_toml(RULES))

    def d(self, tool, args, url=None):
        return self.g.decide(tool, args, url)

    def test_open_allowed_site(self):
        self.assertEqual(self.d("new_page", {"url": "https://github.com/lumantir"}).action, "allow")

    def test_open_blocked_site(self):
        self.assertEqual(self.d("new_page", {"url": "https://mybank.example/"}).action, "deny")
        self.assertEqual(self.d("navigate_page", {"pageId": 1, "url": "https://mybank.example/"},
                                "https://github.com/").action, "deny")

    def test_unknown_site_asks_once_per_session(self):
        first = self.d("new_page", {"url": "https://news.example/a"})
        self.assertEqual(first.action, "ask")
        self.g.approved(first)
        self.assertEqual(self.d("new_page", {"url": "https://news.example/b"}).action, "allow")

    def test_nothing_on_a_blocked_page_not_even_reading(self):
        self.assertEqual(self.d("take_snapshot", {"pageId": 2}, "https://mybank.example/x").action, "deny")
        self.assertEqual(self.d("click", {"pageId": 2, "uid": "1"}, "https://mybank.example/x").action, "deny")

    def test_acting_on_allowed_page(self):
        self.assertEqual(self.d("click", {"pageId": 1, "uid": "1"}, "https://github.com/").action, "allow")
        self.assertEqual(self.d("fill", {"pageId": 1, "uid": "1", "value": "x"}, "https://github.com/").action, "allow")

    def test_ask_site_asks_for_every_action_but_reading(self):
        self.assertEqual(self.d("click", {"pageId": 1, "uid": "1"}, "https://www.linkedin.com/").action, "ask")
        self.assertEqual(self.d("take_snapshot", {"pageId": 1}, "https://www.linkedin.com/").action, "allow")

    def test_unidentified_page_asks_before_acting(self):
        self.assertEqual(self.d("click", {"pageId": 9, "uid": "1"}, None).action, "ask")

    def test_dangerous_tools_always_ask(self):
        d = self.d("evaluate_script", {"pageId": 1, "function": "() => document.cookie"}, "https://github.com/")
        self.assertEqual(d.action, "ask")
        self.assertIn("document.cookie", d.question)
        self.assertEqual(self.d("upload_file", {"pageId": 1, "uid": "u", "filePaths": ["C:/x"]},
                                "https://github.com/").action, "ask")

    def test_init_script_and_file_writes_ask(self):
        self.assertEqual(self.d("navigate_page", {"pageId": 1, "type": "reload", "initScript": "x()"},
                                "https://github.com/").action, "ask")
        self.assertEqual(self.d("take_screenshot", {"pageId": 1, "filePath": "C:/a.png"},
                                "https://github.com/").action, "ask")

    def test_code_urls_are_refused(self):
        for url in ["javascript:alert(1)", "data:text/html,<script>x()</script>"]:
            self.assertEqual(self.d("new_page", {"url": url}).action, "deny", url)

    def test_internal_pages_always_ask_even_if_unknown_is_allow(self):
        g = Guard(Rules.from_toml('[sites]\nunknown="allow"'))
        self.assertEqual(g.decide("new_page", {"url": "chrome://settings"}, None).action, "ask")
        self.assertEqual(g.decide("new_page", {"url": "https://any.example/"}, None).action, "allow")

    def test_navigating_away_a_tab_on_an_unlisted_site_asks(self):
        # A tab the person was using on a site not on any list is theirs: moving it asks.
        d = self.d("navigate_page", {"pageId": 7, "url": "https://github.com/"}, "https://www.gov.br/servicos")
        self.assertEqual(d.action, "ask")
        self.assertEqual(self.d("navigate_page", {"pageId": 7, "type": "back"}, "https://www.gov.br/x").action, "ask")
        self.assertEqual(self.d("navigate_page", {"pageId": 1, "url": "https://wikipedia.org/"},
                                "https://github.com/").action, "allow")

    def test_leaving_a_blocked_page_is_allowed(self):
        bank = "https://mybank.example/x"
        self.assertEqual(self.d("close_page", {"pageId": 2}, bank).action, "allow")
        self.assertEqual(self.d("navigate_page", {"pageId": 2, "type": "back"}, bank).action, "allow")
        self.assertEqual(self.d("navigate_page", {"pageId": 2, "url": "https://github.com/"}, bank).action, "allow")
        self.assertEqual(self.d("navigate_page", {"pageId": 2, "type": "reload"}, bank).action, "deny")

    def test_denied_tool(self):
        self.assertEqual(self.d("take_heapsnapshot", {"pageId": 1, "filePath": "x"}, "https://github.com/").action, "deny")

    def test_unknown_deny_mode(self):
        g = Guard(Rules.from_toml('[sites]\nallow=["github.com"]\nunknown="deny"'))
        self.assertEqual(g.decide("new_page", {"url": "https://other.example/"}, None).action, "deny")
        self.assertEqual(g.decide("click", {"pageId": 1, "uid": "1"}, "https://other.example/").action, "deny")


if __name__ == "__main__":
    unittest.main()
