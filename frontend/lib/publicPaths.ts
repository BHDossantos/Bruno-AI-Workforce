// Pages anyone can open without signing in: the sign-in page, the legal pages
// and the Thrust Insurance SMS opt-in form. They are what customers and app /
// carrier reviewers (TikTok, Meta, Twilio A2P) see, so they render without the
// private dashboard: no side menu, no top bar, no voice assistant button.
export const PUBLIC_PATHS = ["/login", "/terms", "/privacy", "/data-deletion", "/opt-in"] as const;

export function isPublicPath(pathname: string | null | undefined): boolean {
  if (!pathname) return false;
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
  return (PUBLIC_PATHS as readonly string[]).includes(path);
}
