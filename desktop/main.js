const { app, BrowserWindow, Tray, Menu, nativeImage, shell, dialog } = require("electron");
const { spawn, spawnSync } = require("child_process");
const fs = require("fs");
const path = require("path");
const http = require("http");
const net = require("net");

const ROOT = path.resolve(__dirname, "..");
const BACKEND_DIR = path.join(ROOT, "backend");
const FRONTEND_DIR = path.join(ROOT, "frontend");
const FRONTEND_HOST = "localhost";
const BACKEND_HOST = "127.0.0.1";
const BACKEND_PORT = 8000;
const FIRST_FRONTEND_PORT = 3000;
const RUNTIME_DIR = app.isPackaged ? path.join(app.getPath("userData"), "runtime") : path.join(__dirname, ".runtime");
const PROCESS_STATE_PATH = path.join(RUNTIME_DIR, "processes.json");

const PYTHON = process.platform === "win32"
  ? path.join(BACKEND_DIR, ".venv", "Scripts", "python.exe")
  : path.join(BACKEND_DIR, ".venv", "bin", "python");

const NPM = process.platform === "win32" ? "npm.cmd" : "npm";

const RESOURCES_DIR = app.isPackaged ? process.resourcesPath : path.join(__dirname, "resources");
const BUNDLED_NPX = path.join(RESOURCES_DIR, "node", "npx.cmd");
const MCP_RUNTIME_DIR = path.join(RESOURCES_DIR, "mcp-runtime");
const MCP_PINNED_VERSION = "1.4.0"; // same value pinned in Task 2
const BACKEND_EXE = path.join(RESOURCES_DIR, "backend", "webcontrol.exe");
const FRONTEND_RESOURCES_DIR = path.join(RESOURCES_DIR, "frontend");
const BUNDLED_NODE = path.join(RESOURCES_DIR, "node", "node.exe");

if (process.defaultApp) {
  if (process.argv.length >= 2) {
    app.setAsDefaultProtocolClient("webcontrol", process.execPath, [path.resolve(process.argv[1])]);
  }
} else {
  app.setAsDefaultProtocolClient("webcontrol");
}

const gotSingleInstanceLock = app.requestSingleInstanceLock();
if (!gotSingleInstanceLock) {
  app.quit();
}

let win = null;
let tray = null;
let backendProc = null;
let frontendProc = null;
let frontendPort = FIRST_FRONTEND_PORT;
let isQuitting = false;
let hasShutdownChildren = false;

function isPortOpen(port, host = "127.0.0.1") {
  return new Promise((resolve) => {
    const socket = net.createConnection({ host, port });
    socket.setTimeout(500);
    socket.once("connect", () => { socket.destroy(); resolve(true); });
    socket.once("error", () => { socket.destroy(); resolve(false); });
    socket.once("timeout", () => { socket.destroy(); resolve(false); });
  });
}

async function isOurBackend() {
  try {
    const res = await fetch(`http://${BACKEND_HOST}:${BACKEND_PORT}/health`, {
      signal: AbortSignal.timeout(2000),
    });
    if (!res.ok) return false;
    const data = await res.json();
    return data.service === "webcontrol-backend";
  } catch {
    return false;
  }
}

async function findFreePort(startPort) {
  for (let port = startPort; port < startPort + 50; port += 1) {
    if (!(await isPortOpen(port))) return port;
  }
  throw new Error("No free local port found for the frontend.");
}

function waitForHttp(url, maxAttempts = 180) {
  return new Promise((resolve, reject) => {
    let attempts = 0;
    const tryRequest = () => {
      const req = http.get(url, (res) => {
        const ready = res.statusCode >= 200 && res.statusCode < 500;
        res.resume();
        if (ready) resolve();
        else retry();
      });
      req.on("error", retry);
      req.setTimeout(1000, () => {
        req.destroy();
        retry();
      });
    };
    const retry = () => {
      attempts += 1;
      if (attempts >= maxAttempts) reject(new Error(`${url} did not become ready.`));
      else setTimeout(tryRequest, 1000);
    };
    tryRequest();
  });
}

