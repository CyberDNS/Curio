import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import SettingsPage from "../../pages/SettingsPage";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import { buildCategory, buildFeed } from "../../test/mockData";
import type { Category, Feed, Learned, UserSettings } from "../../types";

vi.mock("../../services/api");

const auth = vi.hoisted(() => ({ isAdmin: false }));
vi.mock("../../contexts/AuthContext", () => ({
  useAuth: () => ({ user: { id: 1, name: "Reader", is_admin: auth.isAdmin } }),
}));

/** The first argument of the first call; mutations pass a second, internal one */
const firstArg = (fn: unknown) => vi.mocked(fn as (...a: unknown[]) => unknown).mock.calls[0][0];

let confirmSpy: ReturnType<typeof vi.spyOn>;
let alertSpy: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  vi.clearAllMocks();
  auth.isAdmin = false;
  mockApiDefaults();
  confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
  alertSpy = vi.spyOn(window, "alert").mockImplementation(() => {});
});

afterEach(() => {
  confirmSpy.mockRestore();
  alertSpy.mockRestore();
});

async function openSettings(tab?: string) {
  const view = renderPage(<SettingsPage />, { route: "/settings" });
  if (tab) await view.user.click(screen.getByRole("button", { name: tab }));
  return view;
}

describe("Feeds", () => {
  let feeds: Feed[];
  const feedBox = (title: string) =>
    within(screen.getByRole("heading", { name: title }).closest("div.border") as HTMLElement);

  beforeEach(() => {
    feeds = [
      buildFeed({ id: 1, title: "Tech Feed", source_title: "Tech Source" }),
      buildFeed({
        id: 2,
        title: "Broken Feed",
        failing_since: new Date(Date.now() - 3 * 86400000).toISOString(),
        last_error: "Connection refused",
      }),
    ];
    vi.mocked(api.getFeeds).mockImplementation(async () => feeds);
  });

  it("adds a feed", async () => {
    vi.mocked(api.discoverSources).mockResolvedValue({
      status: "found",
      message: "",
      offers: [
        {
          kind: "rss",
          url: "https://world.example/rss",
          title: "World News",
          article_count: 12,
          latest: [],
          already_added: false,
        },
      ],
    });
    vi.mocked(api.createFeed).mockImplementation(async (feed) => {
      const created = buildFeed({ id: 3, title: "World News", url: feed.url });
      feeds = [...feeds, created];
      return created;
    });
    const { user } = await openSettings();
    await screen.findByText("Tech Feed");

    await user.click(screen.getByRole("button", { name: "Add Source" }));
    await user.type(screen.getByLabelText("Site or feed address *"), "https://world.example/rss");
    await user.click(screen.getByRole("button", { name: "Find sources" }));
    await user.type(await screen.findByPlaceholderText("New York Times"), "World Times");
    await user.click(screen.getByRole("button", { name: "Add source" }));

    await waitFor(() => expect(api.createFeed).toHaveBeenCalled());
    expect(firstArg(api.createFeed)).toEqual({
      url: "https://world.example/rss",
      source_type: "rss",
      title: "World News",
      source_title: "World Times",
    });
    expect(await screen.findByRole("heading", { name: "World News" })).toBeInTheDocument();
    expect(screen.queryByText("Add a Source")).not.toBeInTheDocument();
  });

  it("edits a feed and turns it off", async () => {
    vi.mocked(api.updateFeed).mockImplementation(async (id, update) => {
      feeds = feeds.map((f) => (f.id === id ? { ...f, ...update } : f));
      return feeds.find((f) => f.id === id)!;
    });
    const { user } = await openSettings();
    await screen.findByText("Tech Feed");

    await user.click(feedBox("Tech Feed").getByTitle("Edit feed"));
    const form = within(screen.getByText("Edit Feed").closest("form")!);
    const sourceTitle = form.getByPlaceholderText("New York Times");
    await user.clear(sourceTitle);
    await user.type(sourceTitle, "Renamed Source");
    await user.click(form.getByRole("checkbox", { name: "Active" }));
    await user.click(form.getByRole("button", { name: "Save Changes" }));

    await waitFor(() =>
      expect(api.updateFeed).toHaveBeenCalledWith(
        1,
        expect.objectContaining({
          url: feeds[0].url,
          source_title: "Renamed Source",
          is_active: false,
        })
      )
    );
    expect(await screen.findByText("Inactive")).toBeInTheDocument();
    expect(feedBox("Tech Feed").getByText("Source: Renamed Source")).toBeInTheDocument();
  });

  it("deletes a feed", async () => {
    vi.mocked(api.deleteFeed).mockImplementation(async (id) => {
      feeds = feeds.filter((f) => f.id !== id);
    });
    const { user } = await openSettings();
    await screen.findByText("Tech Feed");

    await user.click(feedBox("Tech Feed").getByTitle("Delete feed"));

    expect(confirmSpy).toHaveBeenCalledWith('Delete feed "Tech Feed"?');
    await waitFor(() => expect(firstArg(api.deleteFeed)).toBe(1));
    await waitFor(() => expect(screen.queryByText("Tech Feed")).not.toBeInTheDocument());
  });

  it("shows a broken feed as broken", async () => {
    await openSettings();
    await screen.findByText("Broken Feed");

    const health = feedBox("Broken Feed").getByRole("status");
    expect(health).toHaveTextContent(/Failing for 3 days: Connection refused/);
    expect(feedBox("Tech Feed").queryByRole("status")).not.toBeInTheDocument();
  });
});

