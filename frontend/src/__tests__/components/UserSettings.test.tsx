import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import UserSettings from "../../components/Settings/UserSettings";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import type { AdminUser } from "../../types";

vi.mock("../../services/api");

const admin: AdminUser = {
  id: 1,
  name: "Admin",
  email: "admin@example.com",
  state: "active",
  is_admin: true,
  is_me: true,
  created_at: "2026-01-01T10:00:00",
  last_login: new Date().toISOString(),
};
const reader: AdminUser = {
  ...admin,
  id: 2,
  name: "Reader",
  email: "reader@example.com",
  is_admin: false,
  is_me: false,
  last_login: null,
};
const newcomer: AdminUser = {
  ...reader,
  id: 3,
  name: "Newcomer",
  email: "new@example.com",
  state: "pending",
};

let users: AdminUser[];
let confirmSpy: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  vi.clearAllMocks();
  users = [admin, reader, newcomer];
  vi.mocked(api.getAdminUsers).mockImplementation(async () => users);
  vi.mocked(api.getSignupMode).mockResolvedValue("open");
  confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
});

afterEach(() => confirmSpy.mockRestore());

const card = async (name: string) =>
  within(await screen.findByRole("listitem", { name }));

describe("Users tab", () => {
  it("lists users with their state and last sign-in", async () => {
    renderPage(<UserSettings />);
    const me = await card("Admin");
    expect(me.getByText("Administrator")).toBeInTheDocument();
    expect(me.getByText("(you)")).toBeInTheDocument();
    expect(me.queryByRole("button")).toBeNull();
    expect((await card("Reader")).getByText("Never")).toBeInTheDocument();
    expect((await card("Newcomer")).getByText("Waiting for approval")).toBeInTheDocument();
  });

  it("deletes a user only after a confirmation that names them", async () => {
    vi.mocked(api.deleteUser).mockImplementation(async (id) => {
      users = users.filter((u) => u.id !== id);
      return { message: "Deleted", details: {} };
    });
    const { user } = renderPage(<UserSettings />);

    confirmSpy.mockReturnValueOnce(false);
    await user.click((await card("Reader")).getByRole("button", { name: "Delete" }));
    expect(confirmSpy.mock.calls[0][0]).toContain("Reader (reader@example.com)");
    expect(api.deleteUser).not.toHaveBeenCalled();

    await user.click((await card("Reader")).getByRole("button", { name: "Delete" }));
    expect(vi.mocked(api.deleteUser).mock.calls[0][0]).toBe(2);
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Deleted Reader and all their data"
    );
    expect(screen.queryByRole("listitem", { name: "Reader" })).toBeNull();
  });

  it("approves a waiting user and deactivates an active one", async () => {
    vi.mocked(api.setUserState).mockImplementation(async (id, action) => {
      const state = action === "deactivate" ? "deactivated" : "active";
      users = users.map((u) => (u.id === id ? { ...u, state } : u));
      return users.find((u) => u.id === id)!;
    });
    const { user } = renderPage(<UserSettings />);

    await user.click((await card("Newcomer")).getByRole("button", { name: "Approve" }));
    expect(vi.mocked(api.setUserState).mock.calls[0]).toEqual([3, "approve"]);

    await user.click((await card("Reader")).getByRole("button", { name: "Deactivate" }));
    expect(vi.mocked(api.setUserState).mock.calls[1]).toEqual([2, "deactivate"]);
    expect(
      await (await card("Reader")).findByRole("button", { name: "Reactivate" })
    ).toBeInTheDocument();
  });

  it("chooses who may sign up", async () => {
    vi.mocked(api.setSignupMode).mockImplementation(async (mode) => mode);
    const { user } = renderPage(<UserSettings />);
    await user.click(await screen.findByRole("radio", { name: /Only users I approve/ }));
    expect(vi.mocked(api.setSignupMode).mock.calls[0][0]).toBe("approval");
    expect(screen.getByRole("radio", { name: /Only users I approve/ })).toBeChecked();
  });

  it("shows what an instance action did", async () => {
    vi.mocked(api.runInstanceAction).mockResolvedValue({
      message: "Deleted 4 articles older than 8 days and 2 images",
      details: {},
    });
    const { user } = renderPage(<UserSettings />);
    await user.click(
      await screen.findByRole("button", { name: "Clean up old articles and images now" })
    );
    expect(vi.mocked(api.runInstanceAction).mock.calls[0][0]).toBe("cleanup");
    expect(await screen.findByText(/Deleted 4 articles/)).toBeInTheDocument();
  });
});
