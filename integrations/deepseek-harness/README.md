# Tutela for DeepSeek Harness

1. `pip install tutela`, then `tutela init` and edit `~/.tutela/rules.toml`.
2. In Chrome (144+), open `chrome://inspect/#remote-debugging` and enable remote debugging.
3. In DeepSeek Harness: **Plugins** > **Add plugin**, and choose this folder.

The agent gets the browser tools as `mcp__chrome__*`, always through Tutela.

## Stop being asked every time

Say yes once for the whole session: in `cordis.patch.yml` change `args: ['run']` to `args: ['run', '--autonomy', 'session']`
(or set `level = "session"` under `[autonomy]` in `~/.tutela/rules.toml`). Blocked sites stay blocked, and `tutela stop`
takes it back at once. Put your bank and e-mail in `sites.deny` first.