function ensureRuntimeDir() {
  fs.mkdirSync(RUNTIME_DIR, { recursive: true });
}

function readProcessState() {
  try {
    return JSON.parse(fs.readFileSync(PROCESS_STATE_PATH, "utf8"));
  } catch (_) {
    return {};
  }
}

function writeProcessState() {
  ensureRuntimeDir();
  fs.writeFileSync(
    PROCESS_STATE_PATH,
    JSON.stringify({
      backendPid: backendProc?.pid ?? null,
      frontendPid: frontendProc?.pid ?? null,
      updatedAt: new Date().toISOString(),
    }, null, 2)
  );
}

function clearProcessState() {
  try {
    fs.rmSync(PROCESS_STATE_PATH, { force: true });
  } catch (_) {}
}

function killProcessTreeByPid(pid) {
  if (!pid) return;
  try {
    if (process.platform === "win32") {
      spawnSync("taskkill", ["/pid", String(pid), "/f", "/t"], { stdio: "ignore" });
    } else {
      process.kill(pid, "SIGTERM");
    }
  } catch (_) {}
}

function getWindowsProcessCommandLine(pid) {
  if (process.platform !== "win32" || !pid) return "";

  const result = spawnSync(
    "powershell.exe",
    [
      "-NoProfile",
      "-Command",
      `(Get-CimInstance Win32_Process -Filter "ProcessId = ${Number(pid)}").CommandLine`,
    ],
    { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }
  );

  return result.stdout.trim();
}

function getWindowsPidsOnPort(port) {
  if (process.platform !== "win32") return [];

  const result = spawnSync("netstat", ["-ano"], {
    encoding: "utf8",
    stdio: ["ignore", "pipe", "ignore"],
  });

  const pids = new Set();
  for (const line of result.stdout.split(/\r?\n/)) {
    if (!line.includes(`:${port}`) || !line.includes("LISTENING")) continue;
    const parts = line.trim().split(/\s+/);
    const pid = Number(parts[parts.length - 1]);
    if (Number.isInteger(pid) && pid > 0) pids.add(pid);
  }

  return [...pids];
}

function cleanupStaleFrontendPort() {
  if (process.platform !== "win32") return;

  for (const pid of getWindowsPidsOnPort(FIRST_FRONTEND_PORT)) {
    const commandLine = getWindowsProcessCommandLine(pid).toLowerCase();
    const isProjectNextServer =
      commandLine.includes("next") &&
      commandLine.includes("start") &&
      commandLine.includes(String(FIRST_FRONTEND_PORT));

    if (isProjectNextServer) {
      console.log(`[desktop] Cleaning up stale frontend process on :${FIRST_FRONTEND_PORT} (PID ${pid})...`);
      killProcessTreeByPid(pid);
    }
  }
}

function cleanupStaleBackendPort() {
  if (process.platform !== "win32") return;

  for (const pid of getWindowsPidsOnPort(BACKEND_PORT)) {
    const commandLine = getWindowsProcessCommandLine(pid).toLowerCase();
    const isProjectBackend =
      commandLine.includes("uvicorn") &&
      commandLine.includes("app.main:app") &&
      commandLine.includes(String(BACKEND_PORT));

    if (isProjectBackend) {
      console.log(`[desktop] Cleaning up stale backend process on :${BACKEND_PORT} (PID ${pid})...`);
      killProcessTreeByPid(pid);
    }
  }
}

function killProcessTree(proc) {
  if (!proc || proc.killed) return;
  killProcessTreeByPid(proc.pid);
}

function cleanupStaleChildren() {
  const previous = readProcessState();
  const stalePids = [previous.frontendPid, previous.backendPid].filter(Boolean);
  if (stalePids.length === 0) return;

  console.log("[desktop] Found stale child process state from the previous run.");
  clearProcessState();
}

function shutdownChildren() {
  if (hasShutdownChildren) return;
  hasShutdownChildren = true;
  isQuitting = true;
  killProcessTree(frontendProc);
  killProcessTree(backendProc);
  clearProcessState();
}

