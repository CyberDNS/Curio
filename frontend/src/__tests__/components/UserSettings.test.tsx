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
  ai_usage: {
    articles_today: 0,
    tokens_today: 0,
    articles_30_days: 0,
    tokens_30_days: 0,
  },
  ai_limit: { mode: "default", value: null, effective: null },
};
const reader: AdminUser = {
  ...admin,
  id: 2,
  name: "Reader",
  email: "reader@example.com",
  is_admin: false,
  is_me: false,
  last_login: null,
  ai_usage: {
    articles_today: 12,
    tokens_today: 34500,
    articles_30_days: 210,
    tokens_30_days: 1_200_000,
  },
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
  vi.mocked(api.getDefaultAILimit).mockResolvedValue(null);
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
    expect(me.queryByRole("button", { name: /Delete|Deactivate/ })).toBeNull();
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

  it("shows each user's AI use and limit", async () => {
    renderPage(<UserSettings />);
    const r = await card("Reader");
    expect(r.getByText("12 articles · 34.5K tokens")).toBeInTheDocument();
    expect(r.getByText("210 articles · 1.2M tokens")).toBeInTheDocument();
    expect(r.getByText("Default (no limit)")).toBeInTheDocument();
  });

  it("sets the default daily AI limit", async () => {
    vi.mocked(api.setDefaultAILimit).mockImplementation(async (limit) => limit);
    const { user } = renderPage(<UserSettings />);

    const field = await screen.findByRole("spinbutton", {
      name: "Articles per user and day",
    });
    await user.type(field, "2");
    await user.click(screen.getByRole("button", { name: "Save limit" }));

    expect(vi.mocked(api.setDefaultAILimit).mock.calls[0][0]).toBe(2);
    expect(
      await screen.findByText("Saved: at most 2 articles per user and day.")
    ).toBeInTheDocument();
    expect(
      screen.getByRole("radio", { name: /At most/ })
    ).toBeChecked();

    await user.click(screen.getByRole("radio", { name: "No limit" }));
    await user.click(screen.getByRole("button", { name: "Save limit" }));
    expect(vi.mocked(api.setDefaultAILimit).mock.calls[1][0]).toBeNull();
  });

  it("gives a single user their own limit", async () => {
    vi.mocked(api.setUserAILimit).mockImplementation(async (id, limit) => {
      users = users.map((u) =>
        u.id === id
          ? { ...u, ai_limit: { ...limit, effective: limit.value } }
          : u
      );
      return users.find((u) => u.id === id)!;
    });
    const { user } = renderPage(<UserSettings />);

    await user.click(
      (await card("Reader")).getByRole("button", {
        name: "Change the daily AI limit of Reader",
      })
    );
    await user.selectOptions(
      screen.getByRole("combobox", { name: "Daily AI limit of Reader" }),
      "own"
    );
    await user.type(screen.getByRole("spinbutton", { name: "Articles per day" }), "5");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(vi.mocked(api.setUserAILimit).mock.calls[0]).toEqual([
      2,
      { mode: "own", value: 5 },
    ]);
    expect(await (await card("Reader")).findByText("5 articles a day")).toBeInTheDocument();
    expect(screen.queryByRole("combobox")).toBeNull();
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

  it("in single-user mode shows only a note, the AI limit and the instance actions", async () => {
    renderPage(<UserSettings singleUser />);
    const note = await screen.findByRole("region", { name: "Single-user mode" });
    expect(note).toHaveTextContent("can read and change everything");
    expect(note).toHaveTextContent("not directly on the internet");
    expect(screen.getByRole("heading", { name: "Daily AI limit" })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Fetch and process all feeds now" })
    ).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Who may sign up" })).toBeNull();
    expect(screen.queryByRole("listitem")).toBeNull();
    expect(screen.queryByText(/a user can get an exception/)).toBeNull();
    expect(api.getAdminUsers).not.toHaveBeenCalled();
    expect(api.getSignupMode).not.toHaveBeenCalled();
  });

  it("shows no single-user note with sign-in", async () => {
    renderPage(<UserSettings />);
    await card("Admin");
    expect(screen.queryByRole("region", { name: "Single-user mode" })).toBeNull();
  });
});
