import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import HomePage from "../../pages/HomePage";
import ArticleCard from "../../components/Articles/ArticleCard";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import { showElement } from "../../test/intersectionObserver";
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
const articleWith = (title: string) =>
  within(screen.getByText(title).closest("article, div.border") as HTMLElement);

let openSpy: ReturnType<typeof vi.spyOn>;
let confirmSpy: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  mockApiDefaults();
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
        expect(api.updateArticle).toHaveBeenCalledWith(1, { is_read: true })
      );
      expect(api.updateArticle).toHaveBeenCalledTimes(1);
    }
  );

  it("marks an unread article as read through the Read Article button", async () => {
    const { user } = await renderFrontPage();

    await user.click(articleWith("Unread story").getByRole("button", { name: /Read Article/ }));

    await waitFor(() =>
      expect(api.updateArticle).toHaveBeenCalledWith(1, { is_read: true })
    );
    expect(api.updateArticle).toHaveBeenCalledTimes(1);
  });

  it("sends nothing for an article that is already read", async () => {
    const { user } = await renderFrontPage();

    await user.click(screen.getByText("Story already read"));

    expect(openSpy).toHaveBeenCalledWith(alreadyRead.link, "_blank");
    expect(api.updateArticle).not.toHaveBeenCalled();
  });

  it("marks a card as read after it was on screen for a second", async () => {
    renderPage(<ArticleCard article={unread} />);
    const card = screen.getByText("Unread story").closest("article")!;

    showElement(card);

    await waitFor(
      () => expect(api.updateArticle).toHaveBeenCalledWith(1, { is_read: true }),
      { timeout: 2000 }
    );
    expect(api.updateArticle).toHaveBeenCalledTimes(1);
  });

  it("does not mark a card that left the screen before a second", async () => {
    renderPage(<ArticleCard article={unread} />);
    const card = screen.getByText("Unread story").closest("article")!;

    showElement(card);
    showElement(card, false);

    await new Promise((resolve) => setTimeout(resolve, 1200));
    expect(api.updateArticle).not.toHaveBeenCalled();
  });

  it("does not watch a card that is already read", async () => {
    renderPage(<ArticleCard article={alreadyRead} />);
    const card = screen.getByText("Story already read").closest("article")!;

    showElement(card);

    await new Promise((resolve) => setTimeout(resolve, 1200));
    expect(api.updateArticle).not.toHaveBeenCalled();
  });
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
    vi.mocked(api.downvoteArticle).mockImplementation(async () => {
      // The backend lowers the score and remembers the vote
      frontPage = [
        {
          ...unread,
          user_vote: -1,
          adjusted_relevance_score: 0.2,
          score_adjustment_reason: "You downvoted this article",
        },
        alreadyRead,
      ];
      return { message: "ok", user_vote: -1 };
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
