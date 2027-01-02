import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import LoginPage from "../../pages/LoginPage";

const auth = vi.hoisted(() => ({
  user: null as null | { id: number; single_user?: boolean },
  login: vi.fn(),
}));
vi.mock("../../contexts/AuthContext", () => ({
  useAuth: () => ({ user: auth.user, isLoading: false, login: auth.login }),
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
  auth.login.mockClear();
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

  it("offers a plain Sign in button that starts the login, without naming a provider", async () => {
    renderAt("/login");
    expect(document.body).not.toHaveTextContent("Pocket ID");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(auth.login).toHaveBeenCalledTimes(1);
  });

  it("leads to the newspaper in single-user mode", async () => {
    auth.user = { id: 1, single_user: true };
    renderAt("/login");
    expect(await screen.findByText("The newspaper")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Sign in/ })).toBeNull();
  });
});
