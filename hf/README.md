---
title: MatrixLab Sandbox
emoji: 🧪
colorFrom: blue
colorTo: purple
sdk: docker
app_port: 7860
license: apache-2.0
short_description: MatrixLab HF backend for AI repo testing and debugging
---

# MatrixLab HF Backend (Space)

This Hugging Face Space is a **microservice frontend** for MatrixLab.

The Space home page (`/`) is the **Matrix CLI Console** — and **only** the
console. Because this runs inside a real Hugging Face Space, HF already renders
the page chrome (owner/repo, App·Files·Community tabs, the **Running** badge,
Settings/Restart), so MatrixLab does **not** duplicate that navigation or the
running/online status. The app is one console, one status pill, one input. The
legacy ZIP-verification UI moved to **`/verify`**.

Trialing a server is a first-class command rather than a separate toggle:
`matrix mcp test [name]` (or the **Test in sandbox** chip) starts a real
ephemeral `/mcp/*` session, streams the lifecycle, and prints a verdict.

It supports these modes:
1. **MatrixLab Space UI** (`/`) — Matrix CLI Console + one-click sandbox testing.
2. **Upload ZIP** (`/verify`) for static verification (syntax/security/basic tests).
3. **Remote GitHub execution** through MatrixLab Runner using environment bootstrap + cached task runs.

## Matrix CLI Console & the embeddable sandbox button

The page lives under `app/static/space/`:

- `index.html` — loads React (CDN) + the components below.
- `hf-theme.css`, `fx.jsx` (digital rain / typewriter), `data.jsx` (catalog + CLI engine).
- `hf-console.jsx` — the Matrix CLI Console (the whole in-Space UI).
- `hf-space.jsx` — a thin shell that renders **only** the console (no duplicated
  HF chrome).
- **`sandbox.jsx`** — the reusable sandbox client (`window.MatrixLabSandbox`) plus
  **`<SandboxButton>`** / `mountSandboxButton`.

Inside the Space there is **no separate "enable sandbox" toggle** — `matrix mcp
test` runs the real flow directly (the Space *is* the sandbox server). The
`<SandboxButton>` / `mountSandboxButton` export is still shipped so **matrixhub.io**
can embed a one-click toggle elsewhere (see "Embedding the button" below).

### Embedding the button in matrixhub.io (later)

`sandbox.jsx` is intentionally self-contained so the marketplace can drop the
button in with one call. It exposes `window.MatrixLabSandbox` (a framework-agnostic
client) and `window.mountSandboxButton`:

```html
<div id="sbx"></div>
<script src="https://unpkg.com/react@18/umd/react.production.min.js"></script>
<script src="https://unpkg.com/react-dom@18/umd/react-dom.production.min.js"></script>
<script src="https://ruslanmv-matrixlab.hf.space/static/space/sandbox.jsx"></script>
<script>
  // Point at the Space (or your own proxy) and embed the toggle.
  MatrixLabSandbox.configure({ baseUrl: "https://ruslanmv-matrixlab.hf.space" });
  mountSandboxButton(document.getElementById("sbx"), {
    onChange: (on) => console.log("sandbox enabled:", on),
  });
</script>
```

Programmatic use (no button):

```js
MatrixLabSandbox.configure({ baseUrl: "https://ruslanmv-matrixlab.hf.space" });
await MatrixLabSandbox.run(
  { entity_id: "mcp_server:filesystem",
    start_command: "npx -y @modelcontextprotocol/server-filesystem /tmp" },
  (ev) => console.log(ev.step, ev.status, ev.message)  // { step, status, message, data }
);
```

