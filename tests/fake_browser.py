"""A fake Chrome DevTools MCP server for tests. It answers like the real one ("## Pages" lists)
and writes every call it actually receives to a log file, so tests can prove what reached the
browser and what did not.

Usage: python fake_browser.py LOGFILE
"""

import json
import sys

LOG = sys.argv[1]
pages = {1: "https://github.com/lumantir"}
history = {1: []}
selected = 1
# Clicking these uids navigates the page, like a link would.
LINKS = {"link-bank": "https://mybank.example/login", "link-wiki": "https://en.wikipedia.org/wiki/Tutela"}

TOOLS = ["list_pages", "new_page", "navigate_page", "select_page", "click", "fill", "type_text",
         "take_snapshot", "evaluate_script", "upload_file", "take_screenshot"]


def listing():
    lines = ["## Pages"]
    for pid, url in sorted(pages.items()):
        lines.append(f"{pid}: Title of {url} ({url})" + (" [selected]" if pid == selected else ""))
    return "\n".join(lines)


def reply(mid, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": result}) + "\n")
    sys.stdout.flush()


def text(t):
    return {"content": [{"type": "text", "text": t}]}


for line in sys.stdin:
    if not line.strip():
        continue
    msg = json.loads(line)
    method, mid = msg.get("method"), msg.get("id")
    if method == "initialize":
        reply(mid, {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                    "serverInfo": {"name": "fake_browser", "version": "0"}})
    elif method == "tools/list":
        reply(mid, {"tools": [{"name": n, "inputSchema": {"type": "object"}} for n in TOOLS]})
    elif method == "tools/call":
        name = msg["params"]["name"]
        args = msg["params"].get("arguments") or {}
        if name != "list_pages" or not str(mid).startswith("tutela-"):
            with open(LOG, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"tool": name, "args": args}) + "\n")
        if name == "new_page":
            pid = max(pages) + 1
            pages[pid] = args["url"]
            selected = pid
        elif name == "navigate_page" and args.get("url"):
            history.setdefault(int(args["pageId"]), []).append(pages[int(args["pageId"])])
            pages[int(args["pageId"])] = args["url"]
        elif name == "navigate_page" and args.get("type") == "back" and history.get(int(args["pageId"])):
            pages[int(args["pageId"])] = history[int(args["pageId"])].pop()
        elif name == "click" and args.get("uid") in LINKS:
            history.setdefault(int(args["pageId"]), []).append(pages[int(args["pageId"])])
            pages[int(args["pageId"])] = LINKS[args["uid"]]
        body = f"{name} done"
        if args.get("includeSnapshot") and "mybank" in pages.get(int(args.get("pageId", selected)), ""):
            body += "\nSnapshot: Account balance 1,000,000"
        if name in ("click", "fill", "type_text"):
            # Like the real server: an input action answers without the list of pages.
            url = pages.get(int(args.get("pageId", selected)), "")
            reply(mid, text(f"Successfully did {name}\nPage navigated to {url}.\n{body}"))
        else:
            reply(mid, text(f"{body}\n{listing()}"))
    elif mid is not None:
        reply(mid, {})