describe("Categories", () => {
  let categories: Category[];
  const categoryRow = (name: string) =>
    screen.getByRole("heading", { name }).closest("[draggable]") as HTMLElement;
  /** The row's buttons: drag handle, edit, delete */
  const rowButtons = (name: string) => within(categoryRow(name)).getAllByRole("button");
  const shownOrder = () =>
    screen.getAllByRole("heading", { level: 4 }).map((h) => h.textContent);

  beforeEach(() => {
    categories = [
      buildCategory({ id: 1, name: "Technology", slug: "technology", description: "Tech" }),
      buildCategory({ id: 2, name: "Science", slug: "science", description: null }),
      buildCategory({ id: 3, name: "Politics", slug: "politics", description: null }),
    ];
    vi.mocked(api.getCategories).mockImplementation(async () => categories);
  });

  it("adds a category with a slug made from its name", async () => {
    vi.mocked(api.createCategory).mockImplementation(async (category) => {
      const created = buildCategory({ id: 4, ...category });
      categories = [...categories, created];
      return created;
    });
    const { user } = await openSettings("Categories");
    await screen.findByText("Technology");

    await user.click(screen.getByRole("button", { name: "Add Category" }));
    await user.type(screen.getByPlaceholderText("Technology"), "Sports News");
    expect(screen.getByPlaceholderText("technology")).toHaveValue("sports-news");
    await user.type(
      screen.getByPlaceholderText("Helps the AI classify articles into this category..."),
      "Games and matches"
    );
    await user.click(screen.getAllByRole("button", { name: "Add Category" })[1]);

    await waitFor(() => expect(api.createCategory).toHaveBeenCalled());
    expect(firstArg(api.createCategory)).toEqual({
      name: "Sports News",
      slug: "sports-news",
      description: "Games and matches",
    });
    expect(await screen.findByRole("heading", { name: "Sports News" })).toBeInTheDocument();
  });

  it("edits a category", async () => {
    vi.mocked(api.updateCategory).mockImplementation(async (id, update) => {
      categories = categories.map((c) => (c.id === id ? { ...c, ...update } : c));
      return categories.find((c) => c.id === id)!;
    });
    const { user } = await openSettings("Categories");
    await screen.findByText("Science");

    await user.click(rowButtons("Science")[1]);
    const form = within(screen.getByText("Edit Category").closest("form")!);
    const [name] = form.getAllByRole("textbox");
    await user.clear(name);
    await user.type(name, "Natural Science");
    await user.click(form.getByRole("button", { name: "Save Changes" }));

    await waitFor(() =>
      expect(api.updateCategory).toHaveBeenCalledWith(2, {
        name: "Natural Science",
        slug: "natural-science",
        description: null,
      })
    );
    expect(await screen.findByRole("heading", { name: "Natural Science" })).toBeInTheDocument();
    expect(screen.queryByText("Edit Category")).not.toBeInTheDocument();
  });

  it("reorders categories by drag and drop", async () => {
    vi.mocked(api.reorderCategories).mockImplementation(async (ids) => {
      categories = ids.map((id) => categories.find((c) => c.id === id)!);
      return categories;
    });
    await openSettings("Categories");
    await screen.findByText("Technology");
    expect(shownOrder()).toEqual(["Technology", "Science", "Politics"]);

    fireEvent.dragStart(categoryRow("Technology"));
    fireEvent.dragOver(categoryRow("Politics"));
    fireEvent.dragEnd(categoryRow("Technology"));

    await waitFor(() => expect(api.reorderCategories).toHaveBeenCalled());
    expect(firstArg(api.reorderCategories)).toEqual([2, 3, 1]);
    await waitFor(() =>
      expect(shownOrder()).toEqual(["Science", "Politics", "Technology"])
    );
  });

  it("does not reorder when a category is dropped on itself", async () => {
    await openSettings("Categories");
    await screen.findByText("Technology");

    fireEvent.dragStart(categoryRow("Science"));
    fireEvent.dragOver(categoryRow("Science"));
    fireEvent.dragEnd(categoryRow("Science"));

    expect(api.reorderCategories).not.toHaveBeenCalled();
  });

  it("deletes a category", async () => {
    vi.mocked(api.deleteCategory).mockImplementation(async (id) => {
      categories = categories.filter((c) => c.id !== id);
    });
    const { user } = await openSettings("Categories");
    await screen.findByText("Politics");

    await user.click(rowButtons("Politics")[2]);

    expect(confirmSpy).toHaveBeenCalledWith('Delete category "Politics"?');
    await waitFor(() => expect(firstArg(api.deleteCategory)).toBe(3));
    await waitFor(() =>
      expect(screen.queryByRole("heading", { name: "Politics" })).not.toBeInTheDocument()
    );
  });
});