function showStartupError(title, error) {
  const message = error instanceof Error ? error.message : String(error);
  console.error(`[desktop] ${title}: ${message}`);
  console.error(error && error.stack);
  dialog.showErrorBox(title, message);
}

function ensureFrontendBuild() {
  if (app.isPackaged) return;

  const buildIdPath = path.join(FRONTEND_DIR, ".next", "BUILD_ID");
  if (fs.existsSync(buildIdPath)) {
    console.log("[desktop] Frontend production build found.");
    return;
  }

  console.log("[desktop] No production frontend build found. Building once...");
  const result = spawnSync(NPM, ["run", "build"], {
    cwd: FRONTEND_DIR,
    env: { ...process.env },
    shell: true,
    stdio: "inherit",
  });
  if (result.status !== 0) {
    throw new Error("Frontend build failed. Run npm run build in the frontend folder for details.");
  }
}

function findInstalledChrome() {
  if (process.platform !== "win32") return null;
  const candidates = [
    path.join(process.env["ProgramFiles"] || "C:\\Program Files", "Google", "Chrome", "Application", "chrome.exe"),
    path.join(process.env["ProgramFiles(x86)"] || "C:\\Program Files (x86)", "Google", "Chrome", "Application", "chrome.exe"),
    path.join(process.env["LocalAppData"] || "", "Google", "Chrome", "Application", "chrome.exe"),
  ];
  return candidates.find(p => fs.existsSync(p)) || null;
}

function spawnBackend() {
  console.log("[desktop] Starting FastAPI backend...");
  const mcpEnv = app.isPackaged
    ? {
        MCP_COMMAND: BUNDLED_NPX,
        MCP_ARGS: JSON.stringify(["--offline", "-y", `chrome-devtools-mcp@${MCP_PINNED_VERSION}`]),
      }
    : {};
  const env = { ...process.env, ...mcpEnv };

  if (app.isPackaged) {
    backendProc = spawn(BACKEND_EXE, [], { cwd: MCP_RUNTIME_DIR, env });
  } else {
    backendProc = spawn(
      PYTHON,
      ["-m", "uvicorn", "app.main:app", "--host", BACKEND_HOST, "--port", String(BACKEND_PORT)],
      { cwd: BACKEND_DIR, env }
    );
  }
  backendProc.stdout.on("data", d => process.stdout.write(`[backend] ${d}`));
  backendProc.stderr.on("data", d => process.stderr.write(`[backend] ${d}`));
  backendProc.on("exit", code => {
    if (!isQuitting) console.error(`[desktop] Backend exited with code ${code}.`);
  });
  writeProcessState();
}

function spawnFrontend() {
  console.log(`[desktop] Starting production Next.js frontend on :${frontendPort}...`);
  if (app.isPackaged) {
    const serverJs = path.join(FRONTEND_RESOURCES_DIR, "server.js");
    frontendProc = spawn(
      BUNDLED_NODE,
      [serverJs],
      { cwd: FRONTEND_RESOURCES_DIR, env: { ...process.env, PORT: String(frontendPort), HOSTNAME: FRONTEND_HOST } }
    );
  } else {
    frontendProc = spawn(
      NPM,
      ["run", "start", "--", "-p", String(frontendPort)],
      { cwd: FRONTEND_DIR, env: { ...process.env }, shell: true }
    );
  }
  frontendProc.stdout.on("data", d => process.stdout.write(`[frontend] ${d}`));
  frontendProc.stderr.on("data", d => process.stderr.write(`[frontend] ${d}`));
  frontendProc.on("exit", code => {
    if (!isQuitting) console.error(`[desktop] Frontend exited with code ${code}.`);
  });
  writeProcessState();
}

const APP_ICON_PATH = app.isPackaged
  ? path.join(process.resourcesPath, "icons", "app-icon-256.png")
  : path.join(__dirname, "icons", "app-icon-256.png");

