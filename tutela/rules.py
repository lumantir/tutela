"""Rules: which sites the agent may use, which tools it may call, and what waits for a person.

Rules live in a small TOML file. Nothing in a web page can change them: they are read once,
outside the model, before the browser is touched.
"""

from __future__ import annotations

import fnmatch
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

# Tools that only look. They still respect blocked sites: a blocked page is not read either.
READ_TOOLS = {
    "list_pages", "select_page", "take_snapshot", "take_screenshot", "wait_for",
    "list_console_messages", "get_console_message", "list_network_requests",
    "get_network_request", "get_css_styles", "performance_analyze_insight",
    "performance_start_trace", "performance_stop_trace", "lighthouse_audit",
    "hover", "resize_page", "close_page", "screencast_stop",
}
# Tools that act on a page: click, type, submit.
ACT_TOOLS = {"click", "drag", "fill", "fill_form", "type_text", "press_key", "handle_dialog"}
# Tools that open a page at a URL.
NAV_TOOLS = {"navigate_page", "new_page"}
# Tools that can run code in the page, send files from your disk, or change who the browser claims to be.
DEFAULT_ASK_TOOLS = ["evaluate_script", "set_logpoints", "upload_file", "emulate",
                     "take_heapsnapshot", "screencast_start"]
# Arguments that write files on your disk.
FILE_ARGS = ("filePath", "requestFilePath", "responseFilePath", "outputDirPath")

UNKNOWN_CHOICES = ("ask", "allow", "deny")
AUTONOMY_LEVELS = ("ask", "session", "free")

STARTER = """\
# Tutela rules: what an AI agent may do in your browser.
# Nothing a web page says can change this file. Edit it, then run `tutela check`.

[sites]
# Sites the agent may open and use without asking. A domain also covers its subdomains.
allow = []                 # e.g. ["github.com", "wikipedia.org"]
# Sites the agent may never open, read or touch.
deny = []                  # e.g. ["mybank.com", "mail.google.com"]
# Sites where every action (click, type, submit) waits for your yes.
ask = []                   # e.g. ["linkedin.com"]
# Any other site: "ask" the first time it is opened in a session, "allow", or "deny".
unknown = "ask"

[tools]
# Tools that always wait for your yes: running code in a page, sending files from your disk...
ask = ["evaluate_script", "set_logpoints", "upload_file", "emulate", "take_heapsnapshot", "screencast_start"]
# Tools the agent will not even see.
deny = []
# Writing screenshots, traces or responses to files on your disk waits for your yes.
ask_on_file_write = true

[confirm]
# How long Tutela waits for an answer. No answer means no.
timeout = 120

[autonomy]
# "ask":     every pending action waits for your yes (default).
# "session": one yes, the first time something needs you, and the AI then works on its own until the
#            session ends, with no more questions. `tutela stop` takes it back.
# "free":    no questions at all. Blocked sites stay blocked either way.
level = "ask"
# End a session grant after this many minutes (0 = when the session ends).
minutes = 0
# Tools that keep asking even when the AI is on its own, e.g. ["upload_file"].
keep_asking = []
# Chrome's own pages and local files (chrome://, file://) keep asking unless this is true.
internal_pages = false
"""


class RulesError(ValueError):
    pass


@dataclass
class AutonomyRules:
    level: str = "ask"
    minutes: int = 0
    keep_asking: list[str] = field(default_factory=list)
    internal_pages: bool = False


