"use client";

import { usePathname } from "next/navigation";
import Sidebar from "@/components/Sidebar";
import TopBar from "@/components/TopBar";
import ApiStatusBanner from "@/components/ApiStatusBanner";
import VoiceCommand from "@/components/VoiceCommand";
import { isPublicPath } from "@/lib/publicPaths";

/** Wraps every page. Signed-in dashboard pages get the side menu, top bar,
 * backend-status banner and voice assistant. Public pages (see lib/publicPaths)
 * get none of them, so a customer filling in the opt-in form or reading the
 * Terms never sees the private dashboard. The sign-in page keeps the status
 * banner, since "can't reach the backend" matters there. */
export default function AppChrome({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  if (isPublicPath(pathname)) {
    return (
      <div className="min-h-screen">
        {pathname === "/login" && <ApiStatusBanner />}
        {children}
      </div>
    );
  }
  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <Sidebar />
      <main className="flex-1 overflow-x-hidden">
        <TopBar />
        <ApiStatusBanner />
        <div className="p-4 md:p-6 lg:p-8">{children}</div>
      </main>
      <VoiceCommand />
    </div>
  );
}
