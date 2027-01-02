/**
 * Every change of page ends on the page asked for, with its articles: the
 * sign-in is checked once when Curio opens, a failed connection signs nobody
 * out, the reader comes back to the asked page after signing in again, and a
 * page without articles asks again by itself.
 *
 * The real AuthProvider answers from a fake fetch; the api module is mocked.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { useEffect } from "react";
import { act, render, screen, waitFor } from "@testing-library/react";
import { QueryClientProvider } from "@tanstack/react-query";
import {
  MemoryRouter,
  Route,
  Routes,
  useLocation,
  useNavigate,
  type NavigateFunction,
} from "react-router";
import { AuthProvider } from "../../contexts/AuthContext";
import { NewspaperProvider } from "../../contexts/NewspaperContext";
import ProtectedRoute from "../../components/Auth/ProtectedRoute";
import HomePage from "../../pages/HomePage";
import CategoryPage from "../../pages/CategoryPage";
import AllArticlesPage from "../../pages/AllArticlesPage";
import SavedArticlesPage from "../../pages/SavedArticlesPage";
import LoginPage from "../../pages/LoginPage";
import AuthCallbackPage from "../../pages/AuthCallbackPage";
import * as api from "../../services/api";
import {
  isSafeReturnTarget,
  rememberReturnTarget,
} from "../../services/returnTarget";
import { createTestQueryClient } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import {
  buildArticle,
  buildCategory,
  buildNewspaper,
  buildSavedArticle,
} from "../../test/mockData";

vi.mock("../../services/api");

const world = buildCategory({ id: 1, name: "World", slug: "world" });
const science = buildCategory({ id: 2, name: "Science", slug: "science" });
const paper = buildNewspaper({ id: 5 });

const sectionArticles: Record<string, string> = {
  today: "Front page story",
  world: "World story",
  science: "Science story",
};

/** Replies of the sign-in server, in order; a string is a network failure */
type AuthReply = number | "network";
let authReplies: Record<string, AuthReply[]>;

function authServer() {
  return vi.fn(async (url: string | URL | Request) => {
    const path = String(url).replace("/api", "");
    const reply = authReplies[path]?.shift() ?? (path === "/auth/me" ? 200 : 401);
    if (reply === "network") throw new TypeError("Failed to fetch");
    const body =
      reply === 200
        ? JSON.stringify({ id: 1, name: "Reader", email: "reader@example.com" })
        : "";
    return new Response(body, { status: reply });
  });
}

const authChecks = () =>
  vi
    .mocked(fetch)
    .mock.calls.filter(([url]) => String(url).endsWith("/auth/me")).length;

let navigateTo: NavigateFunction;

function Probe() {
  const navigate = useNavigate();
  useEffect(() => {
    navigateTo = navigate;
  }, [navigate]);
  const location = useLocation();
  return (
    <p data-testid="location">
      {location.pathname}
      {location.search}
    </p>
  );
}

