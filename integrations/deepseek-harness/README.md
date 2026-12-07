# Tutela for DeepSeek Harness

1. `pip install tutela`, then `tutela init` and edit `~/.tutela/rules.toml`.
2. In Chrome (144+), open `chrome://inspect/#remote-debugging` and enable remote debugging.
3. In DeepSeek Harness: **Plugins** > **Add plugin**, and choose this folder.

The agent gets the browser tools as `mcp__chrome__*`, always through Tutela.