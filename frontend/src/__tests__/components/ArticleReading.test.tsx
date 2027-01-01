import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import HomePage from "../../pages/HomePage";
import ArticleCard from "../../components/Articles/ArticleCard";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import { showElement } from "../../test/intersectionObserver";
import {
  resetShownRecorder,
  SHOWN_AFTER_MS,
  SHOWN_BATCH_MS,
} from "../../hooks/useRecordShown";
import { buildArticle, buildNewspaper, buildTag } from "../../test/mockData";
import type { Article } from "../../types";

vi.mock("../../services/api");
vi.mock("../../contexts/AuthContext", async () => (await import("../../test/apiMock")).loggedInAuth);

const unread = buildArticle({
  id: 1,
  llm_title: "Unread story",
  is_read: false,
  relevance_score: 0.7,
  adjusted_relevance_score: null,
});
const alreadyRead = buildArticle({
  id: 2,
  llm_title: "Story already read",
  is_read: true,
  relevance_score: 0.5,
  adjusted_relevance_score: null,
});

/** What the backend returns as today's newspaper; tests change it to simulate updates */
let frontPage: Article[];

/** The card or list item that holds the given title */
const articleElement = (title: string) =>
  screen.getByText(title).closest("article, div.border") as HTMLElement;
const articleWith = (title: string) => within(articleElement(title));

/** The titles on the page, in their order */
const titles = () =>
  screen
    .getAllByRole("heading")
    .map((h) => h.textContent)
    .filter((t) => t === "Unread story" || t === "Story already read" || t === "Third story");

let openSpy: ReturnType<typeof vi.spyOn>;
let confirmSpy: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  mockApiDefaults();
  resetShownRecorder();
  frontPage = [unread, alreadyRead];
  vi.mocked(api.getTodayNewspaper).mockResolvedValue(buildNewspaper({ id: 5 }));
  vi.mocked(api.getNewspaperArticles).mockImplementation(async () => frontPage);
  openSpy = vi.spyOn(window, "open").mockReturnValue(null);
  confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
});

afterEach(() => {
  openSpy.mockRestore();
  confirmSpy.mockRestore();
});

async function renderFrontPage(viewMode: "grid" | "list" = "list") {
  localStorage.setItem("article-view-mode", viewMode);
  const view = renderPage(<HomePage />);
  await screen.findByText("Unread story");
  return view;
}

describe("Mark as read", () => {
  it.each(["grid", "list"] as const)(
    "marks an unread article as read once when it is opened (%s view)",
    async (viewMode) => {
      const { user } = await renderFrontPage(viewMode);

      await user.click(screen.getByText("Unread story"));

      expect(openSpy).toHaveBeenCalledWith(unread.link, "_blank");
      await waitFor(() =>
        expect(api.openArticle).toHaveBeenCalledWith(1)
      );
      expect(api.openArticle).toHaveBeenCalledTimes(1);
      expect(api.updateArticle).not.toHaveBeenCalled();
    }
  );

  it("marks an unread article as read through the Read Article button", async () => {
    const { user } = await renderFrontPage();

    await user.click(articleWith("Unread story").getByRole("button", { name: /Read Article/ }));

    await waitFor(() =>
      expect(api.openArticle).toHaveBeenCalledWith(1)
    );
    expect(api.openArticle).toHaveBeenCalledTimes(1);
    expect(api.updateArticle).not.toHaveBeenCalled();
  });

  it("records the open also for an article that is already read", async () => {
    // "Mark all as read" is no open: the click is what tells Curio which
    // sources the reader chooses
    const { user } = await renderFrontPage();

    await user.click(screen.getByText("Story already read"));

    expect(openSpy).toHaveBeenCalledWith(alreadyRead.link, "_blank");
    await waitFor(() => expect(api.openArticle).toHaveBeenCalledWith(2));
    expect(api.updateArticle).not.toHaveBeenCalled();
  });

  it("does not reload the page after opening an article", async () => {
    const { user } = await renderFrontPage("grid");

    await user.click(screen.getByText("Unread story"));

    await waitFor(() => expect(api.openArticle).toHaveBeenCalled());
    // The opened article stays where it is, without its badge
    expect(articleWith("Unread story").queryByText("New")).not.toBeInTheDocument();
    expect(titles()).toEqual(["Unread story", "Story already read"]);
    expect(api.getNewspaperArticles).toHaveBeenCalledTimes(1);
    expect(vi.mocked(api.getTodayNewspaper).mock.calls.filter(([fresh]) => fresh)).toHaveLength(1);
  });
});

