import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import LoginPage from "../../pages/LoginPage";

const auth = vi.hoisted(() => ({
  user: null as null | { id: number; single_user?: boolean },
}));
vi.mock("../../contexts/AuthContext", () => ({
  useAuth: () => ({ user: auth.user, isLoading: false, login: vi.fn() }),
}));

const renderAt = (url: string) =>
  render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/" element={<p>The newspaper</p>} />
      </Routes>
    </MemoryRouter>
  );

beforeEach(() => {
  auth.user = null;
});

describe("LoginPage", () => {
  it("explains that the login service did not respond", () => {
    renderAt("/login?error=provider_unavailable");
    expect(screen.getByRole("alert")).toHaveTextContent("did not respond");
  });

  it("says that the account has been deactivated", () => {
    renderAt("/login?error=deactivated");
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Your account has been deactivated"
    );
  });

  it("says that the account waits for approval", () => {
    renderAt("/login?error=pending");
    expect(screen.getByRole("alert")).toHaveTextContent("waiting for approval");
  });

  it("shows no error on a normal visit", () => {
    renderAt("/login");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("leads to the newspaper in single-user mode", async () => {
    auth.user = { id: 1, single_user: true };
    renderAt("/login");
    expect(await screen.findByText("The newspaper")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Sign in/ })).toBeNull();
  });
});
