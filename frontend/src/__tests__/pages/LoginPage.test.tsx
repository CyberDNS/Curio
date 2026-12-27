import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import LoginPage from "../../pages/LoginPage";

vi.mock("../../contexts/AuthContext", () => ({
  useAuth: () => ({ user: null, isLoading: false, login: vi.fn() }),
}));

const renderAt = (url: string) =>
  render(
    <MemoryRouter initialEntries={[url]}>
      <LoginPage />
    </MemoryRouter>
  );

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
});
