"use client";

import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  useCallback,
} from "react";
import { useRouter, usePathname } from "next/navigation";
import {
  startSession,
  sendHeartbeat,
  endSession,
  checkIn,
  checkOut,
} from "@/lib/bolofy";

interface Agent {
  token: string;
  agentId: number;
  agentName: string;
}

interface AuthContextValue {
  agent: Agent | null;
  loading: boolean;
  signIn: (agent: Agent) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue>({
  agent: null,
  loading: true,
  signIn: async () => {},
  logout: async () => {},
});

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [agent, setAgent] = useState<Agent | null>(null);
  const [loading, setLoading] = useState(true);
  const sessionIdRef = useRef<string | null>(null);
  const heartbeatRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const router = useRouter();
  const pathname = usePathname();

  const startBackgroundTasks = useCallback(async () => {
    // Check-in attendance
    try { await checkIn(); } catch { /* non-fatal */ }

    // Start Bolofy session
    try {
      const { sessionId } = await startSession({ appVersion: "1.0.0", os: "Web" });
      sessionIdRef.current = sessionId;
    } catch { /* non-fatal */ }

    // Heartbeat every 2 minutes
    heartbeatRef.current = setInterval(async () => {
      if (sessionIdRef.current) {
        try { await sendHeartbeat(sessionIdRef.current); } catch { /* ignore */ }
      }
    }, 2 * 60 * 1000);
  }, []);

  const stopBackgroundTasks = useCallback(async (status: "completed" | "abandoned" = "completed") => {
    if (heartbeatRef.current) {
      clearInterval(heartbeatRef.current);
      heartbeatRef.current = null;
    }
    try { await checkOut(); } catch { /* non-fatal */ }
    if (sessionIdRef.current) {
      try { await endSession(sessionIdRef.current, status); } catch { /* non-fatal */ }
      sessionIdRef.current = null;
    }
  }, []);

  // Boot: read token from localStorage
  useEffect(() => {
    const token = localStorage.getItem("bolofy_token");
    const agentId = localStorage.getItem("bolofy_agentId");
    const agentName = localStorage.getItem("bolofy_agentName");
    if (token && agentId && agentName) {
      const a = { token, agentId: Number(agentId), agentName };
      setAgent(a);
      startBackgroundTasks();
    }
    setLoading(false);
  }, [startBackgroundTasks]);

  // Route guard
  useEffect(() => {
    if (loading) return;
    if (!agent && pathname !== "/login") {
      router.replace("/login");
    }
    if (agent && pathname === "/login") {
      router.replace("/chat/new");
    }
  }, [agent, loading, pathname, router]);

  // End session + checkout on tab close
  useEffect(() => {
    const handle = () => { stopBackgroundTasks("completed"); };
    window.addEventListener("beforeunload", handle);
    return () => window.removeEventListener("beforeunload", handle);
  }, [stopBackgroundTasks]);

  const signIn = useCallback(async (newAgent: Agent) => {
    localStorage.setItem("bolofy_token", newAgent.token);
    localStorage.setItem("bolofy_agentId", String(newAgent.agentId));
    localStorage.setItem("bolofy_agentName", newAgent.agentName);
    setAgent(newAgent);
    await startBackgroundTasks();
  }, [startBackgroundTasks]);

  const logout = useCallback(async () => {
    await stopBackgroundTasks("completed");
    localStorage.removeItem("bolofy_token");
    localStorage.removeItem("bolofy_agentId");
    localStorage.removeItem("bolofy_agentName");
    setAgent(null);
    router.replace("/login");
  }, [stopBackgroundTasks, router]);

  return (
    <AuthContext.Provider value={{ agent, loading, signIn, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  return useContext(AuthContext);
}