@dataclass
class Rules:
    allow: list[str] = field(default_factory=list)
    deny: list[str] = field(default_factory=list)
    ask_sites: list[str] = field(default_factory=list)
    unknown: str = "ask"
    ask_tools: list[str] = field(default_factory=lambda: list(DEFAULT_ASK_TOOLS))
    deny_tools: list[str] = field(default_factory=list)
    ask_on_file_write: bool = True
    timeout: float = 120.0
    autonomy: AutonomyRules = field(default_factory=AutonomyRules)
    source: str = "built-in defaults"

    # ---- loading -------------------------------------------------------------------------
    @classmethod
    def from_toml(cls, text: str, source: str = "<text>") -> "Rules":
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise RulesError(f"{source}: {exc}") from None
        known = {"sites", "tools", "confirm", "autonomy"}
        extra = set(data) - known
        if extra:
            raise RulesError(f"{source}: unknown section(s): {', '.join(sorted(extra))}")
        sites = data.get("sites", {})
        tools = data.get("tools", {})
        confirm = data.get("confirm", {})
        r = cls(source=source)
        r.allow = _domains(sites.get("allow", []), "sites.allow", source)
        r.deny = _domains(sites.get("deny", []), "sites.deny", source)
        r.ask_sites = _domains(sites.get("ask", []), "sites.ask", source)
        r.unknown = sites.get("unknown", "ask")
        if r.unknown not in UNKNOWN_CHOICES:
            raise RulesError(f"{source}: sites.unknown must be one of {', '.join(UNKNOWN_CHOICES)}")
        r.ask_tools = _strings(tools.get("ask", DEFAULT_ASK_TOOLS), "tools.ask", source)
        r.deny_tools = _strings(tools.get("deny", []), "tools.deny", source)
        r.ask_on_file_write = bool(tools.get("ask_on_file_write", True))
        try:
            r.timeout = float(confirm.get("timeout", 120))
        except (TypeError, ValueError):
            raise RulesError(f"{source}: confirm.timeout must be a number of seconds") from None
        if r.timeout <= 0:
            raise RulesError(f"{source}: confirm.timeout must be positive")
        auto = data.get("autonomy", {})
        extra_keys = set(auto) - {"level", "minutes", "keep_asking", "internal_pages"}
        if extra_keys:
            raise RulesError(f"{source}: unknown key(s) in [autonomy]: {', '.join(sorted(extra_keys))}")
        r.autonomy.level = auto.get("level", "ask")
        if r.autonomy.level not in AUTONOMY_LEVELS:
            raise RulesError(f"{source}: autonomy.level must be one of {', '.join(AUTONOMY_LEVELS)}")
        minutes = auto.get("minutes", 0)
        if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes < 0:
            raise RulesError(f"{source}: autonomy.minutes must be a whole number, 0 or more (0 means until the session ends)")
        r.autonomy.minutes = minutes
        r.autonomy.keep_asking = _strings(auto.get("keep_asking", []), "autonomy.keep_asking", source)
        if not isinstance(auto.get("internal_pages", False), bool):
            raise RulesError(f"{source}: autonomy.internal_pages must be true or false")
        r.autonomy.internal_pages = auto.get("internal_pages", False)
        overlap = set(r.allow) & set(r.deny)
        if overlap:
            raise RulesError(f"{source}: a site cannot be both allowed and denied: {', '.join(sorted(overlap))}")
        return r

    @classmethod
    def load(cls, path: str | os.PathLike | None) -> "Rules":
        """Load rules from an explicit path, ./tutela.toml, ~/.tutela/rules.toml, or built-in defaults."""
        candidates = [Path(path)] if path else [Path("tutela.toml"), home() / "rules.toml"]
        for p in candidates:
            if p.is_file():
                return cls.from_toml(p.read_text(encoding="utf-8"), str(p))
        if path:
            raise RulesError(f"rules file not found: {path}")
        return cls()

    # ---- site decisions ----------------------------------------------------------------
    def site_of(self, url: str) -> tuple[str, str]:
        """Return (kind, host). kind is 'web', 'blank' or 'other' (chrome://, file:// ...)."""
        if not url or url.startswith("about:blank"):
            return "blank", ""
        parts = urlsplit(url)
        if parts.scheme in ("http", "https"):
            if parts.username or parts.password or "@" in parts.netloc:
                return "other", parts.netloc  # user-info in a URL is a classic disguise
            return "web", (parts.hostname or "").lower().rstrip(".")
        return "other", f"{parts.scheme}:"

    def site_rule(self, url: str) -> str:
        """'deny', 'ask', 'allow' or 'unknown' for the page at this URL."""
        kind, host = self.site_of(url)
        if kind == "blank":
            return "allow"
        if kind == "other":
            return "unknown"
        if _match(host, self.deny):
            return "deny"
        if _match(host, self.ask_sites):
            return "ask"
        if _match(host, self.allow):
            return "allow"
        return "unknown"

    def describe(self) -> str:
        def lst(xs):
            return ", ".join(xs) if xs else "(none)"
        unknown = {
            "ask": "asks you the first time each one is opened in a session",
            "allow": "opens without asking",
            "deny": "refuses to open",
        }[self.unknown]
        lines = [
            f"Rules from {self.source}",
            "",
            f"  Sites the agent may use freely:      {lst(self.allow)}",
            f"  Sites the agent may never touch:     {lst(self.deny)}",
            f"  Sites where every action asks you:   {lst(self.ask_sites)}",
            f"  Any other site:                      Tutela {unknown}.",
            "",
            f"  Tools that always ask you first:     {lst(self.ask_tools)}",
            f"  Tools hidden from the agent:         {lst(self.deny_tools)}",
            f"  Writing files to your disk:          {'asks you first' if self.ask_on_file_write else 'allowed'}",
            f"  Waiting for an answer:               {int(self.timeout)} s, then no.",
            "",
            *self._describe_autonomy(),
        ]
        return "\n".join(lines)

    def _describe_autonomy(self) -> list[str]:
        a = self.autonomy
        if a.level == "ask":
            return ["  Autonomy:                            off. Every pending action asks you."]
        how = ("works on its own from the start, with no questions" if a.level == "free"
               else "asks you ONCE, then works on its own until the session ends"
               + (f" or {a.minutes} minutes pass" if a.minutes else ""))
        lines = [f"  Autonomy:                            {a.level}. The AI {how}.",
                 "                                       Blocked sites stay blocked. `tutela stop` takes it back.",
                 f"  Still asks in autonomy:              {', '.join(a.keep_asking) if a.keep_asking else '(no tool)'}"
                 + ("" if a.internal_pages else ", chrome:// and file:// pages")]
        if not self.deny:
            lines.append("  WARNING: no site is blocked. Anything you are logged into is reachable: add your bank and e-mail to sites.deny.")
        return lines


def home() -> Path:
    return Path(os.environ.get("TUTELA_HOME") or Path.home() / ".tutela")


def _strings(value, name: str, source: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise RulesError(f"{source}: {name} must be a list of strings")
    return [v.strip() for v in value if v.strip()]


def _domains(value, name: str, source: str) -> list[str]:
    out = []
    for d in _strings(value, name, source):
        d = d.lower()
        if "://" in d:
            d = urlsplit(d).hostname or ""
        d = d.strip("/").rstrip(".")
        if d.startswith("*."):
            d = d[2:]
        if not d or "/" in d or " " in d:
            raise RulesError(f"{source}: {name}: not a domain: {d!r}")
        out.append(d)
    return out


def _match(host: str, domains: list[str]) -> bool:
    for d in domains:
        if "*" in d or "?" in d:
            if fnmatch.fnmatch(host, d):
                return True
        elif host == d or host.endswith("." + d):
            return True
    return False
