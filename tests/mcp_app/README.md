# The app of `qa mcp`, in a real MCP Apps host

The app of `qa mcp` is the view hosts (Claude, Claude Desktop, VS Code, Open WebUI...) show next to the answers of `compare`,
`metric_history`, `look_at_output` and `compare_files`: built from `webapp/src/mcp-app/` (`cd webapp && npm run build:mcp-app`). It talks
to the host with JSON-RPC over postMessage, without an SDK. This check runs it in a page that uses the official host
bridge (`AppBridge` from `@modelcontextprotocol/ext-apps`), with the tools of `qa mcp` against the fake server of the
Python tests, and fails when the protocol breaks (e.g. a field the host's schema requires): the handshake, sizing,
links, questions to the chat, tool calls, fullscreen, what the app tells the model the person looks at, and that
HTML in results never runs. The host applies the specification's Content-Security-Policy to the app's frame, opened
to what the app's resource declares: the image viewer streams from the fake image server with the token for images,
and falls back to the images sent when the host or the server refuses. `package.json` pins the bridge's version that Open WebUI uses (2.0.4 in its 0.13
releases): bump it with theirs.

```bash
uv sync --extra dev --extra mcp          # at the root
(cd webapp && npm ci && npm run build:mcp-app && npx playwright install chromium)   # the app, and the browser
cd tests/mcp_app
npm install && npm run build
../../.venv/bin/python harness.py 5199 &  # the host, the app and the tools
npm run check                            # Playwright (the web app's); screenshots in screenshots/
```
CI runs it in the `webapp` job, after the web app's build. The app's own views are also tested without a host:
`cd webapp && npm test -- mcp-app`.

To see files of yours in the app: `MCP_APP_FILES=<folder>` for `harness.py`, then
http://127.0.0.1:5199/host.html?tool=compare_files&args={"new":"after.png","reference":"before.png"}