Notes for cross-origin (matrixhub.io) embedding:
- Questions in plain English go to `POST /api/ask` (`app/ask.py`). It looks in the live catalog, gives the entries it
  finds to [Matrix AI](https://huggingface.co/spaces/ruslanmv/matrix-ai), and lists only entries the answer names. At
  most 6 questions a minute for each visitor and 30 for everybody. Matrix AI stores questions and answers to improve
  them, and the console says so.
- The console's `matrix` commands run in the real CLI through `POST /api/cli` (`app/cli_session.py`). Only listed
  commands and approved servers are accepted. To approve another server, add it to `APPROVED` there: its publisher must
  host it, it must need no account, and its tools must only read.
- Without the key, visitors can only start the reference servers in `app/plan.py` and list their
  tools. Own commands, tool calls, `/repo/run` and running an upload's tests need the key.
- The Space enforces its own `MATRIX_LAB_KEY` server-side. For browser
  embedding, prefer a **MatrixHub backend proxy** (set `baseUrl` to the proxy) so
  no token is exposed; or supply `getToken: async () => "<short-lived>"`.
- Enable CORS on the proxy/Space for the marketplace origin.

## Production Goal

Use this Space as a backend entrypoint for testing and debugging AI/code repos, including:
- `https://github.com/ruslanmv/gitpilot`
- `https://github.com/ruslanmv/agent-generator`
- `https://github.com/ruslanmv/RepoGuardian`

Each run gets its own temporary folder and a clean environment. Runs share one container, so never run hostile code here.

## Environment Variables

Set these in HF Space settings:

One setting decides what a caller may do: the secret `MATRIX_LAB_KEY` (24 random characters or more).

| Caller | Gets |
|---|---|
| Without the key | The free demo on matrixhub.io: the console with its guardrails |
| With the key (`Authorization: Bearer <key>`) | The full sandbox: a shell, repository and patch tests, and any MCP server |

If the secret isn't set, everybody gets the demo. Matrix OS uses the same secret, with the same name, for its Terminal.

`start.py` keeps only the key's SHA-256, so a program in the sandbox can't read the key. Never add other secrets.

## API

### Health
```bash
GET /health
```

### Test a repository, or a patch before using it
```bash
curl -X POST https://ruslanmv-matrixlab.hf.space/repo/run \
  -H "Authorization: Bearer $MATRIX_LAB_KEY" -H "Content-Type: application/json" \
  -d '{"repo_url": "https://github.com/agent-matrix/matrix-cli", "branch": "master", "profile": "python-repair"}'
```
- Profiles: `python-repair`, `node-repair`, `ci-repair`, `docs-repair`. Or send your own `commands`.
- `POST /repo/validate-patch` is the same with a `patch` (unified diff). If it doesn't apply, nothing runs.
- `status` is `passed`, `failed` or `error`. `error` means the run could not take place.
- A real shell is at `POST /shell` (see `app/shell.py`). Matrix OS uses it for "MatrixLab sandbox" in its Terminal.
- For long runs send `"background": true` and read the result with `GET /runs/{run_id}`.

### ZIP verification mode (local in Space)
```bash
POST /runs        # upload zip multipart
GET  /runs
GET  /runs/{id}
```

## Local Run

```bash
cd hf
docker build -t matrixlab-hf-space .
docker run -p 7860:7860 -e MATRIX_LAB_KEY="$(openssl rand -hex 24)" matrixlab-hf-space
```

## Notes

- This Space is intentionally lightweight and acts as control-plane API/UI.
- Containerized build/test execution happens in MatrixLab Runner.
- For production, put authentication + rate-limiting in front of `/repo/run`.
- For organization-wide maintenance sweeps, use `tools/matrix_maintainer.py` with `configs/agent_matrix_repos.json`.

---

## MatrixHub MCP 10-minute sandbox mode

This Space can also run as a short-lived MCP server test worker for MatrixHub.io.

### Flow

1. MatrixHub.io user clicks **Test MCP Server**.
2. MatrixHub backend validates the MatrixHub entity manifest.
3. Backend restarts/wakes this Hugging Face Space if needed.
4. Backend calls `POST /mcp/sessions` with a curated install/start command.
5. The Space starts the MCP server over `stdio`, sends `initialize`, then `tools/list`.
6. MatrixHub proxies tool tests through this Space for up to 600 seconds.
7. The Space kills the MCP process and deletes `/tmp` session data.
8. MatrixHub backend may call Hugging Face `pause_space()` after the session expires.

### Recommended Space secrets

- `MATRIX_LAB_KEY`: bearer token required by `/mcp/*` write/read APIs.
- `MATRIXLAB_MCP_MAX_TTL_SECONDS`: default `600`.
- `MATRIXLAB_MCP_MAX_SESSIONS`: default **`auto`** — derive a safe concurrent cap
  from the instance specs (see Concurrency below). Set an integer to pin it.

## Concurrency — parallel sandboxes per HF instance

MatrixLab is the **main sandbox server**: each session is an independent
subprocess with its own workdir, event stream, and TTL, so the worker runs many
sandboxes in parallel. The cap is `MATRIXLAB_MCP_MAX_SESSIONS`.

With `MATRIXLAB_MCP_MAX_SESSIONS=auto` (default) the worker reads the
**actual instance specs** (cgroup-aware RAM + CPU count) and picks
`min(cpu × 2, (usable_RAM_MB) / MATRIXLAB_MCP_MB_PER_SESSION)`, capped at
`MATRIXLAB_MCP_MAX_SESSIONS_CEILING` (default 32). `usable_RAM` reserves ~1.5 GB
for the OS/uvicorn; `MATRIXLAB_MCP_MB_PER_SESSION` defaults to 700 MB.

`GET /mcp/health` reports live capacity and the detected specs:

```json
{ "active_sessions": 0, "max_sessions": 10, "available_slots": 10,
  "max_ttl_seconds": 600,
  "instance": { "cpu": 8, "total_mem_mb": 32768, "mb_per_session": 700 } }
```

Reference mapping (700 MB/session, ~1.5 GB reserved):

| HF hardware            | vCPU | RAM   | `auto` cap | Notes                          |
|------------------------|------|-------|-----------|--------------------------------|
| CPU Basic              | 2    | 16 GB | ~4        | mem-bound headroom; demos      |
| CPU Upgrade            | 8    | 32 GB | ~16→**10+**| comfortably serves 10 parallel |
| CPU Upgrade (pinned)   | 8    | 32 GB | set `=10` | explicit, predictable          |

To force exactly 10 parallel sandboxes:

```text
MATRIXLAB_MCP_MAX_SESSIONS=10
```

Verify on a running worker:

```bash
BASE=$SPACE_URL N=10 python hf/scripts/sandbox_concurrency_smoke.py
# requested 10 · admitted 10 · running 10/10 · with tools 10 → RESULT: PASS
```

When full, `POST /mcp/sessions` returns `429` so callers can queue/retry.

### Start a session

```bash
curl -X POST "$SPACE_URL/mcp/sessions" \
  -H "Authorization: Bearer $MATRIX_LAB_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "entity_id": "filesystem-demo",
    "runtime": "node",
    "start_command": "npx -y @modelcontextprotocol/server-filesystem /tmp",
    "transport": "stdio",
    "ttl_seconds": 600
  }'
```

### Poll status

```bash
curl -H "Authorization: Bearer $MATRIX_LAB_KEY" \
  "$SPACE_URL/mcp/sessions/$SESSION_ID"
```

### List tools

```bash
curl -H "Authorization: Bearer $MATRIX_LAB_KEY" \
  "$SPACE_URL/mcp/sessions/$SESSION_ID/tools"
```

### Call a tool

```bash
curl -X POST "$SPACE_URL/mcp/sessions/$SESSION_ID/tools/call" \
  -H "Authorization: Bearer $MATRIX_LAB_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name":"example_tool","arguments":{}}'
```

### MVP safety constraints

This HF mode is a compatibility sandbox, not hardened isolation. For the free MVP, use only curated MatrixHub entries and keep these defaults:

- TTL max: 600 seconds
- Max sessions: 1 per free Space
- No user secrets
- No arbitrary shell scripts
- Allow only `npx`, `uvx`, `pipx`, `python`, `python3`, and `node` commands
- Block `curl | bash`, `wget | bash`, `sudo`, `docker`, package-manager installs, and shell chaining


---

## MatrixHub 10-minute MCP sandbox worker

This Space also exposes a MatrixHub-facing MCP sandbox API. It is designed to be
called by the MatrixHub backend controller when a user clicks **Test in sandbox**.

### Required Space secrets

```text
MATRIX_LAB_KEY=<random shared secret>
MATRIXLAB_MCP_MAX_TTL_SECONDS=600
MATRIXLAB_MCP_MAX_SESSIONS=1
MATRIXLAB_MCP_INSTALL_TIMEOUT_SECONDS=120
MATRIXLAB_MCP_STARTUP_TIMEOUT_SECONDS=45
MATRIXLAB_MCP_RPC_TIMEOUT_SECONDS=20
```

### Worker endpoints

```text
GET    /mcp/health
POST   /mcp/sessions
GET    /mcp/sessions/{session_id}
GET    /mcp/sessions/{session_id}/events
GET    /mcp/sessions/{session_id}/tools
POST   /mcp/sessions/{session_id}/tools/call
DELETE /mcp/sessions/{session_id}
```

### Example direct test

```bash
curl -X POST "$SPACE_URL/mcp/sessions" \
  -H "Authorization: Bearer $MATRIX_LAB_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "entity_id": "mcp_server:filesystem",
    "runtime": "node",
    "start_command": "npx -y @modelcontextprotocol/server-filesystem /tmp",
    "transport": "stdio",
    "ttl_seconds": 600
  }'
```

Then stream events:

```bash
curl -N "$SPACE_URL/mcp/sessions/$SESSION_ID/events" \
  -H "Authorization: Bearer $MATRIX_LAB_KEY"
```

This worker is for curated compatibility testing only. Do not pass production
secrets into it and do not expose it directly to browsers.
