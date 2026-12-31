import React, {
  createContext,
  useContext,
  useState,
  useEffect,
  ReactNode,
} from "react";
import { useNavigate } from "react-router";
import { accessRefusal, type AccessRefusal } from "../services/api";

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
  const navigate = useNavigate();

  // Function to check and load auth state from cookie
  const checkAuth = React.useCallback(async () => {
    try {
      const API_BASE = import.meta.env.VITE_API_URL || "/api";

      // First try to get user info
      let response = await fetch(`${API_BASE}/auth/me`, {
        credentials: "include", // Include cookies
      });


      // If 401, try to refresh the token first
      if (response.status === 401) {
        const refreshResponse = await fetch(`${API_BASE}/auth/refresh`, {
          method: "POST",
          credentials: "include",
        });


        if (refreshResponse.ok) {
          // Retry getting user info after refresh
          response = await fetch(`${API_BASE}/auth/me`, {
            credentials: "include",
          });
        } else {
          response = refreshResponse;
        }
      }

      const refusal = await refusalOf(response);
      if (refusal) {
        setUser(null);
        setToken(null);
        navigate(`/login?error=${refusal}`, { replace: true });
      } else if (response.ok) {
        const userData = await response.json();
        setUser(userData);
        setToken("cookie"); // Token is in HttpOnly cookie, just set a placeholder
      } else {
        setUser(null);
        setToken(null);
      }
    } catch (error) {
      console.error("[Auth] Failed to check auth:", error);
      setUser(null);
      setToken(null);
    } finally {
      setIsLoading(false);
    }
  }, [navigate]);

  useEffect(() => {
    // Check auth state on mount; the state is only set once the server has answered
    // eslint-disable-next-line react-hooks/set-state-in-effect
    checkAuth();

    // Listen for custom auth update events
    const handleAuthUpdate = () => {
      checkAuth();
    };

    // Listen for auth expired events (from API interceptor when refresh fails)
    const handleAuthExpired = () => {
      setUser(null);
      setToken(null);
      navigate("/login");
    };

    // The account was deactivated or waits for approval (from the API interceptor)
    const handleAuthRefused = (event: Event) => {
      const reason = (event as CustomEvent<AccessRefusal>).detail;
      setUser(null);
      setToken(null);
      navigate(`/login?error=${reason}`, { replace: true });
    };

    window.addEventListener("authUpdate", handleAuthUpdate);
    window.addEventListener("authExpired", handleAuthExpired);
    window.addEventListener("authRefused", handleAuthRefused);

    return () => {
      window.removeEventListener(
        "authUpdate",
        handleAuthUpdate
      );
      window.removeEventListener(
        "authExpired",
        handleAuthExpired
      );
      window.removeEventListener("authRefused", handleAuthRefused);
    };
  }, [checkAuth, navigate]);

  const login = () => {
    // Redirect to backend OAuth login endpoint
    const API_BASE = import.meta.env.VITE_API_URL || "/api";
    window.location.href = `${API_BASE}/auth/login`;
  };

  const logout = async () => {
    try {
      const API_BASE = import.meta.env.VITE_API_URL || "/api";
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
      {children}
    </AuthContext.Provider>
  );
};
