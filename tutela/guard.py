"""The guard: one decision per browser action, made outside the model.

allow  -> the call goes to the browser
deny   -> the call never reaches the browser; the agent is told why
ask    -> a person sees exactly what will happen and says yes or no; silence means no
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .rules import ACT_TOOLS, FILE_ARGS, NAV_TOOLS, READ_TOOLS, Rules


@dataclass
class Decision:
    action: str                     # "allow" | "deny" | "ask"
    reason: str = ""
    questions: list[str] = field(default_factory=list)
    remember_hosts: list[str] = field(default_factory=list)  # approved once per session
    # A question that no blanket grant answers: Chrome's own pages, local files, a page Tutela
    # cannot identify (it could be a blocked site). Autonomy still asks about these.
    strict: bool = False

    @property
    def question(self) -> str:
        return "\n".join(self.questions)

    @property
    def labels(self) -> list[str]:
        """What was asked, without the words in it: the text after the first colon (code, URLs
        with query strings, file paths) is yours and is not kept in the journal."""
        return [re.split(r":\s", q, maxsplit=1)[0].strip() for q in self.questions]


class Guard:
    def __init__(self, rules: Rules):
        self.rules = rules
        self.approved_hosts: set[str] = set()   # unknown sites a person allowed in this session

    # -------------------------------------------------------------------------------------
    def decide(self, tool: str, args: dict, page_url: str | None) -> Decision:
        r = self.rules
        args = args if isinstance(args, dict) else {}

        if tool in r.deny_tools:
            return Decision("deny", f"the tool '{tool}' is not allowed by the rules")

        asks: list[str] = []
        remember: list[str] = []
        strict = False

        # 1. The page this call acts on.
        if "pageId" in args and tool != "list_pages":
            url = page_url or ""
            rule = r.site_rule(url) if page_url is not None else "unknown"
            where = _where(r, url) if page_url is not None else "a page Tutela cannot identify"
            if rule == "deny":
                # Leaving is always allowed: closing the page, or navigating it away (the
                # destination is still checked below). Anything else on it is refused.
                leaving = tool == "close_page" or (tool == "navigate_page" and args.get("type") != "reload"
                                                   and not args.get("initScript"))
                if not leaving:
                    return Decision("deny", f"{where} is on a blocked site")
            # Acting on a page includes navigating it away: a tab you were using is yours.
            acting = (tool in ACT_TOOLS or tool in r.ask_tools or tool == "navigate_page"
                      or tool not in READ_TOOLS | NAV_TOOLS)
            if acting and rule != "deny":
                if page_url is None or r.site_of(url)[0] == "other":
                    strict = True
                if rule == "ask":
                    asks.append(f"act on {where}: {_summary(tool, args)}")
                elif rule == "unknown":
                    host = r.site_of(url)[1] if page_url is not None else ""
                    if r.unknown == "deny":
                        return Decision("deny", f"{where} is not on the list of allowed sites")
                    if r.unknown == "ask" and (not host or host not in self.approved_hosts):
                        asks.append(f"act on {where}, which is not on your list: {_summary(tool, args)}")
                        if host:
                            remember.append(host)

        # 2. Where a navigation goes.
        dest = _destination(tool, args)
        if dest is not None:
            rule = r.site_rule(dest)
            where = _where(r, dest)
            kind, scheme = r.site_of(dest)
            if kind == "other" and scheme in ("javascript:", "data:", "vbscript:"):
                return Decision("deny", f"a {scheme} address runs code instead of opening a site")
            if kind == "other":
                # chrome://, file:// and the like: never on any list, always a person's call.
                asks.append(f"open {where}")
                strict = True
            elif rule == "deny":
                return Decision("deny", f"{where} is on a blocked site")
            elif rule == "ask":
                asks.append(f"open {where}")
            elif rule == "unknown":
                host = r.site_of(dest)[1]
                if r.unknown == "deny":
                    return Decision("deny", f"{where} is not on the list of allowed sites")
                if r.unknown == "ask" and host not in self.approved_hosts:
                    asks.append(f"open {where}, which is not on your list")
                    remember.append(host)
        if tool == "navigate_page" and args.get("initScript"):
            asks.append("inject a script into every page it opens:\n" + _clip(str(args["initScript"]), 400))

        # 3. Tools that always need a person.
        if tool in r.ask_tools:
            asks.append(f"{_verb(tool)}: {_summary(tool, args)}")

        # 4. Writing files to your disk.
        if r.ask_on_file_write:
            paths = [str(args[k]) for k in FILE_ARGS if args.get(k)]
            if paths:
                asks.append("write to your disk: " + ", ".join(paths))

        if asks:
            seen, unique = set(), []
            for a in asks:
                if a not in seen:
                    seen.add(a)
                    unique.append(a)
            return Decision("ask", "needs a person", unique, [h for h in remember if h], strict)
        return Decision("allow")

    def approved(self, decision: Decision) -> None:
        self.approved_hosts.update(decision.remember_hosts)


# ---- helpers ----------------------------------------------------------------------------

def _destination(tool: str, args: dict) -> str | None:
    if tool == "new_page":
        return str(args.get("url") or "")
    if tool == "navigate_page":
        kind = args.get("type") or ("url" if args.get("url") else None)
        if kind == "url":
            return str(args.get("url") or "")
    return None


def _where(rules: Rules, url: str) -> str:
    kind, host = rules.site_of(url)
    if kind == "blank":
        return "a blank page"
    if kind == "web":
        return host
    return _clip(url, 80) if url else "an unknown page"


_VERBS = {
    "evaluate_script": "run JavaScript in the page",
    "set_logpoints": "add code that runs in the page",
    "upload_file": "send files from your disk to the page",
    "emulate": "change how the browser presents itself",
    "take_heapsnapshot": "save a memory snapshot of the page",
    "screencast_start": "start recording the screen",
}


def _verb(tool: str) -> str:
    return _VERBS.get(tool, f"use '{tool}'")


def _summary(tool: str, args: dict) -> str:
    shown = {k: v for k, v in args.items() if k not in ("pageId", "includeSnapshot")}
    if tool == "evaluate_script" and "function" in shown:
        return "\n" + _clip(str(shown["function"]), 600)
    if not shown:
        return tool
    return f"{tool} " + _clip(json.dumps(shown, ensure_ascii=False), 400)


def _clip(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"
