/**
 * The logged-in user, handed down by `AppShell` through the router outlet.
 *
 * Screens read `role` from here to hide controls they cannot use and `timezone`
 * to format timestamps. Hiding a control is a courtesy only — every admin-only
 * endpoint checks the role again in Python.
 */

import { useOutletContext } from "react-router-dom";

import type { CurrentUser } from "./types";

/** Fallback zone for the instant before `/me` resolves. M23: one global zone. */
export const FALLBACK_TIMEZONE = "Asia/Ho_Chi_Minh";

export function useSession(): CurrentUser | undefined {
  return useOutletContext<CurrentUser | undefined>();
}

export function useTimezone(): string {
  return useSession()?.timezone ?? FALLBACK_TIMEZONE;
}

export function useIsAdmin(): boolean {
  return useSession()?.role === "admin";
}
