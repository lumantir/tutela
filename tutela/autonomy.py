"""Autonomy: letting the AI work without asking, after a person said so once.

Levels (see `[autonomy]` in the rules):

  ask      every pending action waits for a person (the default)
  session  the first time something needs a person, ONE broad question is asked. If the answer is
           yes, nothing else asks until the session ends, the grant runs out, or `tutela stop`
  free     no questions at all

This module only keeps the state: whether a grant is in force. The proxy decides what it covers.
What it never covers is decided by the guard (blocked sites, javascript: addresses, hidden tools)
and by `strict` questions (Chrome's own pages, local files, pages Tutela cannot identify).
"""

from __future__ import annotations

import time
from pathlib import Path

from .rules import AutonomyRules


def stop_file() -> Path:
    from .rules import home
    return home() / "stop"


def write_stop(path: Path | None = None, now: float | None = None) -> Path:
    """`tutela stop`: everything granted before this moment is void."""
    path = path or stop_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(repr(time.time() if now is None else now), encoding="utf-8")
    return path


def _read_stop(path: Path) -> float:
    try:
        return float(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0.0


class Autonomy:
    def __init__(self, rules: AutonomyRules, stop_path: Path | None = None, clock=time.time):
        self.rules = rules
        self.stop_path = stop_path or stop_file()
        self.clock = clock
        self.started_at = clock()
        self.granted_at: float | None = None
        self.declined = False

    @property
    def level(self) -> str:
        return self.rules.level

    def active(self) -> bool:
        """Is the AI allowed to work on its own right now?"""
        if self.level == "ask":
            return False
        stopped = _read_stop(self.stop_path)
        if self.level == "free":
            return stopped <= self.started_at
        if self.granted_at is None:
            return False
        if stopped > self.granted_at:                       # `tutela stop`: back to asking
            self.granted_at = None
            return False
        if self.rules.minutes and self.clock() - self.granted_at > self.rules.minutes * 60:
            self.granted_at = None
            return False
        return True

    def needs_grant(self) -> bool:
        """Should the one broad question be asked now?"""
        return self.level == "session" and not self.declined and not self.active()

    def grant(self) -> None:
        self.granted_at = self.clock()
        self.declined = False

    def decline(self) -> None:
        """The person said no: from here on every action asks on its own, as in `ask`."""
        self.declined = True

    def covers(self, tool: str, strict: bool) -> bool:
        """Can this pending question be answered by the grant instead of a person?"""
        if self.level == "ask":
            return False
        if strict and not self.rules.internal_pages:
            return False
        return tool not in self.rules.keep_asking


def grant_question(rules: AutonomyRules, deny: list[str]) -> str:
    """The one broad question, in plain words. Says what it covers and what it does not."""
    until = ("until this session ends" if not rules.minutes
             else f"for {rules.minutes} minutes, or until this session ends")
    lines = [
        f"Let the AI work on its own {until}, without asking again?",
        "",
        "It may:",
        "• open and use any site that is not blocked",
        "• click, type and submit forms",
        "• run code in pages and send files from your disk",
        "• save screenshots and other files to your disk",
        "",
    ]
    if deny:
        lines.append("Still blocked: " + ", ".join(deny))
    else:
        lines.append("NO SITE IS BLOCKED. Anything you are logged into can be reached, such as your bank and "
                     "e-mail. Add them to sites.deny in your rules to protect them.")
    still = ["Chrome's own pages and local files (chrome://, file://)"] if not rules.internal_pages else []
    still += rules.keep_asking
    if still:
        lines.append("Still asks: " + ", ".join(still))
    lines += ["Everything is recorded in the journal. Run `tutela stop` to take this back."]
    return "\n".join(lines)