describe("User settings", () => {
  const setting = (key: string, value: string): UserSettings => ({
    id: 1,
    key,
    value,
    created_at: "2026-01-01T00:00:00",
    updated_at: "2026-01-01T00:00:00",
  });

  beforeEach(() => {
    vi.mocked(api.getSetting).mockImplementation(async (key) => {
      if (key === "llm_selection_prompt") return setting(key, "I like rockets.");
      if (key === "newspaper_title") return setting(key, "Daily Rocket");
      throw new Error("not set");
    });
    vi.mocked(api.createOrUpdateSetting).mockImplementation(async (s) => setting(s.key, s.value));
  });

  it("saves the reader's interests", async () => {
    const { user } = await openSettings("AI Settings");
    const prompt = screen.getByRole("textbox");
    await waitFor(() => expect(prompt).toHaveValue("I like rockets."));

    await user.clear(prompt);
    await user.type(prompt, "Space and science");
    await user.click(screen.getByRole("button", { name: "Save Preferences" }));

    await waitFor(() =>
      expect(api.createOrUpdateSetting).toHaveBeenCalledWith({
        key: "llm_selection_prompt",
        value: "Space and science",
      })
    );
    expect(alertSpy).toHaveBeenCalledWith("Settings saved successfully!");
  });

  it("saves the newspaper title", async () => {
    const { user } = await openSettings("Appearance");
    const title = screen.getByPlaceholderText("CURIO");
    await waitFor(() => expect(title).toHaveValue("Daily Rocket"));

    await user.clear(title);
    await user.type(title, "The Morning Post");
    expect(screen.getByRole("heading", { name: "The Morning Post" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save Settings" }));

    await waitFor(() =>
      expect(api.createOrUpdateSetting).toHaveBeenCalledWith({
        key: "newspaper_title",
        value: "The Morning Post",
      })
    );
    expect(alertSpy).toHaveBeenCalledWith("Settings saved successfully!");
  });

  it("saves the story language, with no preference by default", async () => {
    const { user } = await openSettings("Appearance");
    const language = screen.getByLabelText("Language that leads a story");
    expect(language).toHaveValue("");

    await user.selectOptions(language, "French");
    await user.click(screen.getByRole("button", { name: "Save Settings" }));

    await waitFor(() =>
      expect(api.createOrUpdateSetting).toHaveBeenCalledWith({
        key: "story_language",
        value: "fr",
      })
    );
  });

  it("adds a few loosely related stories by default", async () => {
    await openSettings("Appearance");
    expect(screen.getByLabelText("Loosely related stories on the front page")).toHaveValue("few");
  });

  it("switches loosely related stories off and puts the front page together again", async () => {
    vi.mocked(api.regenerateTodayNewspaper).mockResolvedValue({} as never);
    const { user } = await openSettings("Appearance");

    await user.selectOptions(screen.getByLabelText("Loosely related stories on the front page"), "Off");
    await user.click(screen.getByRole("button", { name: "Save Settings" }));

    await waitFor(() =>
      expect(api.createOrUpdateSetting).toHaveBeenCalledWith({ key: "widen_view", value: "off" })
    );
    await waitFor(() => expect(api.regenerateTodayNewspaper).toHaveBeenCalled());
    expect(alertSpy).toHaveBeenCalledWith("Settings saved successfully!");
  });

  it("keeps the front page as it is when the share did not change", async () => {
    const { user } = await openSettings("Appearance");
    await user.click(screen.getByRole("button", { name: "Save Settings" }));

    await waitFor(() =>
      expect(api.createOrUpdateSetting).toHaveBeenCalledWith({ key: "widen_view", value: "few" })
    );
    expect(api.regenerateTodayNewspaper).not.toHaveBeenCalled();
  });

  it.each([
    ["AI Settings", "Save Preferences"],
    ["Appearance", "Save Settings"],
  ])("shows a failed save on the %s tab", async (tab, saveButton) => {
    vi.mocked(api.createOrUpdateSetting).mockRejectedValue(new Error("Server error"));
    const { user } = await openSettings(tab);

    await user.click(screen.getByRole("button", { name: saveButton }));

    await waitFor(() =>
      expect(alertSpy).toHaveBeenCalledWith("Failed to save settings: Server error")
    );
    expect(alertSpy).not.toHaveBeenCalledWith("Settings saved successfully!");
  });
});

describe("Users tab", () => {
  it("is hidden for a normal user", async () => {
    await openSettings();
    expect(screen.queryByRole("button", { name: "Users" })).toBeNull();
    expect(api.getAdminUsers).not.toHaveBeenCalled();
  });

  it("is there for an administrator", async () => {
    auth.isAdmin = true;
    vi.mocked(api.getAdminUsers).mockResolvedValue([]);
    vi.mocked(api.getSignupMode).mockResolvedValue("open");
    await openSettings("Users");
    expect(await screen.findByRole("heading", { name: "Who may sign up" })).toBeInTheDocument();
    expect(api.getAdminUsers).toHaveBeenCalled();
  });
});

describe("What Curio learned", () => {
  let learned: Learned;

  beforeEach(() => {
    learned = {
      subjects: [
        {
          article_id: 11,
          title: "Celebrity wedding",
          source: "Gossip Daily",
          downvoted_at: new Date(Date.now() - 2 * 86400000).toISOString(),
          held_back: 3,
        },
        {
          article_id: 12,
          title: "Transfer rumours",
          source: "Sports Now",
          downvoted_at: null,
          held_back: 0,
        },
      ],
      opened: [
        {
          open_ids: [5, 6],
          opens: 2,
          last_opened_at: new Date(Date.now() - 3600000).toISOString(),
          example_titles: ["Battery breakthrough", "New battery plant"],
          sources: ["Tech Source", "Gossip Daily"],
          raises: 4,
        },
      ],
      sources: [
        { feed_id: 1, name: "Tech Source", level: 2 },
        { feed_id: 2, name: "Gossip Daily", level: -1 },
      ],
    };
    vi.mocked(api.getLearned).mockImplementation(async () => learned);
  });

  const row = (list: string, name: string) =>
    within(within(screen.getByRole("list", { name: list })).getByRole("listitem", { name }));

  it("is a tab of the settings and can be linked to", async () => {
    const { user } = await openSettings();
    await user.click(screen.getByRole("button", { name: "What Curio learned" }));
    expect(await screen.findByText("Celebrity wedding")).toBeInTheDocument();
  });

  it("opens directly from its link", async () => {
    renderPage(<SettingsPage />, { route: "/settings?tab=learned" });
    expect(await screen.findByText("Celebrity wedding")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "What Curio learned" })).toHaveAttribute(
      "aria-current",
      "page"
    );
  });

  it("lists the subjects and sources with their levels in words", async () => {
    renderPage(<SettingsPage />, { route: "/settings?tab=learned" });
    await screen.findByText("Celebrity wedding");

    expect(
      row("Subjects held back", "Celebrity wedding").getByText(
        "Gossip Daily · voted down 2 days ago · holds back 3 articles"
      )
    ).toBeInTheDocument();
    expect(row("Preferred", "Tech Source").getByText("strongly preferred")).toBeInTheDocument();
    expect(row("Put lower", "Gossip Daily").getByText("put lower")).toBeInTheDocument();
  });

  it("removes a subject", async () => {
    vi.mocked(api.removeLearnedSubject).mockImplementation(async (id) => {
      learned = { ...learned, subjects: learned.subjects.filter((s) => s.article_id !== id) };
    });
    const { user } = renderPage(<SettingsPage />, { route: "/settings?tab=learned" });
    await screen.findByText("Celebrity wedding");

    await user.click(
      row("Subjects held back", "Celebrity wedding").getByRole("button", { name: "Remove" })
    );

    expect(firstArg(api.removeLearnedSubject)).toBe(11);
    await waitFor(() => expect(screen.queryByText("Celebrity wedding")).not.toBeInTheDocument());
    expect(screen.getByText("Transfer rumours")).toBeInTheDocument();
  });

  it("resets a source", async () => {
    vi.mocked(api.resetLearnedSource).mockImplementation(async (id) => {
      learned = { ...learned, sources: learned.sources.filter((s) => s.feed_id !== id) };
    });
    const { user } = renderPage(<SettingsPage />, { route: "/settings?tab=learned" });
    await screen.findByRole("list", { name: "Preferred" });

    await user.click(row("Preferred", "Tech Source").getByRole("button", { name: "Reset" }));

    expect(firstArg(api.resetLearnedSource)).toBe(1);
    await waitFor(() => expect(screen.queryByRole("list", { name: "Preferred" })).toBeNull());
    expect(screen.queryByRole("list", { name: "Preferred" })).toBeNull();
    expect(screen.getByRole("list", { name: "Put lower" })).toBeInTheDocument();
  });

  it("lists the subjects the reader reads more of and removes one", async () => {
    vi.mocked(api.removeOpenedSubject).mockImplementation(async () => {
      learned = { ...learned, opened: [] };
    });
    const { user } = renderPage(<SettingsPage />, { route: "/settings?tab=learned" });

    const list = await screen.findByRole("list", { name: "Subjects you read more of" });
    expect(within(list).getByText("Battery breakthrough")).toBeInTheDocument();
    expect(within(list).getByText("New battery plant")).toBeInTheDocument();
    expect(within(list).getByText(/2 articles opened/)).toBeInTheDocument();
    expect(within(list).getByText(/raises 4 articles/)).toBeInTheDocument();
    await user.click(within(list).getByRole("button", { name: "Remove" }));

    await waitFor(() => expect(firstArg(api.removeOpenedSubject)).toEqual([5, 6]));
    await waitFor(() =>
      expect(screen.queryByText("Battery breakthrough")).not.toBeInTheDocument()
    );
    expect(
      screen.getByText(/Curio learns this from articles on a subject you opened more than once/)
    ).toBeInTheDocument();
  });

  it("says how Curio learns when nothing is learned yet", async () => {
    learned = { subjects: [], opened: [], sources: [] };
    renderPage(<SettingsPage />, { route: "/settings?tab=learned" });

    expect(
      await screen.findByText(/When you vote an article down, Curio scores similar articles lower/)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Curio learns which sources you prefer from the articles you open and vote down/)
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reset" })).toBeNull();
  });

  describe("Subscriptions", () => {
    let paid: Feed[];
    const section = () =>
      within(screen.getByRole("heading", { name: "Subscriptions" }).closest("section") as HTMLElement);

    beforeEach(() => {
      paid = [
        buildFeed({ id: 1, title: "Tech Feed", source_title: "Tech Source", is_subscribed: true }),
        buildFeed({ id: 2, title: "Paid Daily feed", source_title: "Paid Daily" }),
      ];
      vi.mocked(api.getFeeds).mockImplementation(async () => paid);
      vi.mocked(api.updateFeed).mockImplementation(async (id, update) => {
        paid = paid.map((f) => (f.id === id ? { ...f, ...update } : f));
        return paid.find((f) => f.id === id) as Feed;
      });
    });

    it("lists the subscribed sources and removes one", async () => {
      const { user } = renderPage(<SettingsPage />, { route: "/settings?tab=learned" });
      await screen.findByRole("list", { name: "Subscriptions" });

      await user.click(row("Subscriptions", "Tech Source").getByRole("button", { name: "Remove" }));

      expect(api.updateFeed).toHaveBeenCalledWith(1, { is_subscribed: false });
      expect(await section().findByText("You subscribe to no source yet.")).toBeInTheDocument();
    });

    it("adds a subscription from the sources that are not subscribed", async () => {
      const { user } = renderPage(<SettingsPage />, { route: "/settings?tab=learned" });
      await screen.findByRole("list", { name: "Subscriptions" });

      const picker = screen.getByRole("combobox", { name: "Source to subscribe to" });
      expect(within(picker).queryByRole("option", { name: "Tech Source" })).toBeNull();
      expect(screen.getByRole("button", { name: "Add" })).toBeDisabled();
      await user.selectOptions(picker, "Paid Daily");
      await user.click(screen.getByRole("button", { name: "Add" }));

      expect(api.updateFeed).toHaveBeenCalledWith(2, { is_subscribed: true });
      await waitFor(() =>
        expect(row("Subscriptions", "Paid Daily").getByRole("button", { name: "Remove" })).toBeInTheDocument()
      );
    });

    it("explains what a subscription does when there is none", async () => {
      paid = [buildFeed({ id: 2, source_title: "Paid Daily" })];
      renderPage(<SettingsPage />, { route: "/settings?tab=learned" });
      expect(
        await screen.findByText(/treats paywalled articles of a source you subscribe to as free/)
      ).toBeInTheDocument();
      expect(screen.queryByRole("list", { name: "Subscriptions" })).toBeNull();
    });

    it("names the paid source the reader ran into most and subscribes in one click", async () => {
      vi.mocked(api.getWorthSubscribing).mockResolvedValue({
        feed_id: 2,
        source: "Paid Daily",
        article_count: 12,
        days: 30,
      });
      const { user } = renderPage(<SettingsPage />, { route: "/settings?tab=learned" });
      expect(
        await screen.findByText(
          "You ran into 12 paywalled articles from Paid Daily in the last 30 days, which might be worth a subscription."
        )
      ).toBeInTheDocument();

      await user.click(screen.getByRole("button", { name: "Subscribe to Paid Daily" }));

      expect(api.updateFeed).toHaveBeenCalledWith(2, { is_subscribed: true });
      await waitFor(() =>
        expect(row("Subscriptions", "Paid Daily").getByRole("button", { name: "Remove" })).toBeInTheDocument()
      );
    });

    it("says nothing about a paid source when there is none", async () => {
      renderPage(<SettingsPage />, { route: "/settings?tab=learned" });
      await screen.findByRole("list", { name: "Subscriptions" });
      expect(screen.queryByText(/You ran into/)).toBeNull();
    });

    it("shows an error and keeps the list when saving fails", async () => {
      vi.mocked(api.updateFeed).mockRejectedValue(new Error("boom"));
      const { user } = renderPage(<SettingsPage />, { route: "/settings?tab=learned" });
      await screen.findByRole("list", { name: "Subscriptions" });

      await user.click(row("Subscriptions", "Tech Source").getByRole("button", { name: "Remove" }));

      expect(await screen.findByRole("alert")).toHaveTextContent("That did not work");
      expect(row("Subscriptions", "Tech Source").getByRole("button", { name: "Remove" })).toBeEnabled();
    });

    describe("Personal feed address", () => {
      const personal = () =>
        buildFeed({
          id: 3,
          url: "paper.example · personal address",
          source_title: "Paper",
          is_subscribed: true,
          is_personal: true,
        });

      it("adds a personal address and then shows only the site", async () => {
        vi.mocked(api.createFeed).mockImplementation(async () => {
          paid = [...paid, personal()];
          return personal();
        });
        const { user } = renderPage(<SettingsPage />, { route: "/settings?tab=learned" });
        await screen.findByRole("list", { name: "Subscriptions" });

        await user.click(screen.getByRole("button", { name: "Add a personal feed address" }));
        await user.type(screen.getByLabelText("Source name"), "Paper");
        await user.type(
          screen.getByLabelText("Personal feed address"),
          "https://paper.example/feed?token=s3cr3t"
        );
        await user.click(screen.getByRole("button", { name: "Add personal address" }));

        expect(api.createFeed).toHaveBeenCalledWith({
          url: "https://paper.example/feed?token=s3cr3t",
          is_personal: true,
          source_title: "Paper",
        });
        const paper = await waitFor(() => row("Subscriptions", "Paper"));
        expect(paper.getByText("Through your personal address (paper.example · personal address)")).toBeInTheDocument();
        expect(screen.queryByText(/s3cr3t/)).toBeNull();
        expect(screen.queryByLabelText("Personal feed address")).toBeNull();
        // Not offered again in the picker
        const picker = screen.getByRole("combobox", { name: "Source to subscribe to" });
        expect(within(picker).queryByRole("option", { name: "Paper" })).toBeNull();
      });

      it("shows why the server refused the address", async () => {
        vi.mocked(api.createFeed).mockRejectedValue({
          response: { data: { detail: "Enter the full feed address the site gave you, with https://" } },
        });
        const { user } = renderPage(<SettingsPage />, { route: "/settings?tab=learned" });
        await screen.findByRole("list", { name: "Subscriptions" });
        await user.click(screen.getByRole("button", { name: "Add a personal feed address" }));
        await user.type(screen.getByLabelText("Personal feed address"), "https://paper.example");
        await user.click(screen.getByRole("button", { name: "Add personal address" }));
        expect(await screen.findByRole("alert")).toHaveTextContent("Enter the full feed address");
        expect(screen.getByLabelText("Personal feed address")).toHaveValue("https://paper.example");
      });

      it("renews the address", async () => {
        paid = [personal()];
        const { user } = renderPage(<SettingsPage />, { route: "/settings?tab=learned" });
        await screen.findByRole("list", { name: "Subscriptions" });

        await user.click(row("Subscriptions", "Paper").getByRole("button", { name: "Renew address" }));
        await user.type(
          screen.getByLabelText("New personal address for Paper"),
          "https://paper.example/feed?token=new"
        );
        await user.click(row("Subscriptions", "Paper").getByRole("button", { name: "Save" }));

        expect(api.updateFeed).toHaveBeenCalledWith(3, {
          url: "https://paper.example/feed?token=new",
        });
        await waitFor(() => expect(screen.queryByLabelText("New personal address for Paper")).toBeNull());
      });

      it("removes the personal address after a confirmation", async () => {
        paid = [personal()];
        vi.mocked(api.deleteFeed).mockImplementation(async () => {
          paid = [];
        });
        const { user } = renderPage(<SettingsPage />, { route: "/settings?tab=learned" });
        await screen.findByRole("list", { name: "Subscriptions" });

        confirmSpy.mockReturnValueOnce(false);
        await user.click(row("Subscriptions", "Paper").getByRole("button", { name: "Remove" }));
        expect(api.deleteFeed).not.toHaveBeenCalled();

        await user.click(row("Subscriptions", "Paper").getByRole("button", { name: "Remove" }));
        expect(confirmSpy).toHaveBeenLastCalledWith(expect.stringContaining("Remove your personal address for Paper"));
        expect(api.deleteFeed).toHaveBeenCalledWith(3);
        expect(api.updateFeed).not.toHaveBeenCalled();
        expect(await section().findByText("You subscribe to no source yet.")).toBeInTheDocument();
      });
    });
  });

  it("the Feeds tab shows a personal address shortened, with a renewal note when it fails", async () => {
    vi.mocked(api.getFeeds).mockResolvedValue([
      buildFeed({
        id: 3,
        url: "paper.example · personal address",
        source_title: "Paper",
        is_personal: true,
        is_subscribed: true,
        failing_since: "2026-12-28T10:00:00",
        last_error: "HTTP 401",
      }),
    ]);
    await openSettings();
    expect(await screen.findByText("paper.example · personal address")).toBeInTheDocument();
    expect(screen.getByText(/Your personal address may have expired/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Search the site/ })).toBeNull();
  });

  it("the Feeds tab has no subscription switch or hint", async () => {
    vi.mocked(api.getWorthSubscribing).mockResolvedValue({
      feed_id: 1,
      source: "Tech Source",
      article_count: 4,
      days: 30,
    });
    vi.mocked(api.getFeeds).mockResolvedValue([buildFeed({ id: 1, source_title: "Tech Source" })]);
    await openSettings();
    await screen.findByText("Source: Tech Source");
    expect(screen.queryByRole("switch")).toBeNull();
    expect(screen.queryByText(/I subscribe/)).toBeNull();
    expect(screen.queryByText(/You ran into/)).toBeNull();
  });
});

