<h1 align="center">Tutela</h1>
<p align="center"><b>An AI may use your browser. Under guard.</b><br>Your rules between an AI agent and your Chrome, by Lumantir.</p>
<p align="center"><a href="README.pt.md">Leia em português</a> · <a href="MANIFESTO.md">Manifesto</a> · <a href="bench/results.md">Live test</a></p>

---

Letting an AI agent use your browser means letting it use everything you are logged into: your e-mail, your bank,
your company's systems. Tutela makes you write down where it may go, and checks it on every click.

It sits between any MCP client (Claude Code, Claude Desktop, Cursor, Codex, DeepSeek Harness, your own agent) and
Google's [Chrome DevTools MCP server](https://github.com/ChromeDevTools/chrome-devtools-mcp), which drives your real
Chrome. It changes neither. Blocked sites are never opened, read or touched. Sites where actions matter wait for your
yes. Running code in a page or sending files from your disk always asks first. Every action lands in a hash-chained
journal. No answer means no.

It runs on your machine as one small Python process, with no dependencies on Python 3.11+. Nothing is sent anywhere.

```
pip install tutela
tutela init        # writes ~/.tutela/rules.toml
tutela check       # your rules, in plain words
```

## Rules in a dozen lines

```toml
[sites]
allow = ["github.com", "wikipedia.org"]          # use freely
deny  = ["mybank.com", "mail.google.com"]        # never open, read or touch
ask   = ["linkedin.com"]                         # every click, typing or submit waits for your yes
unknown = "ask"                                  # any other site: ask the first time ("allow" | "deny")

[tools]
ask  = ["evaluate_script", "upload_file", "set_logpoints", "emulate", "take_heapsnapshot", "screencast_start"]
deny = []                                        # tools the agent will not even see
ask_on_file_write = true                         # screenshots or traces saved to your disk ask first

[confirm]
timeout = 120                                    # seconds; silence means no
```

A domain covers its subdomains. Look-alikes do not pass: `evilgithub.com`, `github.com.evil.io` and
`https://github.com@evil.io/` are not `github.com`. `javascript:` and `data:` addresses are refused, and `chrome://`
or `file://` pages always ask.

## Connect it

Turn on remote debugging once in Chrome 144 or newer: open `chrome://inspect/#remote-debugging`. Node.js must be
installed: Tutela starts `npx chrome-devtools-mcp@latest --autoConnect` for you, with usage statistics and update
checks turned off.

| Client | How |
|---|---|
| Claude Code | `claude mcp add browser -- tutela run` |
| Claude Desktop | [`examples/claude_desktop_config.json`](examples/claude_desktop_config.json) |
| Cursor | [`examples/cursor-mcp.json`](examples/cursor-mcp.json) in `~/.cursor/mcp.json` |
| Codex | [`examples/codex-config.toml`](examples/codex-config.toml) in `~/.codex/config.toml` |
| DeepSeek Harness | **Plugins** > **Add plugin** > the folder [`integrations/deepseek-harness`](integrations/deepseek-harness) |
| Anything else | command `tutela`, arguments `run` |

To guard a different command, put it after `--`: `tutela run -- npx -y chrome-devtools-mcp@latest --browserUrl=http://127.0.0.1:9222`.

## What it does

| | What Tutela does |
|---|---|
| **Where** | Before every call that touches a page, it asks the browser which site that page is on. Blocked sites are refused, including reading them. |
| **Where it lands** | After every action that can move a page (a click, a key, a navigation), it checks again. If the page ended up on a blocked site, the browser's answer is withheld and the agent is told to leave. |
| **What needs a person** | Sites in `ask`, sites not on any list, running code, sending files and writing to disk show exactly what will happen and wait. |
| **How it asks** | Inside your AI client if it supports MCP elicitation; otherwise a small window on your screen; otherwise the answer is no. |
| **What remains** | `~/.tutela/journal.jsonl`: one line per action, each carrying the hash of the line before (`tutela log`, `tutela verify`). What the agent typed is stored as a fingerprint, never as text. |

The agent is told why it was stopped, and told not to work around it. The rule lives outside the model, so no web
page can argue with it.

## Let it work on its own

Asking every time gets tiring. `[autonomy]` in the rules lets you say yes **once**:

```toml
[autonomy]
level = "session"      # "ask" (default) · "session": one yes, then it works on its own · "free": no questions
minutes = 0            # end a session grant after this many minutes (0 = when the session ends)
keep_asking = []       # tools that keep asking even then, e.g. ["upload_file"]
internal_pages = false # chrome:// and file:// pages keep asking unless this is true
```

Or per launch, without touching the file: `tutela run --autonomy session`.

