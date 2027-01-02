import React, {
  createContext,
  useContext,
  useState,
  useEffect,
  useRef,
  ReactNode,
} from "react";
import { useLocation, useNavigate } from "react-router";
import { accessRefusal, type AccessRefusal } from "../services/api";
import { rememberReturnTarget, takeReturnTarget } from "../services/returnTarget";
import StartupHelp, { type StartupProblem } from "../components/Auth/StartupHelp";

interface User {
  id: number;
  email: string;
  name: string;
  picture: string;
  preferred_username: string;
  /** Manages the instance; sees problems only the deployment can fix */
  is_admin?: boolean;
  /** Single-user mode: one reader without sign-in, so no sign-out */
  single_user?: boolean;
}

interface AuthContextType {
  user: User | null;
  token: string | null;
  login: () => void;
  logout: () => void;
  isLoading: boolean;
}

/** The reason in a 403 answer of the server, if the account was refused */
async function refusalOf(response: Response): Promise<AccessRefusal | null> {
  if (response.status !== 403) return null;
  try {
    const body = await response.json();
    return accessRefusal(response.status, body?.detail);
  } catch {
    return null;
  }
}

const API_BASE = import.meta.env.VITE_API_URL || "/api";

/** A sign-in check that gets no answer in this time counts as unanswered */
const AUTH_TIMEOUT_MS = 15_000;

/**
 * Where the login provider leaves the reader after signing in; the login
 * page itself sends a signed-in reader on
 */
const LANDING_PATHS = ["/", "/auth/callback"];

/** Waits between checks that got no answer: 1 s, 2 s, 4 s … up to 30 s */
function retryDelay(failures: number): number {
  return Math.min(1000 * 2 ** failures, 30_000);
}

/** A normal start or update answers well within this time */
export const NOT_RUNNING_AFTER_MS = 20_000;

/** While Curio opens, it asks at least this often, so it goes on soon after a restart */
const OPENING_RETRY_MAX_MS = 5_000;

const pathOf = (location: { pathname: string; search: string; hash: string }) =>
  `${location.pathname}${location.search}${location.hash}`;

/** What the server said about the session */
type AuthAnswer =
  | { kind: "user"; user: User }
  | { kind: "signedOut" }
  | { kind: "refused"; reason: AccessRefusal }
  /** Up, but no way to sign in was chosen: Curio does not run */
  | { kind: "notSetUp"; problem: Extract<StartupProblem, { kind: "notSetUp" }> }
  /** No clear answer (network gap, timeout, server error): nobody is signed out */
  | { kind: "unreachable" };

