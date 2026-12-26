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

  it("shows no error on a normal visit", () => {
    renderAt("/login");
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
