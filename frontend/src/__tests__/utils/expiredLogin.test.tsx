/**
 * An expired login, through the real axios interceptor and AuthProvider. Only
 * the network is fake: an axios adapter answers the requests, and fetch
 * answers the AuthProvider's own /auth/me check.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryClientProvider, useQuery } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes, useSearchParams } from "react-router";
import axios, {
  AxiosError,
  type AxiosAdapter,
  type AxiosResponse,
  type InternalAxiosRequestConfig,
} from "axios";
import { AuthProvider } from "../../contexts/AuthContext";
import ProtectedRoute from "../../components/Auth/ProtectedRoute";
import { createTestQueryClient } from "../../test/render";
import { buildCategory, buildFeed } from "../../test/mockData";

type Api = typeof import("../../services/api");
type Reply = { status: number; data?: unknown };

const technology = buildCategory({ name: "Technology" });
const feed = buildFeed({ title: "Tech Feed" });

/** Replies per request, in order; "GET /categories/" → [401, 200] */
let replies: Record<string, Reply[]>;
const network = vi.fn<AxiosAdapter>();

function respond(config: InternalAxiosRequestConfig): Promise<AxiosResponse> {
  const key = `${config.method?.toUpperCase()} ${config.url}`;
  const reply = replies[key]?.shift();
  if (!reply) throw new Error(`Unexpected request ${key}`);
  const response: AxiosResponse = {
    data: reply.data,
    status: reply.status,
    statusText: String(reply.status),
    headers: {},
    config,
  };
  // Let parallel requests overlap like on a real network
  return new Promise((resolve, reject) =>
    setTimeout(() => {
      if (reply.status >= 400) {
        reject(new AxiosError("Request failed", "ERR_BAD_REQUEST", config, null, response));
      } else {
        resolve(response);
      }
    }, 5)
  );
}

const requests = () =>
  network.mock.calls.map(([config]) => `${config.method?.toUpperCase()} ${config.url}`);

let api: Api;
let originalAdapter: typeof axios.defaults.adapter;

beforeEach(async () => {
  replies = {};
  network.mockReset();
  network.mockImplementation(respond);
  originalAdapter = axios.defaults.adapter;
  axios.defaults.adapter = network;
  // A fresh api module per test: the interceptor keeps its refresh state in the module
  vi.resetModules();
  api = await import("../../services/api");

  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      new Response(JSON.stringify({ id: 1, name: "Reader", email: "r@example.com" }), {
        status: 200,
      })
    )
  );
  vi.spyOn(console, "error").mockImplementation(() => {});
});

