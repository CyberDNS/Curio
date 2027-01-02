import { describe, it, expect, beforeEach, vi } from "vitest";
import { act, screen, waitFor } from "@testing-library/react";
import { Route } from "react-router";
import HomePage, { FIRST_NEWSPAPER_CHECK_MS } from "../../pages/HomePage";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import {
  buildArticle,
  buildCategory,
  buildFeed,
  buildNewspaper,
} from "../../test/mockData";
import type { Category, Feed, FirstSteps, SourceOffer } from "../../types";

vi.mock("../../services/api");
vi.mock("../../contexts/AuthContext", async () => (await import("../../test/apiMock")).loggedInAuth);

const setup: FirstSteps = { step: "setup", sources: 0, articles: 0, rated: 0 };
const making: FirstSteps = { step: "making", sources: 1, articles: 40, rated: 24 };

const offer = (url: string, title: string): SourceOffer =>
  ({
    url,
    title,
    kind: "rss",
    article_count: 10,
    latest: [],
    already_added: false,
  }) as SourceOffer;

let feeds: Feed[];
let categories: Category[];

function renderHome() {
  return renderPage(<HomePage />, {
    path: "/",
    extraRoutes: <Route path="/settings" element={<p>Settings page</p>} />,
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  mockApiDefaults();
  feeds = [];
  categories = [];
  vi.mocked(api.getFirstSteps).mockResolvedValue(setup);
  vi.mocked(api.getFeeds).mockImplementation(async () => feeds);
  vi.mocked(api.getCategories).mockImplementation(async () => categories);
  vi.mocked(api.createFeed).mockImplementation(async (feed) => {
    const created = buildFeed({ id: feeds.length + 1, url: feed.url, title: feed.title });
    feeds = [...feeds, created];
    return created;
  });
  vi.mocked(api.deleteFeed).mockImplementation(async (id) => {
    feeds = feeds.filter((f) => f.id !== id);
  });
  vi.mocked(api.createOrUpdateSetting).mockImplementation(
    async (setting) => ({ id: 1, created_at: "", updated_at: "", ...setting }) as never
  );
  vi.mocked(api.getTodayNewspaper).mockResolvedValue(buildNewspaper({ id: 5 }));
  vi.mocked(api.getNewspaperArticles).mockResolvedValue([
    buildArticle({ llm_title: "Front page story" }),
  ]);
});

describe("First steps of a new reader", () => {
  it("shows the three steps to a reader without sources", async () => {
    renderHome();
    expect(await screen.findByText("Set up your newspaper")).toBeInTheDocument();
    expect(screen.getByText("1. What interests you?")).toBeInTheDocument();
    expect(screen.getByText("2. Where does your news come from?")).toBeInTheDocument();
    expect(screen.getByText("3. Which sections do you want?")).toBeInTheDocument();
    expect(screen.queryByText("Today")).not.toBeInTheDocument();
  });

  it("never shows them to a reader with sources", async () => {
    vi.mocked(api.getFirstSteps).mockResolvedValue({ ...setup, step: "none", sources: 2 });
    renderHome();
    expect(await screen.findByText("Front page story")).toBeInTheDocument();
    expect(screen.queryByText("Set up your newspaper")).not.toBeInTheDocument();
  });

  it("shows the newspaper when Curio cannot say", async () => {
    vi.mocked(api.getFirstSteps).mockRejectedValue(new Error("offline"));
    renderHome();
    expect(await screen.findByText("Front page story")).toBeInTheDocument();
  });

  it("saves the interests as the ones of the AI settings", async () => {
    const { user } = renderHome();
    const field = await screen.findByRole("textbox", { name: "Your interests" });
    await waitFor(() => expect(field).toBeEnabled());
    await user.type(field, "Climate research");
    await user.tab();
    await waitFor(() =>
      expect(api.createOrUpdateSetting).toHaveBeenCalledWith({
        key: "llm_selection_prompt",
        value: "Climate research",
      })
    );
  });

  it("adds the one feed of a site without fetching it yet", async () => {
    vi.mocked(api.discoverSources).mockResolvedValue({
      status: "found",
      message: "",
      offers: [offer("https://news.example/feed", "News Example")],
    } as never);
    const { user } = renderHome();
    await user.type(await screen.findByRole("textbox", { name: "News site" }), "news.example");
    await user.click(screen.getByRole("button", { name: "Add" }));

    expect(await screen.findByText("News Example")).toBeInTheDocument();
    expect(api.createFeed).toHaveBeenCalledWith(
      expect.objectContaining({ url: "https://news.example/feed" }),
      { fetchLater: true }
    );

    await user.click(screen.getByRole("button", { name: "Remove News Example" }));
    await waitFor(() => expect(screen.queryByText("News Example")).not.toBeInTheDocument());
  });

  it("keeps the next site typed while one is being added", async () => {
    let release = () => {};
    vi.mocked(api.discoverSources).mockResolvedValue({
      status: "found",
      message: "",
      offers: [offer("https://news.example/feed", "News Example")],
    } as never);
    vi.mocked(api.createFeed).mockImplementation(
      (feed) =>
        new Promise((resolve) => {
          release = () => resolve(buildFeed({ id: 1, url: feed.url, title: feed.title }));
        })
    );
    const { user } = renderHome();
    const field = await screen.findByRole("textbox", { name: "News site" });
    await user.type(field, "news.example");
    await user.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(api.createFeed).toHaveBeenCalled());
    await user.clear(field);
    await user.type(field, "other.example");
    release();
    await waitFor(() => expect(screen.getByRole("button", { name: "Add" })).toBeEnabled());
    expect(field).toHaveValue("other.example");
  });

  it("lets the reader choose when a site has several feeds", async () => {
    vi.mocked(api.discoverSources).mockResolvedValue({
      status: "found",
      message: "",
      offers: [
        offer("https://news.example/world", "World news"),
        offer("https://news.example/sport", "Sport news"),
      ],
    } as never);
    const { user } = renderHome();
    await user.type(await screen.findByRole("textbox", { name: "News site" }), "news.example");
    await user.click(screen.getByRole("button", { name: "Add" }));

    await user.click(await screen.findByRole("checkbox", { name: "Add Sport news" }));
    await user.click(screen.getByRole("button", { name: "Add feed" }));
    await waitFor(() => expect(api.createFeed).toHaveBeenCalledTimes(1));
    expect(api.createFeed).toHaveBeenCalledWith(
      expect.objectContaining({ url: "https://news.example/sport" }),
      { fetchLater: true }
    );
  });

  it("turns tapped sections into categories", async () => {
    vi.mocked(api.createCategory).mockImplementation(async (c) => {
      const created = buildCategory({ id: 9, ...c });
      categories = [created];
      return created;
    });
    vi.mocked(api.deleteCategory).mockImplementation(async () => {
      categories = [];
    });
    const { user } = renderHome();
    const science = await screen.findByRole("button", { name: "Science" });
    expect(science).toHaveAttribute("aria-pressed", "false");

    await user.click(science);
    await waitFor(() => expect(science).toHaveAttribute("aria-pressed", "true"));
    expect(api.createCategory).toHaveBeenCalledWith(
      expect.objectContaining({ name: "Science", slug: "science" })
    );

    await user.click(science);
    await waitFor(() => expect(science).toHaveAttribute("aria-pressed", "false"));
    expect(api.deleteCategory).toHaveBeenCalledWith(9);
  });

  it("takes a second section tapped while the first is saved", async () => {
    let release = () => {};
    vi.mocked(api.createCategory).mockImplementation(
      (c) =>
        new Promise((resolve) => {
          const created = buildCategory({ id: categories.length + 1, ...c });
          const done = () => {
            categories = [...categories, created];
            resolve(created);
          };
          if (c.slug === "science") release = done;
          else done();
        })
    );
    const { user } = renderHome();
    await user.click(await screen.findByRole("button", { name: "Science" }));
    await user.click(screen.getByRole("button", { name: "Technology" }));
    release();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Science" })).toHaveAttribute("aria-pressed", "true")
    );
    expect(screen.getByRole("button", { name: "Technology" })).toHaveAttribute("aria-pressed", "true");
  });

  it("needs a source before the first newspaper can be made", async () => {
    renderHome();
    const make = await screen.findByRole("button", { name: "Make my first newspaper" });
    expect(make).toBeDisabled();
    expect(screen.getByText("Add a news site first.")).toBeInTheDocument();
  });

  it("makes the first newspaper and shows how far it is", async () => {
    feeds = [buildFeed({ id: 1, title: "News Example" })];
    vi.mocked(api.startFirstNewspaper).mockResolvedValue(making);
    const { user } = renderHome();
    const make = await screen.findByRole("button", { name: "Make my first newspaper" });
    await waitFor(() => expect(make).toBeEnabled());
    await user.click(make);

    expect(await screen.findByText("Your first newspaper is being made")).toBeInTheDocument();
    expect(screen.getByText("24 of 40 articles rated")).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "24");
    expect(screen.getByText("You can close this page. Curio carries on.")).toBeInTheDocument();
  });

  it("shows the front page by itself once the first newspaper is there", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      vi.mocked(api.getFirstSteps).mockResolvedValue(making);
      renderHome();
      expect(await screen.findByText("24 of 40 articles rated")).toBeInTheDocument();

      vi.mocked(api.getFirstSteps).mockResolvedValue({ ...making, step: "none" });
      await act(() => vi.advanceTimersByTimeAsync(FIRST_NEWSPAPER_CHECK_MS));
      expect(await screen.findByText("Front page story")).toBeInTheDocument();
      expect(screen.queryByText("Your first newspaper is being made")).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("can be skipped, after saving what was typed", async () => {
    vi.mocked(api.skipFirstSteps).mockResolvedValue({ ...setup, step: "none" });
    const { user } = renderHome();
    const field = await screen.findByRole("textbox", { name: "Your interests" });
    await waitFor(() => expect(field).toBeEnabled());
    await user.type(field, "Football");
    await user.click(screen.getByRole("button", { name: /Skip, I.ll do it in Settings/ }));

    expect(await screen.findByText("Settings page")).toBeInTheDocument();
    expect(api.createOrUpdateSetting).toHaveBeenCalledWith({
      key: "llm_selection_prompt",
      value: "Football",
    });
    expect(api.skipFirstSteps).toHaveBeenCalled();
  });
});

