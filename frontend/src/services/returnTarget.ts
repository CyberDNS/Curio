/**
 * The page a reader wanted when Curio sent them to sign in. It survives the
 * trip to the login provider in the tab's sessionStorage and is used once,
 * after the sign-in, instead of the front page.
 */

const KEY = "curio.returnTo";

/** Pages that are part of signing in are no place to come back to */
const SIGN_IN_PATHS = ["/login", "/auth/"];

/** Only a path inside Curio, never an address of another site */
export function isSafeReturnTarget(target: unknown): target is string {
  if (typeof target !== "string" || !target.startsWith("/")) return false;
  // "//host" and "/\host" are read by browsers as another site
  if (target.startsWith("//") || target.startsWith("/\\")) return false;
  if ([...target].some((char) => char.charCodeAt(0) < 0x20)) return false;
  return !SIGN_IN_PATHS.some((path) => target.startsWith(path));
}

/** Remembers the page to come back to after signing in */
export function rememberReturnTarget(target: string): void {
  if (!isSafeReturnTarget(target) || target === "/") return;
  try {
    window.sessionStorage.setItem(KEY, target);
  } catch {
    // No storage (private mode): the reader lands on the front page
  }
}

/** The remembered page, once: it is forgotten as it is read */
export function takeReturnTarget(): string | null {
  try {
    const target = window.sessionStorage.getItem(KEY);
    window.sessionStorage.removeItem(KEY);
    return isSafeReturnTarget(target) ? target : null;
  } catch {
    return null;
  }
}