function renderApp(route: string) {
  return render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter initialEntries={[route]}>
        <AuthProvider>
          <NewspaperProvider>
            <Probe />
            <Routes>
              <Route path="/login" element={<LoginPage />} />
              <Route path="/auth/callback" element={<AuthCallbackPage />} />
              <Route
                path="/*"
                element={
                  <ProtectedRoute>
                    <Routes>
                      <Route path="/" element={<HomePage />} />
                      <Route path="/category/:slug" element={<CategoryPage />} />
                      <Route path="/all" element={<AllArticlesPage />} />
                      <Route path="/saved" element={<SavedArticlesPage />} />
                    </Routes>
                  </ProtectedRoute>
                }
              />
            </Routes>
          </NewspaperProvider>
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

const location = () => screen.getByTestId("location").textContent;

beforeEach(() => {
  vi.clearAllMocks();
  // Also forgets answers a test queued and did not use
  for (const call of Object.values(api)) {
    if (vi.isMockFunction(call)) call.mockReset();
  }
  localStorage.clear();
  sessionStorage.clear();
  mockApiDefaults();
  authReplies = {};
  vi.stubGlobal("fetch", authServer());
  vi.spyOn(console, "error").mockImplementation(() => {});

  vi.mocked(api.getCategories).mockResolvedValue([world, science]);
  vi.mocked(api.getTodayNewspaper).mockResolvedValue(paper);
  vi.mocked(api.getNewspaperArticles).mockImplementation(async (_id, section) => [
    buildArticle({ llm_title: sectionArticles[section ?? "today"] }),
  ]);
  vi.mocked(api.getArticles).mockResolvedValue([
    buildArticle({ llm_title: "Archived story" }),
  ]);
  vi.mocked(api.getSavedArticles).mockResolvedValue([
    buildSavedArticle(buildArticle({ llm_title: "Kept story" })),
  ]);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("Checking the sign-in", () => {
  it("checks once when Curio opens, not on a change of page", async () => {
    renderApp("/");
    expect(await screen.findByText("Front page story")).toBeInTheDocument();

    act(() => navigateTo("/category/world"));
    expect(await screen.findByText("World story")).toBeInTheDocument();
    act(() => navigateTo("/all"));
    expect((await screen.findAllByText("Archived story")).length).toBeGreaterThan(0);
    act(() => navigateTo("/category/science"));
    expect(await screen.findByText("Science story")).toBeInTheDocument();

    expect(authChecks()).toBe(1);
  });

  it("opens the section when one check fails for lack of a connection", async () => {
    authReplies = { "/auth/me": ["network"] };

    renderApp("/category/world");

    expect(await screen.findByText("World story", {}, { timeout: 4000 })).toBeInTheDocument();
    expect(location()).toBe("/category/world");
    expect(screen.queryByRole("button", { name: "Sign in" })).not.toBeInTheDocument();
    expect(authChecks()).toBe(2);
  });

  it("signs nobody out when the server fails or the refresh gets no answer", async () => {
    authReplies = {
      "/auth/me": [502, 401],
      "/auth/refresh": ["network", 200],
    };

    renderApp("/category/world");

    expect(
      await screen.findByText("World story", {}, { timeout: 8000 })
    ).toBeInTheDocument();
    expect(location()).toBe("/category/world");
  }, 10_000);

  it("signs out only when the server says so, and comes back to the page asked for", async () => {
    authReplies = { "/auth/me": [401], "/auth/refresh": [401] };

    const { unmount } = renderApp("/category/world?view=list");

    expect(await screen.findByRole("button", { name: "Sign in" })).toBeInTheDocument();
    unmount();

    // The login provider sends the reader to the front page of a fresh Curio
    renderApp("/");

    expect(await screen.findByText("World story")).toBeInTheDocument();
    expect(location()).toBe("/category/world?view=list");
    expect(screen.queryByText("Front page story")).not.toBeInTheDocument();
  });

  it("comes back to the page asked for through the sign-in callback", async () => {
    rememberReturnTarget("/category/science");

    renderApp("/auth/callback");

    expect(await screen.findByText("Science story")).toBeInTheDocument();
    expect(location()).toBe("/category/science");
  });

  it("sends a reader who is signed in away from the login page to the page asked for", async () => {
    renderApp("/");
    await screen.findByText("Front page story");

    rememberReturnTarget("/saved");
    act(() => navigateTo("/login"));

    expect(await screen.findByText("Kept story")).toBeInTheDocument();
    expect(location()).toBe("/saved");
  });

  it("remembers the open page when the session runs out while reading", async () => {
    renderApp("/category/world");
    await screen.findByText("World story");

    act(() => {
      window.dispatchEvent(new Event("authExpired"));
    });
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeInTheDocument();

    // Signing in again leads back through the front page
    act(() => navigateTo("/"));
    window.dispatchEvent(new Event("authUpdate"));
    expect(await screen.findByText("World story")).toBeInTheDocument();
    expect(location()).toBe("/category/world");
  });

  it("never comes back to another site", async () => {
    sessionStorage.setItem("curio.returnTo", "//elsewhere.example/phish");

    renderApp("/");

    expect(await screen.findByText("Front page story")).toBeInTheDocument();
    expect(location()).toBe("/");
  });

  it("takes only paths inside Curio as a page to come back to", () => {
    expect(isSafeReturnTarget("/category/world?view=list")).toBe(true);
    expect(isSafeReturnTarget("https://elsewhere.example/")).toBe(false);
    expect(isSafeReturnTarget("//elsewhere.example/")).toBe(false);
    expect(isSafeReturnTarget("/\\elsewhere.example/")).toBe(false);
    expect(isSafeReturnTarget("/login")).toBe(false);
    expect(isSafeReturnTarget("/auth/callback")).toBe(false);
    expect(isSafeReturnTarget(null)).toBe(false);
  });
});

describe("A page without articles", () => {
  const offline = () => Object.assign(new Error("Network Error"), { code: "ERR_NETWORK" });

  it("asks again when the edition does not come, and shows no empty section meanwhile", async () => {
    vi.mocked(api.getTodayNewspaper).mockRejectedValueOnce(offline());

    renderApp("/category/world");

    expect(await screen.findByText("World story", {}, { timeout: 4000 })).toBeInTheDocument();
    expect(
      vi.mocked(api.getTodayNewspaper).mock.calls.filter(([fresh]) => fresh)
    ).toHaveLength(2);
  });

  it("keeps asking after the quick retries, until the edition comes", async () => {
    vi.useFakeTimers({
      shouldAdvanceTime: true,
      toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"],
    });
    vi.mocked(api.getTodayNewspaper)
      .mockRejectedValueOnce(offline())
      .mockRejectedValueOnce(offline())
      .mockRejectedValueOnce(offline())
      .mockRejectedValueOnce(offline());

    const editionRequests = () =>
      vi.mocked(api.getTodayNewspaper).mock.calls.filter(([fresh]) => fresh).length;
    /** Lets the page's clock run on, a second at a time */
    const wait = async (ms: number) => {
      for (let passed = 0; passed < ms; passed += 1000) {
        await act(() => vi.advanceTimersByTimeAsync(1000));
      }
    };

    renderApp("/category/world");
    await waitFor(() => expect(editionRequests()).toBe(1));

    // The quick retries: 1 s, 2 s, 4 s
    await wait(8000);
    expect(editionRequests()).toBe(4);
    expect(screen.queryByText("No articles in this section.")).not.toBeInTheDocument();
    expect(screen.queryByText("World story")).not.toBeInTheDocument();

    // Then the page asks again by itself
    await wait(16_000);
    expect(await screen.findByText("World story")).toBeInTheDocument();
    expect(editionRequests()).toBe(5);
  });

  it("asks again when the section's articles fail", async () => {
    vi.mocked(api.getNewspaperArticles).mockRejectedValueOnce(offline());

    renderApp("/category/world");

    expect(await screen.findByText("World story", {}, { timeout: 4000 })).toBeInTheDocument();
    expect(screen.queryByText("No articles in this section.")).not.toBeInTheDocument();
  });

  it("asks again by itself when a section came without articles", async () => {
    vi.useFakeTimers({
      shouldAdvanceTime: true,
      toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"],
    });
    vi.mocked(api.getNewspaperArticles).mockResolvedValueOnce([]);

    renderApp("/category/world");
    expect(await screen.findByText("No articles in this section.")).toBeInTheDocument();

    await act(() => vi.advanceTimersByTimeAsync(20_000));
    expect(await screen.findByText("World story")).toBeInTheDocument();
  });
});

describe("Many changes of page in a row", () => {
  it("each ends on the page asked for, with its articles", async () => {
    const pages: Array<[string, string]> = [
      ["/category/world", "World story"],
      ["/", "Front page story"],
      ["/category/science", "Science story"],
      ["/all", "Archived story"],
      ["/saved", "Kept story"],
    ];
    // Now and then the network drops a sign-in check or an edition request
    authReplies = { "/auth/me": ["network"] };
    let editions = 0;
    vi.mocked(api.getTodayNewspaper).mockImplementation(async () => {
      if (++editions % 17 === 0) throw new Error("Network Error");
      return paper;
    });

    renderApp("/");
    await screen.findByText("Front page story", {}, { timeout: 4000 });

    for (let step = 0; step < 300; step++) {
      const [path, text] = pages[step % pages.length];
      act(() => navigateTo(path));
      await waitFor(
        () => {
          expect(location()).toBe(path);
          expect(screen.getAllByText(text).length).toBeGreaterThan(0);
        },
        { timeout: 4000 }
      );
    }
    expect(authChecks()).toBe(2);
  }, 120_000);
});