With `session`, the first time something needs you, Tutela asks **one** broad question: what the AI may do on its own,
what is still blocked, what still asks. If you say yes, it stops asking until the session ends. If you say no, it goes
back to asking about each action. With `free` there is no question at all. Either way:

- **Blocked sites stay blocked.** They are refused, never asked about. A click that lands on one still has its
  content withheld.
- **Chrome's own pages and local files still ask** (`chrome://settings/passwords`, `file:///...`), and so does a page
  Tutela cannot identify, because it could be a blocked site. Turn the first on with `internal_pages = true`.
- **Everything goes to the journal**, as `granted`, so you can see afterwards what it did on its own.
- **`tutela stop` takes it back at once.** The AI asks again, and a `session` grant has to be given anew.

The question says plainly when **no site is blocked**: a session grant then reaches anything you are logged into,
such as your bank and e-mail. Put those in `sites.deny` before you say yes.

## The live test

[`bench/live_chrome.py`](bench/live_chrome.py) drives a real Chrome through the real Chrome DevTools MCP server, with
Tutela in between, and answers Tutela's questions itself. First run, on Windows, Chrome 158:

| Action | Rule | Result |
|---|---|---|
| Open `example.com` | allowed | opened |
| Click its link to `iana.org`, with a snapshot of the new page | `iana.org` blocked | page content **withheld**, agent told to leave |
| Read the page now on `iana.org` | blocked | **refused** |
| Go back | leaving is allowed | done |
| Open `github.com/lumantir` | blocked | **refused**, never reached the browser |
| Run `document.cookie` in a page | always asks | person said no: **refused** |
| Open `rfc-editor.org` | not on any list | person said yes: opened, and not asked again for that site |
| `tutela verify` | | 14 entries, chain intact |

Refused calls answer in under 25 ms. Calls that go through cost one extra page-list round trip to the browser before
and after, a few tens of milliseconds. Full output: [`bench/results.md`](bench/results.md).

Tests without a browser (67, a fake server that answers like the real one): `python -m unittest discover -s tests`.

## What it does not do

- **It decides where, not what.** On an allowed site, a harmful click is allowed. Put the sites where actions matter
  (mail, social networks, shops, admin panels) in `ask`, and the ones that must stay private in `deny`.
- **It does not judge what a page says.** A page can still mislead the agent inside the sites you allowed.
- **It cannot un-load a page.** A click, a redirect or going back can land on a blocked site. The page loads in your
  browser before Tutela sees it: Tutela withholds what came back and refuses everything else there, but anything the
  page itself did on load already happened.
- **Reading is allowed on sites not on any list.** Only `deny` keeps a page from being read.
- **It reads the page list printed by the Chrome DevTools MCP server.** If that format changes, pages become
  unidentified and every action on them asks a person: it fails toward asking, not toward allowing.
- **It has been tested with the Chrome DevTools MCP server only,** over standard input and output.
- **The journal reveals tampering but does not prevent a full rewrite.** Copy the head (`tutela verify`) somewhere
  else now and then.
- **Asking needs a way to ask.** With no elicitation in the client and no desktop for the window, every question is
  answered no.
- **In autonomy, a harmful action on an allowed site is allowed.** A grant answers questions; it does not judge
  what the AI does with the sites you left open. It is the right mode for sites you trust and a narrow `deny` list,
  not for a browser where everything is open and everything is logged in.

## Commands

```
tutela run [--rules FILE] [--journal FILE] [--confirm auto|elicit|dialog|deny] [--autonomy ask|session|free] [-- <server command>]
tutela init [PATH] [--force]     # starter rules
tutela check [--rules FILE]      # the rules, in words
tutela log [-n 20]               # latest journal entries
tutela verify                    # check the hash chain
tutela stop                      # take autonomy back now: the AI asks again
```

Rules are read from `--rules`, then `./tutela.toml`, then `~/.tutela/rules.toml` (change the folder with
`TUTELA_HOME`), then built-in defaults: no allowed or blocked sites, every new site asks.

## Credits

Tutela guards Google's [Chrome DevTools MCP server](https://github.com/ChromeDevTools/chrome-devtools-mcp)
(Apache-2.0), which it starts with `npx` and does not bundle.

## Support

Tutela is open and runs on your own machine; nothing about it depends on a Lumantir server. If it is useful to you,
you can support the work at https://lumantir.com/en/donate/

## License

MIT. See [LICENSE](LICENSE).

---

<p align="center">
<a href="https://lumantir.com">lumantir.com</a> · <a href="https://github.com/lumantir">github.com/lumantir</a> · <a href="mailto:contact@lumantir.com">contact@lumantir.com</a>
</p>
