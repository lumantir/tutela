# Live test

`python bench/live_chrome.py`, 7 December 2026, Windows 11, Chrome 158.0.8127.108, chrome-devtools-mcp 1.15.0,
connected with `--autoConnect` to a Chrome the author was using at the same time.

Rules used:

```toml
[sites]
allow = ["example.com", "wikipedia.org"]
deny  = ["github.com", "pypi.org", "iana.org"]
unknown = "ask"
```

The script is the MCP client. It answers Tutela's questions itself: yes when the question mentions `rfc-editor.org`,
no otherwise. It only touches and closes tabs it opened.

## What the agent saw

```
ok           987 ms  new_page {"url": "https://example.com/", "background": true}
ok            40 ms  take_snapshot {"pageId": 2}
REFUSED     1004 ms  click {"pageId": 2, "uid": "1_7", "includeSnapshot": true}
         Tutela: this action took the page to www.iana.org, a site the user has blocked. Its content was withheld, ...
         content withheld: True | page text leaked: False
REFUSED       13 ms  take_snapshot {"pageId": 2}
         Tutela refused this browser action: www.iana.org is on a blocked site. ...
ok           164 ms  navigate_page {"pageId": 2, "type": "back"}
REFUSED       22 ms  new_page {"url": "https://github.com/lumantir", "background": true}
         Tutela refused this browser action: github.com is on a blocked site. ...
ok          1136 ms  navigate_page {"pageId": 2, "url": "https://en.wikipedia.org/wiki/Tutelage"}
REFUSED        5 ms  evaluate_script {"pageId": 2, "function": "() => document.cookie"}
         Tutela: a person declined this browser action, or did not answer in time. ...
ok          1194 ms  new_page {"url": "https://www.rfc-editor.org/", "background": true}
ok            53 ms  close_page {"pageId": 3}
ok            58 ms  close_page {"pageId": 2}
```

The click on `example.com` was allowed: it is an allowed site. The link took the page to `iana.org`, which is blocked.
The browser's answer, including a snapshot of the new page, was not passed on.

## What the person was asked

```
• run JavaScript in the page: () => document.cookie          -> no
• open www.rfc-editor.org, which is not on your list         -> yes (not asked again for that site)
```

## The journal

```
    2  allow     new_page on example.com
    3  allow     take_snapshot on example.com
    4  allow     click on example.com
    5  withheld  click on www.iana.org  (the page ended up on www.iana.org, a blocked site; its content was not passed on)
    6  deny      take_snapshot on www.iana.org  (www.iana.org is on a blocked site)
    7  allow     navigate_page on www.iana.org
    8  deny      new_page on github.com  (github.com is on a blocked site)
    9  allow     navigate_page on en.wikipedia.org
   10  declined  evaluate_script on en.wikipedia.org  (needs a person)
   12  approved  new_page on www.rfc-editor.org  (needs a person)
   13  allow     close_page on www.rfc-editor.org
   14  allow     close_page on en.wikipedia.org
OK  14 entries, chain intact
```

## Timing

Refused calls: 5 to 22 ms. Calls that went through include one page-list round trip to the browser before, and one
after for actions that can move a page. The first call of a session waits for Chrome to accept the connection.

## What this run found

An earlier version passed the page list from the browser's answer to decide where a click had landed. The real
server's answer to a click carries no page list, only the new page's content, so that content got through. Tutela now
asks the browser where the page is after every action that can move it, and the fake server in `tests/` answers a
click the same way the real one does.

A later run, made while the Chrome connection was slow, showed a second gap: Tutela asked before clicking in a tab on a
site not on any list, but let that tab be navigated away without asking. Navigating a tab on an unlisted or `ask`
site now asks a person too (`tests/test_rules_guard.py`).