describe("Tab row on a narrow screen", () => {
  let scrollLeft: number;
  const scrollTo = vi.fn();
  const sizes = { client: 300, scroll: 700 };
  const prototypeValue = (name: string, get: () => number) =>
    Object.defineProperty(HTMLElement.prototype, name, { configurable: true, get });

  beforeEach(() => {
    scrollLeft = 0;
    scrollTo.mockClear();
    sizes.client = 300;
    sizes.scroll = 700;
    prototypeValue("clientWidth", () => sizes.client);
    prototypeValue("scrollWidth", () => sizes.scroll);
    prototypeValue("scrollLeft", () => scrollLeft);
    prototypeValue("offsetLeft", () => 500);
    prototypeValue("offsetWidth", () => 160);
    Object.defineProperty(HTMLElement.prototype, "scrollTo", { configurable: true, value: scrollTo });
  });

  afterEach(() => {
    for (const name of ["clientWidth", "scrollWidth", "scrollLeft", "offsetLeft", "offsetWidth", "scrollTo"])
      delete (HTMLElement.prototype as unknown as Record<string, unknown>)[name];
  });

  it("scrolls the row, not the page, to the active tab of a direct link", async () => {
    renderPage(<SettingsPage />, { route: "/settings?tab=learned" });
    expect(screen.getByRole("button", { name: "What Curio learned" })).toHaveAttribute("aria-current", "page");
    // centred would be 430; the row ends at 400
    expect(scrollTo).toHaveBeenCalledWith({ left: 400, behavior: "auto" });
  });

  it("scrolls to a tab that is tapped", async () => {
    const { user } = await openSettings();
    scrollTo.mockClear();
    await user.click(screen.getByRole("button", { name: "AI Settings" }));
    expect(scrollTo).toHaveBeenCalledWith({ left: 400, behavior: "smooth" });
  });

  it("does not animate for a reader who prefers reduced motion", async () => {
    vi.mocked(window.matchMedia).mockImplementation(
      (query: string) => ({ matches: true, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn() }) as unknown as MediaQueryList
    );
    const { user } = await openSettings();
    await user.click(screen.getByRole("button", { name: "AI Settings" }));
    expect(scrollTo).toHaveBeenLastCalledWith({ left: 400, behavior: "auto" });
  });

  it("fades the right edge while more tabs follow, the left once scrolled", async () => {
    const { user } = await openSettings();
    expect(screen.getByTestId("tabs-fade-right")).toBeInTheDocument();
    expect(screen.queryByTestId("tabs-fade-left")).toBeNull();

    scrollLeft = 400;
    fireEvent.scroll(screen.getByRole("button", { name: "RSS Feeds" }).parentElement!);
    expect(await screen.findByTestId("tabs-fade-left")).toBeInTheDocument();
    expect(screen.queryByTestId("tabs-fade-right")).toBeNull();
    // a tab under a fade can still be tapped
    await user.click(screen.getByRole("button", { name: "Categories" }));
    expect(screen.getByRole("button", { name: "Categories" })).toHaveAttribute("aria-current", "page");
  });

  it("shows no fade when every tab fits", async () => {
    sizes.scroll = 300;
    await openSettings();
    expect(screen.queryByTestId("tabs-fade-left")).toBeNull();
    expect(screen.queryByTestId("tabs-fade-right")).toBeNull();
  });
});