async function request(path: string, init: RequestInit = {}): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), AUTH_TIMEOUT_MS);
  try {
    return await fetch(`${API_BASE}${path}`, {
      ...init,
      credentials: "include", // Include cookies
      signal: controller.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}

/** The server is up but not set up: only the setup status says what is missing */
async function notSetUp(response: Response): Promise<AuthAnswer | null> {
  if (response.status !== 503) return null;
  try {
    const body = await response.json();
    if (body?.code !== "sign_in_not_set_up") return null;
    const status = await (await request("/setup")).json();
    if (status?.problem !== "no_sign_in" && status?.problem !== "incomplete_provider") {
      return null;
    }
    const missing = Array.isArray(status.missing)
      ? status.missing.filter((name: unknown) => typeof name === "string")
      : [];
    return { kind: "notSetUp", problem: { kind: "notSetUp", problem: status.problem, missing } };
  } catch {
    return null;
  }
}

/** Only 401 or 403 means the session is gone; anything else is no answer */
const saysSignedOut = (response: Response) =>
  response.status === 401 || response.status === 403;

async function askServer(): Promise<AuthAnswer> {
  try {
    let response = await request("/auth/me");
    const setup = await notSetUp(response);
    if (setup) return setup;

    // If 401, try to refresh the token first
    if (response.status === 401) {
      const refreshResponse = await request("/auth/refresh", { method: "POST" });
      if (!refreshResponse.ok) {
        const refusal = await refusalOf(refreshResponse);
        if (refusal) return { kind: "refused", reason: refusal };
        return saysSignedOut(refreshResponse)
          ? { kind: "signedOut" }
          : { kind: "unreachable" };
      }
      // Retry getting user info after refresh
      response = await request("/auth/me");
    }

    const refusal = await refusalOf(response);
    if (refusal) return { kind: "refused", reason: refusal };
    if (response.ok) return { kind: "user", user: await response.json() };
    return saysSignedOut(response) ? { kind: "signedOut" } : { kind: "unreachable" };
  } catch (error) {
    console.error("[Auth] Failed to check auth:", error);
    return { kind: "unreachable" };
  }
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return context;
};

interface AuthProviderProps {
  children: ReactNode;
}

export const AuthProvider: React.FC<AuthProviderProps> = ({ children }) => {
  const [user, setUser] = useState<User | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  /** Why Curio cannot open yet; only until the server first answered */
  const [startup, setStartup] = useState<StartupProblem | null>(null);
  const navigate = useNavigate();
  const location = useLocation();

  // The check runs when Curio opens, not on every change of page: the
  // router's navigate and location change with the page, so they are read
  // through refs
  const navigateRef = useRef(navigate);
  const pathRef = useRef(pathOf(location));
  useEffect(() => {
    navigateRef.current = navigate;
    pathRef.current = pathOf(location);
  }, [navigate, location]);

  useEffect(() => {
    let active = true;
    let latest = 0;
    let failures = 0;
    let retry: ReturnType<typeof setTimeout> | undefined;
    // Once Curio has opened, a later gap (an update) keeps the page as it is
    let answered = false;
    const notRunning = setTimeout(() => {
      if (active && !answered) setStartup((known) => known ?? { kind: "notRunning" });
    }, NOT_RUNNING_AFTER_MS);

    const checkAuth = async () => {
      clearTimeout(retry);
      const run = ++latest;
      const answer = await askServer();
      if (!active || run !== latest) return;

      if (answer.kind === "notSetUp" && !answered) {
        setStartup(answer.problem);
      }
      if (answer.kind === "unreachable" || answer.kind === "notSetUp") {
        // No answer is no sign-out: keep what is known and ask again soon
        const delay = retryDelay(failures++);
        retry = setTimeout(checkAuth, answered ? delay : Math.min(delay, OPENING_RETRY_MAX_MS));
        return;
      }
      failures = 0;
      answered = true;
      clearTimeout(notRunning);
      setStartup(null);

      if (answer.kind === "user") {
        // Back from signing in: open the page the reader asked for
        const landing = pathRef.current.split(/[?#]/)[0];
        if (LANDING_PATHS.includes(landing)) {
          const target = takeReturnTarget() ?? (landing === "/" ? null : "/");
          if (target) navigateRef.current(target, { replace: true });
        }
        setUser(answer.user);
        setToken("cookie"); // Token is in HttpOnly cookie, just set a placeholder
      } else {
        setUser(null);
        setToken(null);
        if (answer.kind === "refused") {
          navigateRef.current(`/login?error=${answer.reason}`, { replace: true });
        }
      }
      setIsLoading(false);
    };

    // Check auth state on mount; the state is only set once the server has answered
    checkAuth();

    // A sign-in completed
    const handleAuthUpdate = () => {
      checkAuth();
    };

    // The server refused to renew the session (from the API interceptor)
    const handleAuthExpired = () => {
      rememberReturnTarget(pathRef.current);
      setUser(null);
      setToken(null);
      navigateRef.current("/login");
    };

    // The account was deactivated or waits for approval (from the API interceptor)
    const handleAuthRefused = (event: Event) => {
      const reason = (event as CustomEvent<AccessRefusal>).detail;
      setUser(null);
      setToken(null);
      navigateRef.current(`/login?error=${reason}`, { replace: true });
    };

    window.addEventListener("authUpdate", handleAuthUpdate);
    window.addEventListener("authExpired", handleAuthExpired);
    window.addEventListener("authRefused", handleAuthRefused);

    return () => {
      active = false;
      clearTimeout(retry);
      clearTimeout(notRunning);
      window.removeEventListener("authUpdate", handleAuthUpdate);
      window.removeEventListener("authExpired", handleAuthExpired);
      window.removeEventListener("authRefused", handleAuthRefused);
    };
  }, []);

  const login = () => {
    // Redirect to backend OAuth login endpoint
    window.location.href = `${API_BASE}/auth/login`;
  };

  const logout = async () => {
    try {
      await fetch(`${API_BASE}/auth/logout`, {
        method: "POST",
        credentials: "include", // Include cookies
      });
    } catch (error) {
      console.error("Logout error:", error);
    } finally {
      setToken(null);
      setUser(null);
      navigate("/");
    }
  };

  return (
    <AuthContext.Provider value={{ user, token, login, logout, isLoading }}>
      {startup ? <StartupHelp problem={startup} /> : children}
    </AuthContext.Provider>
  );
};