describe("Scrolling past", () => {
  // The timers of "shown" run on a fake clock, so the tests need not wait
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date("2026-12-27T12:00:00"));
  });
  afterEach(() => {
    vi.useRealTimers();
  });
  const afterShownDelays = () =>
    act(() => vi.advanceTimersByTimeAsync(SHOWN_AFTER_MS + SHOWN_BATCH_MS + 100));

  it.each(["grid", "list"] as const)(
    "records an article on screen for a second as shown, not read (%s view)",
    async (viewMode) => {
      await renderFrontPage(viewMode);

      showElement(articleElement("Unread story"));
      await afterShownDelays();

      expect(api.markArticlesShown).toHaveBeenCalledWith([1]);
      expect(api.updateArticle).not.toHaveBeenCalled();
      expect(api.openArticle).not.toHaveBeenCalled();
      // Once sent, the badge goes in place; nothing moves or reloads
      expect(articleWith("Unread story").getByText("New")).not.toBeVisible();
      expect(titles()).toEqual(["Unread story", "Story already read"]);
      expect(api.getNewspaperArticles).toHaveBeenCalledTimes(1);
      expect(
        vi.mocked(api.getTodayNewspaper).mock.calls.filter(([fresh]) => fresh)
      ).toHaveLength(1);
    }
  );

  it("sends the articles of one scroll in one call", async () => {
    frontPage = [unread, { ...unread, id: 3, link: "https://example.com/3", llm_title: "Third story" }];
    await renderFrontPage("grid");

    showElement(articleElement("Unread story"));
    showElement(articleElement("Third story"));
    await afterShownDelays();

    expect(api.markArticlesShown).toHaveBeenCalledTimes(1);
    expect(vi.mocked(api.markArticlesShown).mock.calls[0][0].sort()).toEqual([1, 3]);
  });

  it("sends waiting marks with a request that survives leaving when the page is hidden", async () => {
    renderPage(<ArticleCard article={unread} />);
    showElement(articleElement("Unread story"));
    await act(() => vi.advanceTimersByTimeAsync(SHOWN_AFTER_MS + 100));
    expect(api.markArticlesShown).not.toHaveBeenCalled();

    window.dispatchEvent(new Event("pagehide"));

    expect(api.markArticlesShownOnLeave).toHaveBeenCalledWith([1]);
    expect(api.markArticlesShown).not.toHaveBeenCalled();
  });

  it("does not record a card that left the screen before a second", async () => {
    renderPage(<ArticleCard article={unread} />);
    const card = articleElement("Unread story");

    showElement(card);
    showElement(card, false);
    await afterShownDelays();

    expect(api.markArticlesShown).not.toHaveBeenCalled();
    expect(api.updateArticle).not.toHaveBeenCalled();
  });

  it("keeps the badge of a card scrolled past quickly", async () => {
    await renderFrontPage("grid");
    const card = articleElement("Unread story");

    showElement(card);
    showElement(card, false);
    await afterShownDelays();

    expect(articleWith("Unread story").getByText("New")).toBeVisible();
  });

  it("keeps the badge when sending the seen mark fails", async () => {
    vi.mocked(api.markArticlesShown).mockRejectedValue(new Error("offline"));
    await renderFrontPage("list");

    showElement(articleElement("Unread story"));
    await afterShownDelays();

    expect(api.markArticlesShown).toHaveBeenCalledWith([1]);
    expect(articleWith("Unread story").getByText("New")).toBeVisible();
  });

  it("records a card taller than the screen once it fills half the screen", async () => {
    renderPage(<ArticleCard article={unread} />);
    const card = articleElement("Unread story");

    // A slice of a tall card is not enough
    showElement(card, true, { ratio: 0.2, visibleHeight: 200, screenHeight: 800 });
    await afterShownDelays();
    expect(api.markArticlesShown).not.toHaveBeenCalled();

    showElement(card, true, { ratio: 0.4, visibleHeight: 600, screenHeight: 800 });
    await afterShownDelays();
    expect(api.markArticlesShown).toHaveBeenCalledWith([1]);
  });

  it("does not watch a card that is already read or shown", async () => {
    renderPage(
      <>
        <ArticleCard article={alreadyRead} />
        <ArticleCard article={{ ...unread, is_shown: true }} />
      </>
    );

    showElement(articleElement("Story already read"));
    showElement(articleElement("Unread story"));
    await afterShownDelays();

    expect(api.markArticlesShown).not.toHaveBeenCalled();
  });
});