describe("When the first newspaper cannot be made", () => {
  it("tells the administrator that the AI key is rejected", async () => {
    vi.mocked(api.getFirstSteps).mockResolvedValue({
      ...making,
      rated: 0,
      problem: "ai_failing",
      ai_error_kind: "key_rejected",
    });
    renderHome();
    expect(await screen.findByText("The AI cannot rate your articles.")).toBeInTheDocument();
    expect(screen.getByText(/rejects the API key/)).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });

  it("tells another reader that the administrator has to look at it", async () => {
    vi.mocked(api.getFirstSteps).mockResolvedValue({
      ...making,
      rated: 0,
      problem: "ai_failing",
    });
    renderHome();
    expect(await screen.findByText(/administrator of this Curio/)).toBeInTheDocument();
  });

  it("says when the daily AI limit is reached", async () => {
    vi.mocked(api.getFirstSteps).mockResolvedValue({
      ...making,
      rated: 0,
      problem: "limit_reached",
      resets_at: "2099-01-01T00:00:00Z",
    });
    renderHome();
    expect(await screen.findByText("Your daily AI limit is reached.")).toBeInTheDocument();
    expect(screen.getByText(/Rating continues/)).toBeInTheDocument();
  });

  it("leads back to the sources when none could be read", async () => {
    vi.mocked(api.getFirstSteps).mockResolvedValue({
      ...making,
      articles: 0,
      rated: 0,
      problem: "sources_unreadable",
    });
    vi.mocked(api.reopenFirstSteps).mockResolvedValue(setup);
    const { user } = renderHome();
    expect(await screen.findByText("None of your sources could be read.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Back to your sources" }));
    expect(await screen.findByText("2. Where does your news come from?")).toBeInTheDocument();
  });

  it("says when the rated articles make no front page", async () => {
    vi.mocked(api.getFirstSteps).mockResolvedValue({
      ...making,
      rated: 40,
      problem: "edition_empty",
    });
    vi.mocked(api.reopenFirstSteps).mockResolvedValue(setup);
    const { user } = renderHome();
    expect(
      await screen.findByText("Nothing from your sources fits your interests yet.")
    ).toBeInTheDocument();
    expect(screen.getByText(/Curio rated 40 articles/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Back to your sources" }));
    expect(await screen.findByText("1. What interests you?")).toBeInTheDocument();
  });
});
