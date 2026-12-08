"""Command line: tutela run | init | check | log | verify | stop."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .autonomy import write_stop
from .journal import Journal, tail, verify
from .proxy import Proxy, default_server
from .rules import STARTER, Rules, RulesError, home


def _journal_path(arg: str | None) -> Path:
    return Path(arg) if arg else home() / "journal.jsonl"


def cmd_run(a) -> int:
    rules = Rules.load(a.rules)
    if a.autonomy:
        rules.autonomy.level = a.autonomy
    server = a.server or default_server()
    proxy = Proxy(rules, server, Journal(_journal_path(a.journal)), confirm=a.confirm)
    return proxy.run()


def cmd_init(a) -> int:
    target = Path(a.path) if a.path else home() / "rules.toml"
    if target.exists() and not a.force:
        print(f"{target} already exists (use --force to replace it)", file=sys.stderr)
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(STARTER, encoding="utf-8")
    print(f"Wrote {target}. Edit it, then run: tutela check")
    return 0


def cmd_check(a) -> int:
    print(Rules.load(a.rules).describe())
    return 0


def cmd_log(a) -> int:
    for e in tail(_journal_path(a.journal), a.n):
        where = f" on {e['page']}" if e.get("page") else ""
        reason = f"  ({e['reason']})" if e.get("reason") and e["decision"] not in ("allow",) else ""
        print(f"{e['seq']:>5}  {e['time']}  {e['decision']:<9} {e['tool']}{where}{reason}")
    return 0


def cmd_stop(a) -> int:
    path = write_stop()
    print(f"Autonomy taken back ({path}). Sessions that were running on their own ask again, "
          "and a `session` grant has to be given anew.")
    return 0


def cmd_verify(a) -> int:
    ok, message, _ = verify(_journal_path(a.journal))
    print(("OK  " if ok else "BROKEN  ") + message)
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    server = None
    if "--" in argv:
        i = argv.index("--")
        argv, server = argv[:i], argv[i + 1:] or None

    p = argparse.ArgumentParser(prog="tutela", description="An AI may use your browser, under guard.")
    p.add_argument("--version", action="version", version=f"tutela {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="guard the Chrome DevTools MCP server (default command after --)")
    r.add_argument("--rules", help="rules file (default: ./tutela.toml, then ~/.tutela/rules.toml)")
    r.add_argument("--journal", help="journal file (default: ~/.tutela/journal.jsonl)")
    r.add_argument("--confirm", choices=["auto", "elicit", "dialog", "deny"], default="auto",
                   help="how to ask a person (default: in the client if it can, else a window, else no)")
    r.add_argument("--autonomy", choices=["ask", "session", "free"],
                   help="override [autonomy] level in the rules: ask every time, ask once per session, or never ask")
    r.set_defaults(func=cmd_run)

    i = sub.add_parser("init", help="write a starter rules file")
    i.add_argument("path", nargs="?", help="where to write it (default: ~/.tutela/rules.toml)")
    i.add_argument("--force", action="store_true")
    i.set_defaults(func=cmd_init)

    c = sub.add_parser("check", help="print the rules in plain words")
    c.add_argument("--rules")
    c.set_defaults(func=cmd_check)

    l = sub.add_parser("log", help="latest journal entries")
    l.add_argument("--journal")
    l.add_argument("-n", type=int, default=20)
    l.set_defaults(func=cmd_log)

    s = sub.add_parser("stop", help="take autonomy back now: the AI asks again")
    s.set_defaults(func=cmd_stop)

    v = sub.add_parser("verify", help="check the journal's hash chain")
    v.add_argument("--journal")
    v.set_defaults(func=cmd_verify)

    a = p.parse_args(argv)
    a.server = server
    try:
        return a.func(a)
    except RulesError as exc:
        print(f"tutela: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