describe("New and opened", () => {
  it("marks only articles not yet seen as New, and dims opened titles", async () => {
    frontPage = [
      unread,
      alreadyRead,
      { ...unread, id: 3, link: "https://example.com/3", llm_title: "Third story", is_shown: true },
    ];
    await renderFrontPage("grid");

    expect(articleWith("Unread story").getByText("New")).toBeInTheDocument();
    expect(articleWith("Third story").queryByText("New")).not.toBeInTheDocument();
    expect(articleWith("Story already read").queryByText("New")).not.toBeInTheDocument();

    const heading = (title: string) => screen.getByRole("heading", { name: title });
    expect(heading("Story already read")).toHaveAttribute("data-read", "true");
    expect(heading("Third story")).not.toHaveAttribute("data-read");
    expect(heading("Unread story")).not.toHaveAttribute("data-read");
  });

  it("dims the title of an article once it is opened", async () => {
    const { user } = await renderFrontPage("list");

    await user.click(screen.getByText("Unread story"));

    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "Unread story" })).toHaveAttribute(
        "data-read",
        "true"
      )
    );
  });
});

describe("Dismiss", () => {
  it.each(["grid", "list"] as const)(
    "dismisses with one click, keeps the article in place and can undo it (%s view)",
    async (viewMode) => {
      const { user } = await renderFrontPage(viewMode);

      await user.click(articleWith("Unread story").getByRole("button", { name: "Dismiss" }));

      await waitFor(() =>
        expect(api.updateArticle).toHaveBeenCalledWith(1, { is_dismissed: true })
      );
      expect(api.updateArticle).toHaveBeenCalledTimes(1);
      expect(confirmSpy).not.toHaveBeenCalled();
      expect(api.downvoteArticle).not.toHaveBeenCalled();
      expect(titles()).toEqual(["Unread story", "Story already read"]);
      expect(articleElement("Unread story")).toHaveAttribute("data-dismissed", "true");
      // Dismissing needs the article on screen: it is seen, no longer new
      expect(articleWith("Unread story").getByText("New")).not.toBeVisible();

      await user.click(articleWith("Unread story").getByRole("button", { name: "Undo" }));

      await waitFor(() =>
        expect(api.updateArticle).toHaveBeenLastCalledWith(1, { is_dismissed: false })
      );
      expect(articleElement("Unread story")).not.toHaveAttribute("data-dismissed");
      expect(articleWith("Unread story").getByRole("button", { name: "Dismiss" })).toBeInTheDocument();
      expect(api.getNewspaperArticles).toHaveBeenCalledTimes(1);
    }
  );
});

