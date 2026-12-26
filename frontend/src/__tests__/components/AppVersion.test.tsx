import { describe, it, expect, beforeEach, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import AppVersion from "../../components/Layout/AppVersion";
import * as api from "../../services/api";
import type { AppStatus } from "../../types";

vi.mock("../../services/api", () => ({ getStatus: vi.fn() }));

const auth = vi.hoisted(() => ({ user: { id: 1 } as { id: number } | null }));
vi.mock("../../contexts/AuthContext", () => ({
  useAuth: () => ({ user: auth.user }),
}));

const status = (version: string): AppStatus => ({
  waiting_articles: 0,
  failing_feeds: 0,
  ratings_delayed: false,
  operator: null,
  version,
});

const renderVersion = () =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <AppVersion />
    </QueryClientProvider>
  );

describe("AppVersion", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    auth.user = { id: 1 };
  });

  it("shows the version the backend reports", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(status("1.10.0"));
    renderVersion();
    expect(await screen.findByText("Curio 1.10.0")).toBeInTheDocument();
  });

  it("shows the full dev version of a dev build", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(
      status("1.10.1-dev.20261226153012")
    );
    renderVersion();
    expect(
      await screen.findByText("Curio 1.10.1-dev.20261226153012")
    ).toBeInTheDocument();
  });

  it("shows nothing to a signed-out visitor", () => {
    auth.user = null;
    const { container } = renderVersion();
    expect(api.getStatus).not.toHaveBeenCalled();
    expect(container).toBeEmptyDOMElement();
  });
});
