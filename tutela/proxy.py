"""The proxy: sits between an MCP client (Claude, Cursor, Codex, DeepSeek Harness...) and the
Chrome DevTools MCP server, over standard input and output. It changes neither of them.

Every tools/call is checked by the guard before it reaches the browser. Before a call that acts
on a page, Tutela asks the browser itself which site that page is on, so a click cannot land
on a blocked site just because the agent forgot where it was.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import threading

from . import ask
from .autonomy import Autonomy, grant_question
from .guard import Decision, Guard, _destination
from .journal import Journal
from .rules import READ_TOOLS, Rules

PAGE_LINE = re.compile(r"^(\d+): (.*) \((\S*)\)(?: \[selected\])?\s*$")
INTERNAL_TIMEOUT = 30.0


def default_server() -> list[str]:
    npx = shutil.which("npx") or "npx"
    return [npx, "-y", "chrome-devtools-mcp@latest", "--autoConnect", "--no-usage-statistics"]


def selected_page(result: dict) -> int | None:
    for block in (result or {}).get("content", []) or []:
        text = block.get("text") if isinstance(block, dict) else None
        if text and "## Pages" in text:
            for line in text.split("## Pages", 1)[1].splitlines():
                m = PAGE_LINE.match(line.strip())
                if m and line.rstrip().endswith("[selected]"):
                    return int(m.group(1))
    return None


def parse_pages(result: dict) -> dict[int, str]:
    pages: dict[int, str] = {}
    for block in (result or {}).get("content", []) or []:
        text = block.get("text") if isinstance(block, dict) else None
        if not text or "## Pages" not in text:
            continue
        section = text.split("## Pages", 1)[1]
        for line in section.splitlines():
            line = line.strip()
            if line.startswith("## "):
                break
            m = PAGE_LINE.match(line)
            if m:
                pages[int(m.group(1))] = m.group(3)
    return pages


def _may_move(tool: str, page_id) -> bool:
    """Calls after which a page may be somewhere else: anything that is not a pure read."""
    return tool not in READ_TOOLS and tool != "close_page"


class Proxy:
    def __init__(self, rules: Rules, server_cmd: list[str], journal: Journal,
                 confirm: str = "auto", log=None):
        self.rules = rules
        self.guard = Guard(rules)
        self.autonomy = Autonomy(rules.autonomy)
        self.server_cmd = server_cmd
        self.journal = journal
        self.confirm_mode = confirm
        self.log = log or (lambda msg: print(f"[tutela] {msg}", file=sys.stderr, flush=True))

        self.client_can_elicit = False
        self.pages: dict[int, str] = {}
        self._ids = itertools.count(1)
        self._waiters: dict[str, tuple[threading.Event, dict]] = {}
        self._client_methods: dict = {}          # client request id -> method, for responses we rewrite
        self._forwarded: dict = {}               # client request id -> (tool, pageId) of calls sent to the browser
        self._out_lock = threading.Lock()
        self._in_lock = threading.Lock()
        self._ask_lock = threading.Lock()        # one question on screen at a time
        self.child: subprocess.Popen | None = None
        self._client_out = sys.stdout.buffer
        self._client_in = sys.stdin.buffer

    # ---- plumbing -----------------------------------------------------------------------
    def _to_client(self, msg) -> None:
        data = (json.dumps(msg, ensure_ascii=False) if not isinstance(msg, (bytes, str)) else msg)
        if isinstance(data, str):
            data = data.encode("utf-8")
        with self._out_lock:
            self._client_out.write(data.rstrip(b"\r\n") + b"\n")
            self._client_out.flush()

    def _to_server(self, msg) -> None:
        data = (json.dumps(msg, ensure_ascii=False) if not isinstance(msg, (bytes, str)) else msg)
        if isinstance(data, str):
            data = data.encode("utf-8")
        with self._in_lock:
            assert self.child and self.child.stdin
            self.child.stdin.write(data.rstrip(b"\r\n") + b"\n")
            self.child.stdin.flush()

    def _request(self, send, method: str, params: dict, timeout: float) -> dict | None:
        rid = f"tutela-{next(self._ids)}"
        ev, box = threading.Event(), {}
        self._waiters[rid] = (ev, box)
        try:
            send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
            if not ev.wait(timeout):
                return None
            return box.get("msg")
        finally:
            self._waiters.pop(rid, None)

    def _resolve(self, msg: dict) -> bool:
        rid = msg.get("id")
        if isinstance(rid, str) and rid in self._waiters and "method" not in msg:
            ev, box = self._waiters[rid]
            box["msg"] = msg
            ev.set()
            return True
        return False

    # ---- main loop ----------------------------------------------------------------------
    def run(self) -> int:
        env = dict(os.environ)
        env.setdefault("CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS", "1")
        self.child = subprocess.Popen(self.server_cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=None, env=env)
        threading.Thread(target=self._server_loop, daemon=True).start()
        self.log(f"guarding {' '.join(self.server_cmd)} with {self.rules.source}; journal {self.journal.path}")
        if self.autonomy.level != "ask":
            self.log(f"autonomy: {self.autonomy.level} ("
                     + ("no questions" if self.autonomy.level == "free" else "one question, then on its own")
                     + "); blocked sites stay blocked; `tutela stop` takes it back")
        try:
            for raw in self._client_in:
                if not raw.strip():
                    continue
                self._from_client(raw)
        finally:
            try:
                self.child.stdin.close()
            except Exception:
                pass
            try:
                self.child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.child.kill()
        return self.child.returncode or 0

    def _from_client(self, raw: bytes) -> None:
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            self._to_server(raw)
            return
        if not isinstance(msg, dict):
            self._to_server(raw)
            return
        if self._resolve(msg):
            return
        method = msg.get("method")
        if method == "initialize":
            caps = (msg.get("params") or {}).get("capabilities") or {}
            self.client_can_elicit = "elicitation" in caps
        if method == "tools/list" and "id" in msg:
            self._client_methods[json.dumps(msg["id"])] = "tools/list"
        if method == "tools/call" and "id" in msg:
            threading.Thread(target=self._handle_call, args=(msg,), daemon=True).start()
            return
        self._to_server(raw)

    def _server_loop(self) -> None:
        assert self.child and self.child.stdout
        for raw in self.child.stdout:
            if not raw.strip():
                continue
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                self._to_client(raw)
                continue
            if isinstance(msg, dict):
                if self._resolve(msg):
                    continue
                key = json.dumps(msg.get("id")) if "id" in msg and "method" not in msg else None
                if key and self._client_methods.pop(key, None) == "tools/list":
                    msg = self._filter_tools(msg)
                    self._to_client(msg)
                    continue
                if key and key in self._forwarded:
                    tool, page_id = self._forwarded.pop(key)
                    if _may_move(tool, page_id):
                        # Ask the browser where the page ended up before passing anything on. This
                        # runs off the reading thread, which must stay free to receive that answer.
                        threading.Thread(target=self._after_call, args=(msg, raw, tool, page_id),
                                         daemon=True).start()
                        continue
                if "result" in msg:
                    self._learn_pages(msg.get("result"))
            self._to_client(raw)
        self.log("browser server exited")
        os._exit(self.child.wait() if self.child else 0)

    # ---- tools ---------------------------------------------------------------------------
    def _filter_tools(self, msg: dict) -> dict:
        tools = ((msg.get("result") or {}).get("tools")) or []
        if self.rules.deny_tools:
            msg["result"]["tools"] = [t for t in tools if t.get("name") not in self.rules.deny_tools]
        return msg

    def _learn_pages(self, result) -> None:
        pages = parse_pages(result) if isinstance(result, dict) else {}
        if pages:
            self.pages = pages

    def _after_call(self, msg: dict, raw: bytes, tool: str, page_id) -> None:
        try:
            msg, changed = self._withhold(msg, tool, page_id)
        except Exception as exc:  # if Tutela cannot tell where the page is, it does not pass content on
            changed = True
            msg["result"] = {"isError": True, "content": [{"type": "text", "text":
                             f"Tutela could not confirm which site the page is on ({exc}); the result was withheld."}]}
        self._to_client(msg if changed else raw)

    def _withhold(self, msg: dict, tool: str, page_id) -> tuple[dict, bool]:
        """If an allowed action left a page on a blocked site (a link, a redirect, going back),
        the browser's answer may already carry that page's content. It is not passed on.
        The browser itself is asked where the page is now: its answer to a click does not say."""
        result = msg.get("result")
        if not isinstance(result, dict):
            return msg, False
        selected = selected_page(result)
        reply = self._request(self._to_server, "tools/call", {"name": "list_pages", "arguments": {}},
                              INTERNAL_TIMEOUT)
        if not reply or "result" not in reply:
            raise RuntimeError("the browser did not list its pages")
        pages = parse_pages(reply["result"]) or parse_pages(result)
        if pages:
            self.pages = pages
        try:
            target = int(page_id) if page_id is not None else (selected or selected_page(reply["result"]))
        except (TypeError, ValueError):
            target = selected_page(reply["result"])
        url = pages.get(target) if target is not None else None
        if not url or self.rules.site_rule(url) != "deny":
            return msg, False
        host = self.rules.site_of(url)[1]
        self.journal.write(tool=tool, page=host, decision="withheld",
                           reason=f"the page ended up on {host}, a blocked site; its content was not passed on")
        self.log(f"withheld: {tool} landed on {host}")
        msg["result"] = {"isError": True, "content": [{"type": "text", "text": (
            f"Tutela: this action took the page to {host}, a site the user has blocked. "
            "Its content was withheld, and Tutela will refuse any further action on that page. "
            "Go back or close the page, and tell the user.")}]}
        return msg, True

    def _refresh_pages(self) -> None:
        reply = self._request(self._to_server, "tools/call", {"name": "list_pages", "arguments": {}}, INTERNAL_TIMEOUT)
        if reply and "result" in reply:
            pages = parse_pages(reply["result"])
            if pages:
                self.pages = pages

    def _handle_call(self, msg: dict) -> None:
        params = msg.get("params") or {}
        tool = str(params.get("name", ""))
        args = params.get("arguments") or {}
        page_url = None
        page_id = args.get("pageId") if isinstance(args, dict) else None
        try:
            if page_id is not None:
                self._refresh_pages()
                try:
                    page_url = self.pages.get(int(page_id))
                except (TypeError, ValueError):
                    page_url = None
            decision = self.guard.decide(tool, args, page_url)
            outcome, how = decision.action, ""
            if decision.action == "ask":
                ok, how = self._resolve_ask(tool, decision)
                if ok:
                    self.guard.approved(decision)
                outcome = ("granted" if how.startswith("autonomy") else "approved") if ok else "declined"
        except Exception as exc:  # the guard failing must never let a call through
            decision, outcome, how = Decision("deny", f"Tutela error: {exc}"), "deny", ""
        host = self.rules.site_of(page_url)[1] if page_url else None
        dest = _destination(tool, args) if isinstance(args, dict) else None
        if dest:
            host = self.rules.site_of(dest)[1] or dest
        self.journal.write(tool=tool, args=args, page=host or page_url, decision=outcome,
                           reason=decision.reason or None, asked=decision.labels or None, how=how or None)
        if outcome in ("allow", "approved", "granted"):
            self._forwarded[json.dumps(msg["id"])] = (tool, page_id)
            self._to_server(msg)
            return
        if outcome == "declined":
            text = ("Tutela: a person declined this browser action, or did not answer in time. "
                    "Do not try another way to do the same thing; ask the user what they want instead.")
        else:
            text = (f"Tutela refused this browser action: {decision.reason}. "
                    "This is a rule set by the user, outside the model. Do not try to work around it; "
                    "tell the user what you wanted to do and why.")
        self.log(f"{outcome}: {tool} ({decision.reason or how})")
        self._to_client({"jsonrpc": "2.0", "id": msg["id"],
                         "result": {"content": [{"type": "text", "text": text}], "isError": True}})

    # ---- asking a person -----------------------------------------------------------------
    def _resolve_ask(self, tool: str, decision: Decision) -> tuple[bool, str]:
        """A question came up. Autonomy may answer it; otherwise a person does.

        Blocked sites never get here (the guard refuses them), and `strict` questions (Chrome's own
        pages, local files, a page Tutela cannot identify) are never answered by a grant."""
        a = self.autonomy
        if not a.covers(tool, decision.strict):
            return self._confirm(decision)
        if a.active():
            return True, "autonomy: " + a.level
        if a.needs_grant():
            with self._ask_lock:                       # one broad question at a time, even with parallel calls
                if a.active():
                    return True, "autonomy: session grant"
                if a.declined:
                    pass                               # someone said no while this call waited: ask as usual
                else:
                    ok, how = self._prompt(
                        grant_question(a.rules, self.rules.deny),
                        heading="Let the AI work on its own?", allow_label="Yes, until the end",
                        title="")
                    self.journal.write(tool="(autonomy)", decision="approved" if ok else "declined",
                                       reason=("session grant" + (f", {a.rules.minutes} min" if a.rules.minutes else "")
                                               if ok else "session grant declined; every action asks again"),
                                       how=how)
                    if ok:
                        a.grant()
                        self.log("autonomy: the person granted this session")
                        return True, "autonomy: session grant"
                    a.decline()
                    return False, how
        return self._confirm(decision)

    def _confirm(self, decision: Decision) -> tuple[bool, str]:
        question = "\n".join(f"• {q}" for q in decision.questions)
        with self._ask_lock:
            return self._prompt(question, heading=None, allow_label=None,
                                title=f"an AI agent wants to\n{question}\n\nAllow this once?")

    def _prompt(self, body: str, heading: str | None, allow_label: str | None, title: str) -> tuple[bool, str]:
        """Ask a person. Caller holds the ask lock. `body` is for the window, `title` for the client."""
        mode = self.confirm_mode
        if mode == "deny":
            return False, "confirm=deny"
        if mode in ("auto", "elicit") and self.client_can_elicit:
            message = f"Tutela: {title}" if heading is None else f"Tutela: {body}"
            reply = self._request(self._to_client, "elicitation/create", {
                "message": message,
                "requestedSchema": {"type": "object",
                                    "properties": {"allow": {"type": "boolean",
                                                             "title": allow_label or "Allow this once",
                                                             "default": False}},
                                    "required": ["allow"]},
            }, self.rules.timeout)
            if reply and "result" in reply:
                res = reply["result"] or {}
                content = res.get("content")
                ok = res.get("action") == "accept" and (content is None or bool(content.get("allow")))
                return ok, "client: " + ("allowed" if ok else str(res.get("action", "declined")))
            if reply is None:
                return False, "client: no answer"
            if mode == "elicit":
                return False, "client could not ask"
        if mode in ("auto", "dialog") and ask.dialog_available():
            return ask.ask_dialog(body, self.rules.timeout, heading, allow_label)
        return False, "no way to ask a person"