describe("Save and tag", () => {
  it("saves an article with an existing and a new tag", async () => {
    vi.mocked(api.getTags).mockResolvedValue([
      buildTag("ai", { usage_count: 3 }),
      buildTag("politics"),
    ]);
    vi.mocked(api.saveArticle).mockResolvedValue({
      id: 70,
      user_id: 1,
      article_id: 1,
      saved_at: "2026-12-26T00:00:00",
      tags: [],
    });
    const { user } = await renderFrontPage();

    await user.click(articleWith("Unread story").getByTitle("Save article"));
    expect(screen.getByRole("heading", { name: "Save Article" })).toBeInTheDocument();

    const tagInput = screen.getByPlaceholderText("Type a tag and press Enter...");
    await user.type(tagInput, "a");
    await user.click(await screen.findByRole("button", { name: /^ai/ }));
    await user.type(screen.getByRole("textbox"), "Climate{Enter}");

    // The backend now knows the article as saved
    vi.mocked(api.checkArticleSaved).mockImplementation(async (id) => ({
      is_saved: id === 1,
      saved_article_id: id === 1 ? 70 : null,
    }));
    await user.click(screen.getByRole("button", { name: "Save Article" }));

    await waitFor(() =>
      expect(api.saveArticle).toHaveBeenCalledWith({
        article_id: 1,
        tag_names: ["ai", "climate"],
      })
    );
    await waitFor(() =>
      expect(screen.queryByRole("heading", { name: "Save Article" })).not.toBeInTheDocument()
    );
    expect(
      await articleWith("Unread story").findByTitle("Remove from saved")
    ).toHaveTextContent("Saved");
  });

  it("removes a tag before saving", async () => {
    vi.mocked(api.saveArticle).mockResolvedValue({} as never);
    const { user } = await renderFrontPage();

    await user.click(articleWith("Unread story").getByTitle("Save article"));
    const tagInput = screen.getByPlaceholderText("Type a tag and press Enter...");
    await user.type(tagInput, "keep{Enter}drop{Enter}{Backspace}");
    await user.click(screen.getByRole("button", { name: "Save Article" }));

    await waitFor(() =>
      expect(api.saveArticle).toHaveBeenCalledWith({ article_id: 1, tag_names: ["keep"] })
    );
  });

  it("does not save when the dialog is cancelled", async () => {
    const { user } = await renderFrontPage();

    await user.click(articleWith("Unread story").getByTitle("Save article"));
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("heading", { name: "Save Article" })).not.toBeInTheDocument();
    expect(api.saveArticle).not.toHaveBeenCalled();
  });
});

describe("Downvote", () => {
  it("downvotes an article, shows it as downvoted and explains why", async () => {
    vi.mocked(api.downvoteArticle).mockResolvedValue({ message: "ok", user_vote: -1 });
    // The backend lowers the score and remembers the vote
    vi.mocked(api.getArticle).mockResolvedValue({
      ...unread,
      user_vote: -1,
      adjusted_relevance_score: 0.2,
      score_adjustment_reason: "You downvoted this article",
    });
    vi.mocked(api.explainScoreAdjustment).mockResolvedValue({
      explanation: "Articles like this one get a lower score.",
      has_adjustment: true,
      original_score: 0.7,
      adjusted_score: 0.2,
      brief_reason: "You downvoted this article",
    });
    const { user } = await renderFrontPage();

    await user.click(articleWith("Unread story").getByTitle("Downvote (less like this)"));

    expect(confirmSpy).toHaveBeenCalledWith(
      "Downvote this article? Future similar articles will be scored lower."
    );
    await waitFor(() => expect(api.downvoteArticle).toHaveBeenCalledWith(1));
    expect(
      await articleWith("Unread story").findByRole("button", { name: "Downvoted" })
    ).toHaveAttribute("title", "Remove downvote");

    await user.click(articleWith("Unread story").getByTitle("Explain adjustment"));
    expect(await screen.findByText("Score Adjustment Explanation")).toBeInTheDocument();
    expect(await screen.findByText("You downvoted this article")).toBeInTheDocument();
    expect(screen.getByText("Articles like this one get a lower score.")).toBeInTheDocument();
    expect(api.explainScoreAdjustment).toHaveBeenCalledWith(1);
    // The article changed where it is; the page was not reloaded
    expect(api.getNewspaperArticles).toHaveBeenCalledTimes(1);
  });

  it("does not downvote when the reader cancels", async () => {
    confirmSpy.mockReturnValue(false);
    const { user } = await renderFrontPage();

    await user.click(articleWith("Unread story").getByTitle("Downvote (less like this)"));

    expect(api.downvoteArticle).not.toHaveBeenCalled();
  });

  it("asks to remove the downvote of a downvoted article", async () => {
    frontPage = [{ ...unread, user_vote: -1 }];
    vi.mocked(api.downvoteArticle).mockResolvedValue({ message: "ok", user_vote: 0 });
    const { user } = await renderFrontPage();

    await user.click(articleWith("Unread story").getByTitle("Remove downvote"));

    expect(confirmSpy).toHaveBeenCalledWith("Remove downvote from this article?");
    await waitFor(() => expect(api.downvoteArticle).toHaveBeenCalledWith(1));
  });
});
