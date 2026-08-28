const BASE = "https://api.bolofy.com";

function getToken(): string {
  return typeof window !== "undefined" ? localStorage.getItem("bolofy_token") || "" : "";
}

function authHeaders(): HeadersInit {
  return { "Content-Type": "application/json", Authorization: `Bearer ${getToken()}` };
}

export interface LoginResult {
  token: string;
  agentId: number;
  agentName: string;
  message: string;
}

export async function login(username: string, password: string): Promise<LoginResult> {
  const res = await fetch(`${BASE}/api/agents/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ message: "Login failed" }));
    throw new Error(err.message || "Login failed");
  }
  return res.json();
}

// ── Sessions ─────────────────────────────────────────────────────────────────

export async function startSession(meta?: Record<string, string>): Promise<{ sessionId: string }> {
  const res = await fetch(`${BASE}/api/agent/sessions`, {
    method: "POST",
    headers: authHeaders(),
    body: JSON.stringify({ meta: meta ?? {} }),
  });
  if (!res.ok) throw new Error("Failed to start session");
  return res.json();
}

export async function sendHeartbeat(sessionId: string): Promise<void> {
  await fetch(`${BASE}/api/agent/sessions/${sessionId}/heartbeat`, {
    method: "POST",
    headers: authHeaders(),
  });
}

export async function endSession(
  sessionId: string,
  sessionStatus: "completed" | "abandoned" | "error" = "completed"
): Promise<void> {
  await fetch(`${BASE}/api/agent/sessions/${sessionId}/end`, {
    method: "PATCH",
    headers: authHeaders(),
    body: JSON.stringify({ sessionStatus }),
  });
}

// ── Attendance ────────────────────────────────────────────────────────────────

export async function checkIn(): Promise<void> {
  await fetch(`${BASE}/api/agent/attendance/checkin`, {
    method: "POST",
    headers: authHeaders(),
    body: JSON.stringify({}),
  });
}

export async function checkOut(): Promise<void> {
  await fetch(`${BASE}/api/agent/attendance/checkout`, {
    method: "POST",
    headers: authHeaders(),
  });
}
