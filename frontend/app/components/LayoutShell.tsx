"use client";

import { usePathname } from "next/navigation";
import { useAuth } from "@/context/AuthContext";
import Sidebar from "./Sidebar";

export default function LayoutShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { agent, loading } = useAuth();

  const isLoginPage = pathname === "/login";

  // While checking auth, show a blank screen to avoid layout flash
  if (loading) {
    return (
      <div style={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center" }}>
        <div style={{ color: "var(--muted)", fontSize: 13 }}>Loading…</div>
      </div>
    );
  }

  if (isLoginPage || !agent) {
    return <main style={{ flex: 1, overflow: "hidden" }}>{children}</main>;
  }

  return (
    <>
      <Sidebar />
      <main className="flex-1 overflow-hidden">{children}</main>
    </>
  );
}
