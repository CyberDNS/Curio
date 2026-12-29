import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import AllArticlesPage from "../../pages/AllArticlesPage";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import {
  buildArticle,
  buildCategory,
  buildFeed,
} from "../../test/mockData";
import type { Article } from "../../types";

vi.mock("../../services/api", () => ({
  getArticles: vi.fn(),
  getArticleStateCounts: vi.fn(),
  getArticlesBatch: vi.fn(),
  reprocessArticle: vi.fn(),
  getCategories: vi.fn(),
  getFeeds: vi.fn(),
  getRelatedArticles: vi.fn(),
  downvoteArticle: vi.fn(),
  openArticle: vi.fn(),
  runFullUpdate: vi.fn(),
  explainScoreAdjustment: vi.fn(),
  getProxiedImageUrl: (url: string | null) => url,
}));

const technology = buildCategory({ id: 1, name: "Technology", slug: "technology" });
const science = buildCategory({ id: 2, name: "Science", slug: "science" });
const feedA = buildFeed({ id: 11, title: "Feed A" });
const feedB = buildFeed({ id: 12, title: "Feed B" });

/** Processed, recommended, its score lowered by a downvote, in two newspapers */
const adjusted = buildArticle({
  id: 1,
  category_id: 1,
  llm_title: "Rockets land on the moon",
  summary: "A summary about rockets.",
  relevance_score: 0.9,
  adjusted_relevance_score: 0.5,
  score_adjustment_reason: "Similar to a downvoted article",
  feed_source_title: "Space News",
  published_date: "2026-12-25T10:00:00",
  newspaper_appearances: { "2026-12-24": "today", "2026-12-25": "technology" },
  title_embedding: "[1, 0]",
});
/** Processed, not recommended, a duplicate the user downvoted */
const duplicate = buildArticle({
  id: 2,
  category_id: 2,
  llm_title: "Another rocket story",
  summary: "A second summary.",
  relevance_score: 0.4,
  adjusted_relevance_score: null,
  is_duplicate: true,
  user_vote: -1,
  feed_source_title: "Other News",
  published_date: "2026-12-26T08:00:00",
  newspaper_appearances: {},
  title_embedding: "[0.6, 0.8]",
});
/** Not processed yet, no category, no date */
const pending = buildArticle({
  id: 3,
  category_id: null,
  llm_title: null,
  title: "Raw headline",
  summary: null,
  relevance_score: 0,
  adjusted_relevance_score: null,
  feed_source_title: null,
  published_date: null,
  newspaper_appearances: null,
});

const fixedArticles = [adjusted, duplicate, pending];

const counts = {
  all: 3,
  not_seen: 1,
  opened: 1,
  dismissed: 1,
  saved: 0,
  downvoted: 1,
  waiting: 1,
};

function setUp(articles: Article[] = fixedArticles) {
  vi.mocked(api.getArticles).mockResolvedValue(articles);
  vi.mocked(api.getArticleStateCounts).mockResolvedValue(counts);
  vi.mocked(api.getCategories).mockResolvedValue([technology, science]);
  vi.mocked(api.getFeeds).mockResolvedValue([feedA, feedB]);
}

async function renderAllPage() {
  const view = renderPage(<AllArticlesPage />, { route: "/all" });
  await screen.findByRole("heading", { name: "All Articles" });
  return view;
}

/** The filter labels are not tied to their selects; the select follows its label */
const filterSelect = (label: string) =>
  screen.getByText(label, { selector: "label" }).nextElementSibling as HTMLSelectElement;

/** The desktop table; the mobile list holds the same articles again */
const table = () => within(screen.getByRole("table"));
const rowOf = (title: string) =>
  within(table().getByText(title).closest("tr") as HTMLElement);

