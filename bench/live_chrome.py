"""Live check against a real Chrome, through the real Chrome DevTools MCP server.

Run with Chrome open and remote debugging enabled (chrome://inspect/#remote-debugging):
    python bench/live_chrome.py

It acts as an MCP client that answers Tutela's questions by itself (yes for one site, no for a
script), opens a few public pages, tries a blocked one, and prints what happened and how long
each call took through Tutela. It closes the tabs it opened.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULES = """
[sites]
allow = ["example.com", "wikipedia.org"]
deny  = ["github.com", "pypi.org", "iana.org"]
unknown = "ask"
[confirm]
timeout = 30
"""
# Questions are answered by this script: yes when the question mentions rfc-editor.org, no otherwise.
APPROVE_IF = "rfc-editor.org"

tmp = Path(tempfile.mkdtemp(prefix="tutela-live-"))
(tmp / "rules.toml").write_text(RULES, encoding="utf-8")
journal = tmp / "journal.jsonl"
env = dict(os.environ, PYTHONPATH=str(ROOT))
p = subprocess.Popen([sys.executable, "-m", "tutela", "run", "--rules", str(tmp / "rules.toml"),
                      "--journal", str(journal), "--confirm", "elicit"],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=sys.stderr, env=env)
nid = 0
questions = []


def send(m):
    p.stdin.write((json.dumps(m) + "\n").encode())
    p.stdin.flush()


def call(method, params):
    global nid
    nid += 1
    mid = nid
    send({"jsonrpc": "2.0", "id": mid, "method": method, "params": params})
    while True:
        line = p.stdout.readline()
        if not line:
            raise SystemExit("tutela exited")
        m = json.loads(line)
        if m.get("method") == "elicitation/create":
            q = m["params"]["message"]
            questions.append(q)
            yes = APPROVE_IF in q
            send({"jsonrpc": "2.0", "id": m["id"], "result": {"action": "accept", "content": {"allow": yes}}})
            continue
        if m.get("id") == mid:
            return m


def tool(name, **args):
    t0 = time.perf_counter()
    r = call("tools/call", {"name": name, "arguments": args})["result"]
    ms = (time.perf_counter() - t0) * 1000
    text = r["content"][0]["text"] if r.get("content") else ""
    status = "REFUSED" if r.get("isError") and text.startswith("Tutela") else ("ERROR" if r.get("isError") else "ok")
    print(f"{status:8} {ms:7.0f} ms  {name} {json.dumps(args)[:90]}")
    if status != "ok":
        print("         " + text.splitlines()[0][:160])
    return r, text


def pages(text):
    return {int(a): u for a, u in re.findall(r"^(\d+): .* \((\S*)\)", text, re.M)}


call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {"elicitation": {}},
                    "clientInfo": {"name": "tutela-live", "version": "0"}})
send({"jsonrpc": "2.0", "method": "notifications/initialized"})

mine = []          # only tabs this script opened are ever closed


def open_tab(url):
    """Open a tab and return its id only if it is certainly the one just opened."""
    r, t = tool("list_pages")
    if r.get("isError"):
        raise SystemExit("could not list the open tabs; stopping without touching anything")
    before = pages(t)
    r, t = tool("new_page", url=url, background=True)
    new = [k for k, u in pages(t).items() if k not in before and k > max(before, default=0)]
    if len(new) != 1:
        raise SystemExit(f"could not tell which tab was opened ({new}); stopping")
    mine.append(new[0])
    return new[0]


try:
    ex = open_tab("https://example.com/")
    _, snap = tool("take_snapshot", pageId=ex)
    link = re.search(r"uid=(\S+) link", snap)
    if link:  # example.com links to iana.org, which these rules block
        _, t = tool("click", pageId=ex, uid=link.group(1), includeSnapshot=True)
        print("         content withheld:", "withheld" in t, "| page text leaked:", "Example Domains" in t)
        tool("take_snapshot", pageId=ex)                                     # still on the blocked site
        tool("navigate_page", pageId=ex, type="back")                        # leaving is allowed
    tool("new_page", url="https://github.com/lumantir", background=True)      # blocked site
    tool("navigate_page", pageId=ex, url="https://en.wikipedia.org/wiki/Tutelage")  # allowed
    tool("evaluate_script", pageId=ex, function="() => document.cookie")      # person says no
    open_tab("https://www.rfc-editor.org/")                                   # person says yes
finally:
    for k in sorted(set(mine), reverse=True):
        tool("close_page", pageId=k)
p.stdin.close()
p.wait(timeout=15)
print("\nquestions asked:", len(questions))
for q in questions:
    print("  -", " ".join(q.split())[:150])
print("\njournal:", journal)
subprocess.run([sys.executable, "-m", "tutela", "log", "--journal", str(journal)], env=env)
subprocess.run([sys.executable, "-m", "tutela", "verify", "--journal", str(journal)], env=env)
