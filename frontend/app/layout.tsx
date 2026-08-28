import type { Metadata } from "next";
import { Syne, DM_Sans } from "next/font/google";
import "./globals.css";
import { AuthProvider } from "@/context/AuthContext";
import LayoutShell from "./components/LayoutShell";
import NotificationManager from "./components/NotificationManager";

const syne = Syne({
  variable: "--font-syne",
  subsets: ["latin"],
  weight: ["400", "500", "600", "700", "800"],
});

const dmSans = DM_Sans({
  variable: "--font-dm-sans",
  subsets: ["latin"],
  weight: ["300", "400", "500", "600"],
});

export const metadata: Metadata = {
  title: "Web Control",
  description: "Browser automation via MCP and AI",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${syne.variable} ${dmSans.variable}`}>
      <body className="flex h-screen overflow-hidden antialiased" suppressHydrationWarning style={{ background: "var(--bg)" }}>
        <AuthProvider>
          <LayoutShell>{children}</LayoutShell>
          <NotificationManager />
        </AuthProvider>
      </body>
    </html>
  );
}