describe("All Articles page", () => {
  let confirmSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    vi.clearAllMocks();
    confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
  });

  afterEach(() => {
    confirmSpy.mockRestore();
    vi.useRealTimers();
  });

  describe("rendered output", () => {
    // Pins the markup so that restructuring the page cannot change what users see
    beforeEach(() => {
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(new Date("2026-12-26T12:00:00Z"));
    });

    it("renders statistics, filters, the desktop table and the mobile list", async () => {
      setUp();
      const { container } = await renderAllPage();
      await screen.findByRole("option", { name: "Feed B" });
      await screen.findByRole("button", { name: "Dismissed (1)" });
      expect(container).toMatchSnapshot();
    });

    it("renders the compare dialog", async () => {
      setUp();
      vi.mocked(api.getArticlesBatch).mockResolvedValue([adjusted, duplicate]);
      const { user } = await renderAllPage();
      await screen.findByRole("option", { name: "Feed B" });
      await screen.findByRole("button", { name: "Dismissed (1)" });

      await user.click(rowOf("Rockets land on the moon").getByRole("checkbox"));
      await user.click(rowOf("Another rocket story").getByRole("checkbox"));
      await user.click(screen.getByRole("button", { name: /Compare \(2\)/ }));
      await screen.findByText("Embedding Similarity Matrix");

      expect(document.body.lastElementChild).toMatchSnapshot();
    });
  });

  describe("reader filters", () => {
    it("offers what the reader did, with counts, in the main row", async () => {
      setUp();
      await renderAllPage();
      for (const name of [
        "All (3)",
        "Not yet seen (1)",
        "Opened (1)",
        "Dismissed (1)",
        "Saved (0)",
        "Voted down (1)",
        "Waiting to be rated (1)",
      ]) {
        expect(await screen.findByRole("button", { name })).toBeInTheDocument();
      }
      expect(screen.getByRole("button", { name: "All (3)" })).toHaveAttribute(
        "aria-pressed",
        "true"
      );
      // How far processing got is folded away, closed at first
      const details = screen.getByText("Details").closest("details")!;
      expect(details).not.toHaveAttribute("open");
      expect(within(details).getByText("Total Articles")).toBeInTheDocument();
      expect(within(details).getByRole("button", { name: /Duplicates/ })).toBeInTheDocument();
      expect(screen.getByText(/including what you have already seen/)).toBeInTheDocument();
      expect(screen.queryByText(/AI selections/)).not.toBeInTheDocument();
    });

    it("asks the server for the reader's own state and lists what comes back", async () => {
      setUp();
      const { user } = await renderAllPage();
      await screen.findByRole("button", { name: "Dismissed (1)" });
      expect(api.getArticleStateCounts).toHaveBeenCalledWith({ days_back: 30 });

      vi.mocked(api.getArticles).mockResolvedValue([duplicate]);
      await user.click(screen.getByRole("button", { name: "Dismissed (1)" }));
      await waitFor(() =>
        expect(api.getArticles).toHaveBeenLastCalledWith({
          limit: 5000,
          days_back: 30,
          state: "dismissed",
        })
      );
      await waitFor(() =>
        expect(table().queryByText("Rockets land on the moon")).not.toBeInTheDocument()
      );
      expect(table().getByText("Another rocket story")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Dismissed (1)" })).toHaveAttribute(
        "aria-pressed",
        "true"
      );

      vi.mocked(api.getArticles).mockResolvedValue(fixedArticles);
      await user.click(screen.getByRole("button", { name: "All (3)" }));
      await waitFor(() =>
        expect(api.getArticles).toHaveBeenLastCalledWith({ limit: 5000, days_back: 30 })
      );
      expect(await table().findByText("Rockets land on the moon")).toBeInTheDocument();
    });
  });

  describe("statistics and processing filter", () => {
    it("counts the articles and narrows the list by status", async () => {
      setUp();
      const { user } = await renderAllPage();
      await user.click(screen.getByText("Details"));

      expect(screen.getByText("Total Articles").previousSibling).toHaveTextContent("3");
      expect(screen.getByRole("button", { name: "Any (3)" })).toBeInTheDocument();

      await user.click(screen.getByRole("button", { name: "Unprocessed (1)" }));
      expect(table().getByText("Raw headline")).toBeInTheDocument();
      expect(table().queryByText("Rockets land on the moon")).not.toBeInTheDocument();

      await user.click(screen.getByRole("button", { name: "AI Selected (1)" }));
      expect(table().getByText("Rockets land on the moon")).toBeInTheDocument();
      expect(table().queryByText("Another rocket story")).not.toBeInTheDocument();

      await user.click(screen.getByRole("button", { name: "Not Selected (1)" }));
      expect(table().getByText("Another rocket story")).toBeInTheDocument();
      expect(table().queryByText("Rockets land on the moon")).not.toBeInTheDocument();

      await user.click(screen.getByRole("button", { name: "Duplicates (1)" }));
      expect(table().getByText("Another rocket story")).toBeInTheDocument();
      expect(table().queryByText("Raw headline")).not.toBeInTheDocument();

      await user.click(screen.getByRole("button", { name: "Processed (2)" }));
      expect(table().queryByText("Raw headline")).not.toBeInTheDocument();
      expect(table().getAllByRole("row")).toHaveLength(3); // header + 2
    });

    it("says so when no article matches", async () => {
      setUp([adjusted]);
      const { user } = await renderAllPage();
      await user.click(screen.getByText("Details"));
      await user.click(screen.getByRole("button", { name: "Duplicates (0)" }));
      expect(screen.getAllByText("No articles found")).toHaveLength(2);
    });
  });

  describe("request filters", () => {
    it("asks for the last month of all articles at first", async () => {
      setUp();
      await renderAllPage();
      expect(api.getArticles).toHaveBeenCalledWith({ limit: 5000, days_back: 30 });
    });

    it("sends days back, category and source to the backend", async () => {
      setUp();
      const { user } = await renderAllPage();
      await screen.findByRole("option", { name: "Feed B" });

      await user.selectOptions(filterSelect("Date"), "7");
      await waitFor(() =>
        expect(api.getArticles).toHaveBeenLastCalledWith({ limit: 5000, days_back: 7 })
      );

      await user.selectOptions(filterSelect("Category"), "Science");
      await waitFor(() =>
        expect(api.getArticles).toHaveBeenLastCalledWith({
          limit: 5000,
          days_back: 7,
          category_id: 2,
        })
      );

      await user.selectOptions(filterSelect("Source"), "Feed B");
      await waitFor(() =>
        expect(api.getArticles).toHaveBeenLastCalledWith({
          limit: 5000,
          days_back: 7,
          category_id: 2,
          feed_id: 12,
        })
      );

      await user.selectOptions(filterSelect("Category"), "All Categories");
      await waitFor(() =>
        expect(api.getArticles).toHaveBeenLastCalledWith({
          limit: 5000,
          days_back: 7,
          feed_id: 12,
        })
      );
    });
  });

  describe("paging", () => {
    const many = Array.from({ length: 60 }, (_, i) =>
      buildArticle({ id: 100 + i, llm_title: `Story ${i + 1}`, summary: "s" })
    );

    it("shows 50 articles a page and moves between pages", async () => {
      setUp(many);
      const { user } = await renderAllPage();

      expect(screen.getByText("Page 1 of 2")).toBeInTheDocument();
      expect(table().getAllByRole("row")).toHaveLength(51);
      expect(table().getByText("Story 50")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();

      await user.click(screen.getByRole("button", { name: "Next" }));
      expect(screen.getByText("Page 2 of 2")).toBeInTheDocument();
      expect(table().getAllByRole("row")).toHaveLength(11);
      expect(table().getByText("Story 51")).toBeInTheDocument();
      expect(table().queryByText("Story 50")).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();

      await user.click(screen.getByRole("button", { name: "Previous" }));
      expect(screen.getByText("Page 1 of 2")).toBeInTheDocument();
    });

    it("goes back to the first page when a filter changes", async () => {
      setUp(many);
      const { user } = await renderAllPage();
      await user.click(screen.getByRole("button", { name: "Next" }));
      await user.click(screen.getByText("Details"));
      await user.click(screen.getByRole("button", { name: "Processed (60)" }));
      expect(screen.getByText("Page 1 of 2")).toBeInTheDocument();
    });

    it("has no paging for a single page", async () => {
      setUp();
      await renderAllPage();
      expect(screen.queryByRole("button", { name: "Next" })).not.toBeInTheDocument();
    });
  });

  describe("row actions", () => {
    it("reprocesses an article after confirmation", async () => {
      setUp();
      vi.mocked(api.reprocessArticle).mockResolvedValue({ message: "ok", processed: true });
      const { user } = await renderAllPage();

      await user.click(
        rowOf("Rockets land on the moon").getByTitle("Recalculate LLM analysis")
      );

      expect(confirmSpy).toHaveBeenCalledWith(
        'Recalculate LLM analysis for "Rockets land on the moon"?'
      );
      await waitFor(() => expect(api.reprocessArticle).toHaveBeenCalledWith(1));
    });

    it("does not reprocess when the user cancels", async () => {
      setUp();
      confirmSpy.mockReturnValue(false);
      const { user } = await renderAllPage();
      await user.click(
        rowOf("Rockets land on the moon").getByTitle("Recalculate LLM analysis")
      );
      expect(api.reprocessArticle).not.toHaveBeenCalled();
    });

    it("downvotes an article and removes a downvote", async () => {
      setUp();
      vi.mocked(api.downvoteArticle).mockResolvedValue({ message: "ok", user_vote: -1 });
      const { user } = await renderAllPage();

      await user.click(rowOf("Rockets land on the moon").getByTitle("Downvote (less like this)"));
      expect(confirmSpy).toHaveBeenLastCalledWith(
        'Downvote "Rockets land on the moon"? Future similar articles will be scored lower.'
      );
      await waitFor(() => expect(api.downvoteArticle).toHaveBeenCalledWith(1));

      await user.click(rowOf("Another rocket story").getByTitle("Remove downvote"));
      expect(confirmSpy).toHaveBeenLastCalledWith('Remove downvote from "Another rocket story"?');
      await waitFor(() => expect(api.downvoteArticle).toHaveBeenCalledWith(2));
    });

    it("explains a score adjustment", async () => {
      setUp();
      vi.mocked(api.explainScoreAdjustment).mockResolvedValue({
        explanation: "It resembles a story you downvoted.",
        has_adjustment: true,
        original_score: 0.9,
        adjusted_score: 0.5,
        brief_reason: "Similar to a downvoted article",
      });
      const { user } = await renderAllPage();

      await user.click(rowOf("Rockets land on the moon").getByTitle("Explain adjustment"));

      expect(await screen.findByText("Score Adjustment Explanation")).toBeInTheDocument();
      expect(await screen.findByText("Similar to a downvoted article")).toBeInTheDocument();
      expect(api.explainScoreAdjustment).toHaveBeenCalledWith(1);

      await user.click(screen.getByRole("button", { name: "Close" }));
      expect(screen.queryByText("Score Adjustment Explanation")).not.toBeInTheDocument();
    });

    it("shows related articles of a duplicate, the leading source first and marked", async () => {
      setUp();
      vi.mocked(api.openArticle).mockResolvedValue(duplicate);
      const openSpy = vi.spyOn(window, "open").mockReturnValue(null);
      vi.mocked(api.getRelatedArticles).mockResolvedValue([
        buildArticle({
          id: 50,
          llm_title: "The original rocket story",
          feed_source_title: "Moon Daily",
          leads_story: true,
        }),
        buildArticle({
          id: 51,
          link: "https://example.com/51",
          llm_title: "A third rocket story",
          feed_source_title: "Orbit Times",
        }),
      ]);
      const { user } = await renderAllPage();

      expect(
        rowOf("Rockets land on the moon").queryByTitle("View related articles")
      ).not.toBeInTheDocument();
      await user.click(rowOf("Another rocket story").getByTitle("View related articles"));

      const lead = await screen.findByTestId("story-lead");
      expect(within(lead).getByText("Leads · Moon Daily")).toBeInTheDocument();
      expect(within(lead).getByText("The original rocket story")).toBeInTheDocument();
      expect(within(lead).queryByText("A third rocket story")).not.toBeInTheDocument();
      expect(screen.getByText(/leads this story/)).toHaveTextContent(
        "Moon Daily leads this story"
      );
      const titles = screen
        .getAllByText(/rocket story/)
        .map((t) => t.textContent)
        .filter((t) => t !== "Another rocket story");
      expect(titles).toEqual(["The original rocket story", "A third rocket story"]);
      expect(api.getRelatedArticles).toHaveBeenCalledWith(2);

      // Opening an article from the list counts as an open
      await user.click(screen.getByText("A third rocket story"));
      expect(openSpy).toHaveBeenCalledWith("https://example.com/51", "_blank");
      await waitFor(() => expect(api.openArticle).toHaveBeenCalledWith(51));
      openSpy.mockRestore();
    });

    it("records an open when the source is viewed from a row", async () => {
      setUp();
      vi.mocked(api.openArticle).mockResolvedValue(adjusted);
      const { user } = await renderAllPage();

      const view = rowOf("Rockets land on the moon").getByRole("link", { name: /View/ });
      view.addEventListener("click", (e) => e.preventDefault());
      await user.click(view);

      await waitFor(() => expect(api.openArticle).toHaveBeenCalledWith(1));
    });

    it("compares selected articles", async () => {
      setUp();
      vi.mocked(api.getArticlesBatch).mockResolvedValue([adjusted, duplicate]);
      const { user } = await renderAllPage();

      await user.click(rowOf("Rockets land on the moon").getByRole("checkbox"));
      const compare = screen.getByRole("button", { name: /Compare \(1\)/ });
      expect(compare).toBeDisabled();

      await user.click(rowOf("Another rocket story").getByRole("checkbox"));
      await user.click(screen.getByRole("button", { name: /Compare \(2\)/ }));

      expect(await screen.findByText("Embedding Similarity Matrix")).toBeInTheDocument();
      expect(api.getArticlesBatch).toHaveBeenCalledWith([1, 2]);
      // cos([1,0], [0.6,0.8]) = 0.6
      expect(screen.getAllByText("0.600")).toHaveLength(2);
      expect(screen.getAllByText("1.000")).toHaveLength(2);

      await user.click(screen.getByRole("button", { name: "Close" }));
      expect(screen.queryByText("Embedding Similarity Matrix")).not.toBeInTheDocument();

      await user.click(screen.getByRole("button", { name: "Clear Selection" }));
      expect(screen.queryByRole("button", { name: /Compare/ })).not.toBeInTheDocument();
    });

    it("selects all articles of the page at once", async () => {
      setUp();
      const { user } = await renderAllPage();
      await user.click(screen.getByTitle("Select all"));
      expect(screen.getByRole("button", { name: /Compare \(3\)/ })).toBeEnabled();
      await user.click(screen.getByTitle("Select all"));
      expect(screen.queryByRole("button", { name: /Compare/ })).not.toBeInTheDocument();
    });
  });

  describe("full update", () => {
    it("starts the full update and tells the user", async () => {
      setUp();
      vi.mocked(api.runFullUpdate).mockResolvedValue({ message: "started" });
      const alertSpy = vi.spyOn(window, "alert").mockImplementation(() => {});
      const { user } = await renderAllPage();

      await user.click(screen.getByRole("button", { name: /Update & Regenerate Today/ }));

      await waitFor(() =>
        expect(alertSpy).toHaveBeenCalledWith(
          expect.stringContaining("Full update started in the background.")
        )
      );
      alertSpy.mockRestore();
    });

    it("shows a failed update", async () => {
      setUp();
      vi.mocked(api.runFullUpdate).mockRejectedValue(new Error("Backend down"));
      const alertSpy = vi.spyOn(window, "alert").mockImplementation(() => {});
      const { user } = await renderAllPage();

      await user.click(screen.getByRole("button", { name: /Update & Regenerate Today/ }));

      await waitFor(() => expect(alertSpy).toHaveBeenCalledWith("Update failed: Backend down"));
      alertSpy.mockRestore();
    });
  });

  describe("mobile list", () => {
    it("offers the same row actions with labels", async () => {
      setUp();
      vi.mocked(api.reprocessArticle).mockResolvedValue({ message: "ok", processed: true });
      const { user } = await renderAllPage();

      const mobileCard = within(
        screen
          .getAllByText("Another rocket story")
          .find((el) => !el.closest("table"))!
          .closest("div.bg-white") as HTMLElement
      );
      expect(mobileCard.getByRole("link", { name: "View Article" })).toHaveAttribute(
        "href",
        duplicate.link
      );
      expect(mobileCard.getByRole("button", { name: "Downvoted" })).toBeInTheDocument();
      expect(mobileCard.getByRole("button", { name: "Related" })).toBeInTheDocument();

      await user.click(mobileCard.getByRole("button", { name: "Reprocess" }));
      await waitFor(() => expect(api.reprocessArticle).toHaveBeenCalledWith(2));
    });
  });
});
