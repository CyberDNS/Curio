import { describe, it, expect, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import Layout from "../../components/Layout/Layout";
import * as api from "../../services/api";

vi.mock("../../services/api", () => ({ getStatus: vi.fn() }));
vi.mock("../../contexts/AuthContext", () => ({
  useAuth: () => ({ user: { id: 1 } }),
}));
// Header and navigation are not under test here
vi.mock("../../components/Layout/Header", () => ({ default: () => null }));
vi.mock("../../components/Layout/Navigation", () => ({ default: () => null }));

describe("Layout footer", () => {
  it("shows the version the backend reports", async () => {
    vi.mocked(api.getStatus).mockResolvedValue({
      waiting_articles: 0,
      failing_feeds: 0,
      ratings_delayed: false,
      operator: null,
      version: "1.10.1-dev.20261226153012",
    });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Layout>page</Layout>
      </QueryClientProvider>
    );
    const footer = screen.getByRole("contentinfo");
    expect(
      await within(footer).findByText("Curio 1.10.1-dev.20261226153012")
    ).toBeInTheDocument();
  });
});
