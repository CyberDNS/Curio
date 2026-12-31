import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import Header from "../../components/Layout/Header";

const auth = vi.hoisted(() => ({
  user: null as null | { id: number; name: string; single_user?: boolean },
}));

vi.mock("../../services/api", () => ({
  getSetting: vi.fn().mockResolvedValue(null),
  getAvailableNewspaperDates: vi.fn().mockResolvedValue([]),
}));
vi.mock("../../contexts/AuthContext", () => ({
  useAuth: () => ({ user: auth.user, login: vi.fn(), logout: vi.fn() }),
}));
vi.mock("../../contexts/NewspaperContext", () => ({
  useNewspaper: () => ({
    selectedDate: new Date(),
    setSelectedDate: vi.fn(),
    followsToday: true,
  }),
}));
vi.mock("../../components/DatePicker/NewspaperDateHeader", () => ({
  default: () => null,
}));

const renderHeader = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <Header />
      </MemoryRouter>
    </QueryClientProvider>
  );

describe("Header sign-out", () => {
  beforeEach(() => {
    auth.user = null;
  });

  it("shows the reader and Logout with sign-in", () => {
    auth.user = { id: 1, name: "Ada" };
    renderHeader();
    expect(screen.getByText("Ada")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Logout/ })).toBeInTheDocument();
  });

  it("has no sign-out and no user name in single-user mode", () => {
    auth.user = { id: 1, name: "Reader", single_user: true };
    renderHeader();
    expect(screen.queryByText("Reader")).toBeNull();
    expect(screen.queryByRole("button", { name: /Logout|Login/ })).toBeNull();
    expect(screen.getByRole("link", { name: /Settings/ })).toBeInTheDocument();
  });
});
