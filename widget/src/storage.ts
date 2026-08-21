/**
 * Where the signed session token lives between page loads.
 *
 * `localStorage` throws in Safari private mode and when a shop's page is served
 * inside a sandboxed iframe. Every access is wrapped, and a failure degrades to
 * "this chat lasts one page load" rather than to a broken widget on the shop's
 * homepage.
 *
 * Only the token is stored. No transcript, no customer details, no ids the
 * server would have to trust — the token IS the identity, and the server checks
 * its signature on every request.
 */

const KEY = "csai.session";

export function readToken(): string | null {
  try {
    return window.localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function writeToken(token: string): void {
  try {
    window.localStorage.setItem(KEY, token);
  } catch {
    /* private mode: the token stays in memory for this page load only */
  }
}

export function clearToken(): void {
  try {
    window.localStorage.removeItem(KEY);
  } catch {
    /* nothing to clean up if we could never write */
  }
}