function createWindow() {
  win = new BrowserWindow({
    width: 1400,
    height: 860,
    minWidth: 900,
    minHeight: 600,
    title: "Web Control",
    backgroundColor: "#f5f3ef",
    icon: APP_ICON_PATH,
    show: false,
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true,
      // preload: path.join(__dirname, "preload.js"), // TODO: add when IPC works
    },
  });

  win.loadURL(`http://${FRONTEND_HOST}:${frontendPort}`);
  win.once("ready-to-show", () => {
    if (win) win.show();
  });

  win.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: "deny" };
  });

  win.on("close", (event) => {
    if (!isQuitting) {
      event.preventDefault();
      win.hide();
    }
  });

  win.on("closed", () => {
    win = null;
  });
}

const TRAY_ICON_PATH = app.isPackaged
  ? path.join(process.resourcesPath, "icons", "tray.png")
  : path.join(__dirname, "icons", "tray.png");

function createTray() {
  tray = new Tray(nativeImage.createFromPath(TRAY_ICON_PATH));
  tray.setToolTip("Web Control");
  tray.setContextMenu(Menu.buildFromTemplate([
    {
      label: "Open Web Control",
      click: () => {
        if (win) {
          win.show();
          win.focus();
        } else {
          createWindow();
        }
      },
    },
    { type: "separator" },
    {
      label: "Quit",
      click: () => {
        isQuitting = true;
        shutdownChildren();
        app.quit();
      },
    },
  ]));
  tray.on("double-click", () => {
    if (win) {
      win.show();
      win.focus();
    }
  });
}

async function start() {
  try {
    if (!findInstalledChrome()) {
      const result = await dialog.showMessageBox({
        type: "warning",
        title: "Chrome is required",
        message: "Web Control needs Google Chrome installed to record and replay workflows.",
        detail: "Install Chrome, then reopen Web Control.",
        buttons: ["Open google.com/chrome", "Quit"],
        defaultId: 0,
        cancelId: 1,
      });
      if (result.response === 0) shell.openExternal("https://www.google.com/chrome/");
      app.quit();
      return;
    }

    cleanupStaleChildren();
    cleanupStaleFrontendPort();
    cleanupStaleBackendPort();
    ensureFrontendBuild();

    if (await isPortOpen(BACKEND_PORT, BACKEND_HOST)) {
      if (await isOurBackend()) {
        console.log(`[desktop] Backend already running on :${BACKEND_PORT}; reusing it.`);
      } else {
        throw new Error(
          `Port ${BACKEND_PORT} is already in use by another program. Close it, then reopen Web Control.`
        );
      }
    } else {
      spawnBackend();
    }

    frontendPort = await findFreePort(FIRST_FRONTEND_PORT);
    if (frontendPort !== FIRST_FRONTEND_PORT) {
      console.log(`[desktop] Port ${FIRST_FRONTEND_PORT} is busy; using frontend port ${frontendPort}.`);
    }
    spawnFrontend();

    console.log("[desktop] Waiting for backend...");
    await waitForHttp(`http://${BACKEND_HOST}:${BACKEND_PORT}/health`);
    console.log("[desktop] Backend ready.");

    console.log("[desktop] Waiting for frontend...");
    await waitForHttp(`http://${FRONTEND_HOST}:${frontendPort}`);
    console.log("[desktop] Frontend ready.");

    createWindow();
    createTray();
  } catch (error) {
    showStartupError("Web Control failed to start", error);
    shutdownChildren();
    app.quit();
  }
}

// TODO: Add IPC handlers when electron module imports correctly
// ipcMain.handle("app:get-backend-status", ...);
// ipcMain.handle("app:open-external", ...);

if (gotSingleInstanceLock) {
  app.whenReady().then(start);
}

app.on("activate", () => {
  if (win) win.show();
  else createWindow();
});

app.on("second-instance", () => {
  if (win) {
    win.show();
    win.focus();
  } else {
    createWindow();
  }
});

app.on("window-all-closed", () => {});

app.on("before-quit", () => {
  isQuitting = true;
  shutdownChildren();
});

process.on("SIGINT", () => {
  console.log("\n[desktop] Received SIGINT - shutting down...");
  shutdownChildren();
  app.quit();
});

process.on("SIGTERM", () => {
  shutdownChildren();
  app.quit();
});

process.on("exit", () => {
  shutdownChildren();
});
