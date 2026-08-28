# Web Control — Python backend

A small Python (FastAPI) backend that drives a real Chrome browser the same way OpenClaw does — by wrapping the official **`chrome-devtools-mcp`** MCP server. You get:

- `GET  /api/tools` — list every browser tool the MCP server exposes (~28: `navigate_page`, `click`, `fill`, `take_screenshot`, `evaluate_script`, …).
- `POST /api/tools/{name}` — call any one tool directly with JSON args.
- `POST /api/agent` — send a plain-English prompt; **Gemini** plans + executes tool calls in a loop until done.
- `GET  /health` — quick status check.

OpenAPI UI at `http://127.0.0.1:8000/docs` once running.

## Architecture

```
HTTP client ──▶ FastAPI (app/main.py)
                  │
                  ├── /api/tools/*       ──▶ MCPBrowserClient ──▶ stdio ──▶ npx chrome-devtools-mcp ──▶ Chrome (CDP)
                  │
                  └── /api/agent         ──▶ BrowserAgent ──▶ Gemini API (google-genai)
                                                │
└── tool_use ──▶ MCPBrowserClient ──▶ (same MCP server)
```

The MCP server is spawned once at FastAPI startup and reused for the lifetime of the process. All requests serialize through an `asyncio.Lock`, so concurrent HTTP requests won't step on each other inside the single browser session.

## Requirements

- **Python 3.11+**
- **Node.js + npm** on `PATH` (the MCP server is invoked via `npx`).
- **Google Chrome** installed (the MCP server launches it).
- *(Optional)* A **Gemini API key** ([Google AI Studio](https://aistudio.google.com/apikey)) — only for `/api/agent`. Direct tool calls work without one.

## Install

```powershell
cd "C:\Anchal\Fiverr\web control"
python -m venv .venv
.venv\Scripts\activate
pip install -e .
copy .env.example .env
# then edit .env to set GEMINI_API_KEY if you want the agent endpoint
```

(macOS/Linux: `source .venv/bin/activate` and `cp .env.example .env`.)

## Run

```powershell
python run.py
```

First boot will download `chrome-devtools-mcp` via `npx` (a few seconds), then a Chrome window opens. Visit:

- API docs: http://127.0.0.1:8000/docs
- Health: http://127.0.0.1:8000/health

## Examples

**List tools:**
```bash
curl http://127.0.0.1:8000/api/tools
```

**Direct tool call — open a page:**
```bash
curl -X POST http://127.0.0.1:8000/api/tools/navigate_page ^
     -H "Content-Type: application/json" ^
     -d "{\"arguments\": {\"url\": \"https://example.com\"}}"
```

**Direct tool call — screenshot:**
```bash
curl -X POST http://127.0.0.1:8000/api/tools/take_screenshot ^
     -H "Content-Type: application/json" ^
     -d "{\"arguments\": {}}"
```

(returns base64 in the `content[].data` field.)

**Natural-language agent:**
```bash
curl -X POST http://127.0.0.1:8000/api/agent ^
     -H "Content-Type: application/json" ^
     -d "{\"prompt\": \"Go to news.ycombinator.com and tell me the top 3 story titles.\"}"
```

The response includes `answer`, `iterations`, `stop_reason`, and a `trace` of every tool call the agent made.

## Configuration (`.env`)

| Var | Default | Notes |
|---|---|---|
| `GEMINI_API_KEY` | *(empty)* | Required for `/api/agent` only. Get one at [aistudio.google.com/apikey](https://aistudio.google.com/apikey). |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Any tool-using Gemini model — `gemini-2.5-pro` for harder tasks. |
| `MCP_COMMAND` | `npx` | Swap if you want a different MCP server. |
| `MCP_ARGS` | `["-y","chrome-devtools-mcp@latest"]` | JSON list. |
| `MCP_EXTRA_ARGS` | `[]` | Append e.g. `["--headless"]`, `["--isolated"]`, or `["--browser-url","http://127.0.0.1:9222"]` to attach to a Chrome you already started with `--remote-debugging-port=9222`. |
| `MAX_AGENT_ITERATIONS` | `15` | Hard cap on the agent loop. |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | uvicorn bind. |

## Layout

```
web control/
├─ pyproject.toml
├─ .env.example
├─ run.py
├─ README.md
└─ app/
   ├─ __init__.py
   ├─ config.py        # pydantic-settings, .env loader
   ├─ mcp_client.py    # spawns chrome-devtools-mcp, calls tools over stdio
   ├─ agent.py         # Claude tool-use loop
   └─ main.py          # FastAPI app + endpoints
```

## Notes & limitations

- **Single browser session per process.** The MCP server holds one Chrome instance. Concurrent HTTP requests are serialized.
- **No auth on the HTTP API.** Bind to `127.0.0.1` (the default) and don't expose this port. Anyone who can hit it can drive your browser.
- **The agent endpoint can do anything Chrome can.** Don't paste prompts you wouldn't run yourself.
- **Image responses** are returned as base64 in `content[].data` — decode client-side.

## Sources

- [chrome-devtools-mcp on GitHub](https://github.com/ChromeDevTools/chrome-devtools-mcp) — the upstream MCP server (~28 tools).
- [Chrome DevTools MCP announcement](https://developer.chrome.com/blog/chrome-devtools-mcp).
- [Debug your browser session with Chrome DevTools MCP](https://developer.chrome.com/blog/chrome-devtools-mcp-debug-your-browser-session).
- [Build an MCP client (Python)](https://modelcontextprotocol.io/docs/develop/build-client) — the stdio + `ClientSession` pattern this repo uses.
- [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk).
- [Gemini API — function calling](https://ai.google.dev/gemini-api/docs/function-calling) — the tool-use loop in `app/agent.py`.
- [google-genai Python SDK](https://github.com/googleapis/python-genai).
