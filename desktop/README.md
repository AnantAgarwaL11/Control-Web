# Web Control Desktop Application

Modern Electron wrapper for Web Control that runs the Next.js frontend and FastAPI backend as subprocesses.

## Features

- System tray integration (minimize to tray, not quit)
- Automatic frontend build checks
- Backend health monitoring
- Graceful process shutdown
- Auto-update support via GitHub Releases
- Security: context isolation, sandbox, no nodeIntegration

## Development

### Prerequisites

- Node.js 18+
- Python 3.9+ with venv (backend requirements)
- npm

### Setup

```bash
cd desktop
npm install
```

### Run Development Mode

```bash
npm run dev
```

Opens app with DevTools visible for debugging.

### Run Production Mode

```bash
npm start
```

Runs production-built frontend and backend. Make sure frontend is built first:

```bash
cd ../frontend
npm run build
cd ../desktop
npm start
```

## Building for Distribution

### Windows Installer + Portable Exe

```bash
npm run build
```

Creates:
- `dist/Web Control Setup 1.0.0.exe` (NSIS installer)
- `dist/Web Control 1.0.0.exe` (portable, no installation needed)

### Configuration

Edit `package.json` `build.publish` section to configure GitHub Releases auto-updates:

```json
"publish": {
  "provider": "github",
  "owner": "your-username",
  "repo": "web-control"
}
```

## Architecture

```
Main Process (Node.js)
├── Spawn Backend (Python uvicorn)
├── Spawn Frontend (Next.js)
└── Manage lifecycle & tray

Renderer (Chromium)
├── Frontend UI (Next.js React)
└── IPC Bridge (contextBridge)

Backend
└── FastAPI (localhost:8000)
```

## Troubleshooting

### "Backend failed to start"
- Check backend/.env is configured correctly
- Manually run: `cd ../backend && python -m uvicorn app.main:app`

### "No free port found"
- Ports 3000-3049 all in use
- Kill other Node processes or wait for them to finish

### Port 8000 already in use
- App will reuse existing backend (normal behavior)
- To force restart: `taskkill /F /IM python.exe` on Windows

## Process Management

- **Startup**: Checks if backend running (reuses if yes), finds free frontend port, waits for health checks, creates window
- **Close Window**: Minimizes to tray (doesn't quit)
- **Quit via Tray**: Kills both frontend and backend subprocesses, exits app
- **Dev Tools**: Use `npm run dev` to see DevTools
- **Logging**: All subprocess output logged to console with `[backend]` / `[frontend]` prefixes
