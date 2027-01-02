/**
 * What the browser shows while Curio cannot open: the real AuthProvider, with
 * only fetch answering as the server would.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { AuthProvider, NOT_RUNNING_AFTER_MS } from "../../contexts/AuthContext";
import ProtectedRoute from "../../components/Auth/ProtectedRoute";

type Reply = { status: number; body?: unknown };

/** The answer for each path; a function decides per call */
let server: Record<string, () => Reply>;

const json = ({ status, body }: Reply) =>
  new Response(body === undefined ? "" : JSON.stringify(body), { status });

const NOT_SET_UP: Reply = {
  status: 503,
  body: { detail: "Curio is not set up", code: "sign_in_not_set_up" },
};
const READER: Reply = { status: 200, body: { id: 1, name: "Reader", email: "r@example.com" } };
const BAD_GATEWAY: Reply = { status: 502 };

const setupStatus = (problem: string, missing: string[] = []): Reply => ({
  status: 200,
  body: { ready: false, problem, missing },
});

function renderCurio() {
  return render(
    <MemoryRouter initialEntries={["/"]}>
      <AuthProvider>
        <Routes>
          <Route
            path="/"
            element={
              <ProtectedRoute>
                <p>The newspaper</p>
              </ProtectedRoute>
            }
          />
          <Route path="/login" element={<p>Sign-in page</p>} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>
  );
}

const wait = (ms: number) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });

beforeEach(() => {
  vi.useFakeTimers();
  server = {};
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const path = String(url).replace(/^\/api/, "");
      const reply = server[path];
      if (!reply) throw new TypeError(`Unexpected request ${path}`);
      return json(reply());
    })
  );
  vi.spyOn(console, "error").mockImplementation(() => {});
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("Curio without a way to sign in", () => {
  it("names both ways at once, without waiting", async () => {
    server["/auth/me"] = () => NOT_SET_UP;
    server["/setup"] = () => setupStatus("no_sign_in");
    renderCurio();
    await wait(50);

    expect(screen.getByRole("heading", { name: "Choose how readers sign in" })).toBeInTheDocument();
    expect(screen.getByText("SINGLE_USER_MODE=true")).toBeInTheDocument();
    expect(screen.getByText(/never directly on the internet/)).toBeInTheDocument();
    for (const name of [
      "OAUTH_CLIENT_ID",
      "OAUTH_CLIENT_SECRET",
      "OAUTH_SERVER_METADATA_URL",
      "OAUTH_REDIRECT_URI",
    ]) {
      expect(screen.getByText(name)).toBeInTheDocument();
    }
    expect(
      screen.getByRole("link", { name: "How to set up a login provider" })
    ).toHaveAttribute("href", expect.stringContaining("#-sign-in-provider"));
    expect(screen.queryByText("missing")).not.toBeInTheDocument();
    expect(screen.queryByText("The newspaper")).not.toBeInTheDocument();
  });

  it("names the missing provider settings", async () => {
    server["/auth/me"] = () => NOT_SET_UP;
    server["/setup"] = () =>
      setupStatus("incomplete_provider", ["OAUTH_SERVER_METADATA_URL", "OAUTH_REDIRECT_URI"]);
    renderCurio();
    await wait(50);

    expect(
      screen.getByRole("heading", { name: "The login provider settings are incomplete" })
    ).toBeInTheDocument();
    expect(screen.getAllByText("missing")).toHaveLength(2);
  });

  it("goes on to the newspaper by itself after the restart", async () => {
    let chosen = false;
    server["/auth/me"] = () => (chosen ? READER : NOT_SET_UP);
    server["/setup"] = () => setupStatus("no_sign_in");
    renderCurio();
    await wait(50);
    expect(screen.getByText("Choose how readers sign in")).toBeInTheDocument();

    chosen = true;
    await wait(6_000);
    expect(screen.getByText("The newspaper")).toBeInTheDocument();
    expect(screen.queryByText("Choose how readers sign in")).not.toBeInTheDocument();
  });

  it("goes on to the sign-in page when a provider was chosen", async () => {
    let chosen = false;
    server["/auth/me"] = () => (chosen ? { status: 401 } : NOT_SET_UP);
    server["/auth/refresh"] = () => ({ status: 401 });
    server["/setup"] = () => setupStatus("no_sign_in");
    renderCurio();
    await wait(50);

    chosen = true;
    await wait(6_000);
    expect(screen.getByText("Sign-in page")).toBeInTheDocument();
  });
});

describe("Curio does not answer", () => {
  it("says so only after a normal start would be over", async () => {
    server["/auth/me"] = () => BAD_GATEWAY;
    renderCurio();

    await wait(NOT_RUNNING_AFTER_MS - 1_000);
    expect(screen.queryByText("Curio is not running yet")).not.toBeInTheDocument();

    await wait(1_000);
    expect(screen.getByText("Curio is not running yet")).toBeInTheDocument();
    expect(screen.getByText(/the container log names/)).toBeInTheDocument();
  });

  it("does not flash during a normal start", async () => {
    let up = false;
    server["/auth/me"] = () => (up ? READER : BAD_GATEWAY);
    renderCurio();
    await wait(8_000);
    up = true;
    await wait(NOT_RUNNING_AFTER_MS);
    expect(screen.getByText("The newspaper")).toBeInTheDocument();
    expect(screen.queryByText("Curio is not running yet")).not.toBeInTheDocument();
  });

  it("keeps an open page during an update", async () => {
    let updating = false;
    server["/auth/me"] = () => (updating ? BAD_GATEWAY : READER);
    renderCurio();
    await wait(50);
    expect(screen.getByText("The newspaper")).toBeInTheDocument();

    updating = true;
    server["/setup"] = () => setupStatus("no_sign_in");
    act(() => {
      window.dispatchEvent(new Event("authUpdate"));
    });
    await wait(NOT_RUNNING_AFTER_MS * 2);
    expect(screen.getByText("The newspaper")).toBeInTheDocument();
    expect(screen.queryByText("Curio is not running yet")).not.toBeInTheDocument();

    server["/auth/me"] = () => NOT_SET_UP;
    act(() => {
      window.dispatchEvent(new Event("authUpdate"));
    });
    await wait(50);
    expect(screen.getByText("The newspaper")).toBeInTheDocument();
    expect(screen.queryByText("Choose how readers sign in")).not.toBeInTheDocument();
  });
});
