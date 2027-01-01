import { describe, it, expect, beforeEach, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import { format, subDays } from "date-fns";
import HomePage from "../../pages/HomePage";
import CategoryPage from "../../pages/CategoryPage";
import Header from "../../components/Layout/Header";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import { buildArticle, buildCategory, buildNewspaper } from "../../test/mockData";

vi.mock("../../services/api");
vi.mock("../../contexts/AuthContext", async () => (await import("../../test/apiMock")).loggedInAuth);

const day = (date: Date) => format(date, "yyyy-MM-dd");
const today = new Date();
const yesterday = subDays(today, 1);

const todayPaper = buildNewspaper({ id: 5, date: day(today) });
const yesterdayPaper = buildNewspaper({ id: 6, date: day(yesterday) });
const frontPage = [
  buildArticle({ llm_title: "Front page story", relevance_score: 0.9 }),
  buildArticle({ llm_title: "Second front page story", relevance_score: 0.5 }),
];
const yesterdayStory = buildArticle({ llm_title: "Yesterday's lead story" });

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  mockApiDefaults();
  vi.mocked(api.getTodayNewspaper).mockResolvedValue(todayPaper);
  vi.mocked(api.getNewspaperByDate).mockImplementation(async (date) => {
    if (date === yesterdayPaper.date) return yesterdayPaper;
    throw new Error("no newspaper");
  });
  vi.mocked(api.getNewspaperArticles).mockImplementation(async (id) =>
    id === todayPaper.id ? frontPage : id === yesterdayPaper.id ? [yesterdayStory] : []
  );
});

describe("Newspaper (home page)", () => {
  it("shows today's front page", async () => {
    renderPage(<HomePage />);

    expect(await screen.findByText("Front page story")).toBeInTheDocument();
    expect(screen.getByText("Second front page story")).toBeInTheDocument();
    expect(api.getTodayNewspaper).toHaveBeenCalled();
    expect(api.getNewspaperArticles).toHaveBeenCalledWith(5, "today");
    expect(screen.queryByText("No newspaper edition yet")).not.toBeInTheDocument();
  });

  it("loads the newspaper of the day the reader picks", async () => {
    vi.mocked(api.getAvailableNewspaperDates).mockResolvedValue([
      day(today),
      day(yesterday),
    ]);
    const { user } = renderPage(
      <>
        <Header />
        <HomePage />
      </>
    );
    await screen.findByText("Front page story");

    await user.click(screen.getByRole("button", { name: /TODAY/ }));
    const yesterdayButton = await screen.findByRole("button", {
      name: new RegExp(format(yesterday, "MMMM d, yyyy")),
    });
    await waitFor(() => expect(yesterdayButton).toBeEnabled());
    await user.click(yesterdayButton);

    expect(await screen.findByText("Yesterday's lead story")).toBeInTheDocument();
    expect(api.getNewspaperByDate).toHaveBeenCalledWith(day(yesterday));
    expect(api.getNewspaperArticles).toHaveBeenCalledWith(6, "today");
    expect(screen.queryByText("Front page story")).not.toBeInTheDocument();
  });

  it("falls back to the latest articles while no newspaper exists", async () => {
    vi.mocked(api.getTodayNewspaper).mockRejectedValue(
      Object.assign(new Error("Not found"), { response: { status: 404 } })
    );
    vi.mocked(api.getArticles).mockResolvedValue([
      buildArticle({ llm_title: "Fresh unsorted story" }),
    ]);
    renderPage(<HomePage />);

    expect(await screen.findByText("Fresh unsorted story")).toBeInTheDocument();
    expect(screen.getByText("No newspaper edition yet")).toBeInTheDocument();
    expect(api.getArticles).toHaveBeenCalledWith({ limit: 100 });
  });
});

describe("Category page", () => {
  const technology = buildCategory({ name: "Technology", slug: "technology" });
  const science = buildCategory({ name: "Science", slug: "science" });

  beforeEach(() => {
    vi.mocked(api.getCategories).mockResolvedValue([technology, science]);
    vi.mocked(api.getNewspaperArticles).mockImplementation(async (_id, section) => {
      if (section === "technology") return [buildArticle({ llm_title: "New chip released" })];
      if (section === "science") return [buildArticle({ llm_title: "Comet spotted" })];
      return frontPage;
    });
  });

  it("shows only the articles of the category's section", async () => {
    renderPage(<CategoryPage />, {
      route: "/category/technology",
      path: "/category/:slug",
    });

    expect(await screen.findByRole("heading", { name: "Technology" })).toBeInTheDocument();
    expect(await screen.findByText("New chip released")).toBeInTheDocument();
    expect(api.getNewspaperArticles).toHaveBeenCalledWith(5, "technology");
    expect(api.getNewspaperArticles).not.toHaveBeenCalledWith(5, "today");
    expect(screen.queryByText("Comet spotted")).not.toBeInTheDocument();
    expect(screen.queryByText("Front page story")).not.toBeInTheDocument();
  });

  it("says so for an unknown category", async () => {
    renderPage(<CategoryPage />, {
      route: "/category/sports",
      path: "/category/:slug",
    });

    expect(await screen.findByText("Category not found")).toBeInTheDocument();
    expect(api.getNewspaperArticles).not.toHaveBeenCalled();
  });

  it("says so when the section is empty", async () => {
    vi.mocked(api.getNewspaperArticles).mockResolvedValue([]);
    renderPage(<CategoryPage />, {
      route: "/category/science",
      path: "/category/:slug",
    });

    expect(await screen.findByText("No articles in this section.")).toBeInTheDocument();
  });
});