afterEach(() => {
  axios.defaults.adapter = originalAdapter;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function CategoryList() {
  const { data, isError } = useQuery({
    queryKey: ["categories"],
    queryFn: api.getCategories,
  });
  if (isError) return <p>Could not load categories</p>;
  return <ul>{data?.map((c) => <li key={c.id}>{c.name}</li>)}</ul>;
}

function renderApp() {
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter initialEntries={["/"]}>
        <AuthProvider>
          <Routes>
            <Route path="/" element={<CategoryList />} />
            <Route path="/login" element={<p>Please log in</p>} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("Expired login", () => {
  it("refreshes the session and retries the request", async () => {
    replies = {
      "GET /categories/": [{ status: 401 }, { status: 200, data: [technology] }],
      "POST /api/auth/refresh": [{ status: 200 }],
    };

    renderApp();

    expect(await screen.findByText("Technology")).toBeInTheDocument();
    expect(requests()).toEqual([
      "GET /categories/",
      "POST /api/auth/refresh",
      "GET /categories/",
    ]);
    expect(screen.queryByText("Please log in")).not.toBeInTheDocument();
  });

  it("refreshes once for requests that fail at the same time", async () => {
    replies = {
      "GET /categories/": [{ status: 401 }, { status: 200, data: [technology] }],
      "GET /feeds/": [{ status: 401 }, { status: 200, data: [feed] }],
      "POST /api/auth/refresh": [{ status: 200 }],
    };

    const [categories, feeds] = await Promise.all([api.getCategories(), api.getFeeds()]);

    expect(categories).toEqual([technology]);
    expect(feeds).toEqual([feed]);
    expect(requests().filter((r) => r.includes("refresh"))).toHaveLength(1);
  });

  it("sends the user to the login page when the refresh fails", async () => {
    replies = {
      "GET /categories/": [{ status: 401 }],
      "POST /api/auth/refresh": [{ status: 401 }],
    };

    renderApp();

    expect(await screen.findByText("Please log in")).toBeInTheDocument();
    expect(requests()).toEqual(["GET /categories/", "POST /api/auth/refresh"]);
  });

  it("fails the waiting requests too when the refresh fails", async () => {
    replies = {
      "GET /categories/": [{ status: 401 }],
      "GET /feeds/": [{ status: 401 }],
      "POST /api/auth/refresh": [{ status: 401 }],
    };
    const expired = vi.fn();
    window.addEventListener("authExpired", expired);

    const results = await Promise.allSettled([api.getCategories(), api.getFeeds()]);

    expect(results.map((r) => r.status)).toEqual(["rejected", "rejected"]);
    expect(requests().filter((r) => r.includes("refresh"))).toHaveLength(1);
    expect(expired).toHaveBeenCalledTimes(1);
    window.removeEventListener("authExpired", expired);
  });

  it.each([
    ["gets no answer", "network"],
    ["fails on the server", 502],
  ] as const)("keeps the reader signed in when the refresh %s", async (_case, reply) => {
    replies = {
      "GET /categories/": [{ status: 401 }],
      "POST /api/auth/refresh": reply === "network" ? [] : [{ status: reply }],
    };
    if (reply === "network") {
      network.mockImplementation(async (config) => {
        if (config.url?.endsWith("/auth/refresh")) {
          throw new AxiosError("Network Error", "ERR_NETWORK", config);
        }
        return respond(config);
      });
    }
    const expired = vi.fn();
    window.addEventListener("authExpired", expired);

    renderApp();

    expect(await screen.findByText("Could not load categories")).toBeInTheDocument();
    expect(requests()).toEqual(["GET /categories/", "POST /api/auth/refresh"]);
    expect(expired).not.toHaveBeenCalled();
    expect(screen.queryByText("Please log in")).not.toBeInTheDocument();
    window.removeEventListener("authExpired", expired);
  });

  it("passes other errors through without a refresh", async () => {
    replies = { "GET /categories/": [{ status: 500 }] };

    renderApp();

    expect(await screen.findByText("Could not load categories")).toBeInTheDocument();
    expect(requests()).toEqual(["GET /categories/"]);
  });

  it("checks the session on start and lands on the login page without one", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("", { status: 401 }))
    );
    replies = { "GET /categories/": [{ status: 200, data: [technology] }] };

    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <MemoryRouter initialEntries={["/"]}>
          <AuthProvider>
            <Routes>
              <Route path="/" element={<ProtectedRoute><p>Front page</p></ProtectedRoute>} />
              <Route path="/login" element={<p>Please log in</p>} />
            </Routes>
          </AuthProvider>
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect(await screen.findByText("Please log in")).toBeInTheDocument();
    expect(screen.queryByText("Front page")).not.toBeInTheDocument();
    // /auth/me, then /auth/refresh: both say the session is gone
    const urls = vi.mocked(fetch).mock.calls.map(([url]) => String(url));
    expect(urls.slice(0, 2)).toEqual(["/api/auth/me", "/api/auth/refresh"]);
  });
});

describe("Account refused by an administrator", () => {
  function renderWithLogin() {
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <MemoryRouter initialEntries={["/"]}>
          <AuthProvider>
            <Routes>
              <Route path="/" element={<CategoryList />} />
              <Route path="/login" element={<LoginProbe />} />
            </Routes>
          </AuthProvider>
        </MemoryRouter>
      </QueryClientProvider>
    );
  }

  it("leaves an open page for the login page when deactivated", async () => {
    replies = {
      "GET /categories/": [{ status: 403, data: { detail: "account_deactivated" } }],
    };

    renderWithLogin();

    expect(await screen.findByText("Login: deactivated")).toBeInTheDocument();
    // No refresh: the account itself is refused
    expect(requests()).toEqual(["GET /categories/"]);
  });

  it("is refused when the refresh says so", async () => {
    replies = {
      "GET /categories/": [{ status: 401 }],
      "POST /api/auth/refresh": [{ status: 403, data: { detail: "account_deactivated" } }],
    };

    renderWithLogin();

    expect(await screen.findByText("Login: deactivated")).toBeInTheDocument();
  });

  it("checks the account on start", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(JSON.stringify({ detail: "account_pending" }), { status: 403 })
      )
    );
    replies = { "GET /categories/": [{ status: 200, data: [] }] };

    renderWithLogin();

    expect(await screen.findByText("Login: pending")).toBeInTheDocument();
  });
});

function LoginProbe() {
  const [params] = useSearchParams();
  return <p>Login: {params.get("error")}</p>;
}
