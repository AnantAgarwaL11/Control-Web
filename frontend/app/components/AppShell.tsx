"use client";
import { useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import Sidebar from "./Sidebar";
import NotificationManager from "./NotificationManager";

const API = "http://127.0.0.1:8000";

export default function AppShell({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<"loading" | "loggedIn" | "loggedOut">("loading");
  const pathname = usePathname();
  const router = useRouter();

  useEffect(() => {
    if (pathname === "/login") return;

    fetch(`${API}/api/bolofy/auth/status`)
      .then(r => r.json())
      .then(data => {
        if (data.loggedIn) {
          setStatus("loggedIn");
        } else {
          setStatus("loggedOut");
          router.push("/login");
        }
      })
      .catch(() => {
        setStatus("loggedOut");
        router.push("/login");
      });
  }, [pathname, router]);

  if (pathname === "/login") {
    return <main className="min-h-screen w-screen flex-1">{children}</main>;
  }

  if (status === "loading") {
    return (
      <div className="flex items-center justify-center min-h-screen" style={{ background: "var(--bg)" }}>
        <p className="text-sm" style={{ color: "var(--muted)" }}>Loading...</p>
      </div>
    );
  }

  if (status === "loggedOut") {
    return null;
  }

  return (
    <>
      <Sidebar />
      <main className="flex-1 overflow-hidden">{children}</main>
      <NotificationManager />
    </>
  );
}
