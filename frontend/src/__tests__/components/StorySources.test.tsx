import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import HomePage from "../../pages/HomePage";
import CategoryPage from "../../pages/CategoryPage";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import { buildArticle, buildCategory, buildNewspaper } from "../../test/mockData";
import type { Article, StorySource } from "../../types";

vi.mock("../../services/api");
vi.mock("../../contexts/AuthContext", async () => (await import("../../test/apiMock")).loggedInAuth);

const source = (overrides: Partial<StorySource>): StorySource => ({
  id: 10,
  title: "Original title",
  llm_title: null,
  link: "https://example.com/source",
  feed_source_title: "Source",
  language: null,
  is_paywalled: false,
  is_read: false,
  ...overrides,
});

const lead = buildArticle({
  id: 1,
  llm_title: "Battery plant opens",
  feed_source_title: "Science Weekly",
  language: "en",
  story_sources: [
    source({
      id: 2,
      llm_title: "Une usine de batteries ouvre",
      link: "https://planet.example/batterie",
      feed_source_title: "Le Quotidien",
      language: "fr",
    }),
    source({
      id: 3,
      llm_title: "Battery factory opens its doors",
      link: "https://daily.example/battery",
      feed_source_title: "Daily Planet",
      language: "en",
    }),
    source({ id: 4, llm_title: "Older article", feed_source_title: "Old News" }),
    source({
      id: 6,
      llm_title: "Untitled feed",
      feed_source_title: null,
      source_name: null,
      link: "https://www.morning.example/x",
    }),
  ],
});
const alone = buildArticle({ id: 5, llm_title: "Council votes budget" });

let openSpy: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  mockApiDefaults();
  vi.mocked(api.getTodayNewspaper).mockResolvedValue(buildNewspaper({ id: 5 }));
  vi.mocked(api.getNewspaperArticles).mockResolvedValue([lead, alone] as Article[]);
  vi.mocked(api.updateArticle).mockImplementation(async (id, patch) =>
    buildArticle({ id, ...patch })
  );
  openSpy = vi.spyOn(window, "open").mockReturnValue(null);
});

afterEach(() => openSpy.mockRestore());

async function renderFrontPage(viewMode: "grid" | "list") {
  localStorage.setItem("article-view-mode", viewMode);
  renderPage(<HomePage />);
  await screen.findByText("Battery plant opens");
}

const sourcesOf = (title: string) => {
  const story = screen.getByText(title).closest("article, div.border") as HTMLElement;
  return within(within(story).getByLabelText("Other sources"));
};

describe.each(["grid", "list"] as const)("A story (%s view)", (viewMode) => {
  it("lists its other sources, with a language only where it differs", async () => {
    await renderFrontPage(viewMode);
    const sources = sourcesOf("Battery plant opens");

    expect(sources.getByText("Le Quotidien")).toBeInTheDocument();
    expect(sources.getByText("FR")).toBeInTheDocument();
    expect(sources.getByText("Daily Planet")).toBeInTheDocument();
    expect(sources.queryByText("EN")).not.toBeInTheDocument();
    // An article without a known language shows no label
    expect(sources.getAllByRole("link")).toHaveLength(4);
    // A source without a name is named after its site
    expect(sources.getByText("morning.example")).toBeInTheDocument();
    expect(sources.getByRole("link", { name: /Old News/ }).textContent).not.toMatch(
      /\(|[A-Z]{2}$/
    );
  });

  it("shows its other articles nowhere else on the page", async () => {
    await renderFrontPage(viewMode);
    expect(screen.getAllByText("Le Quotidien")).toHaveLength(1);
    expect(screen.queryByRole("heading", { name: "Une usine de batteries ouvre" })).toBeNull();
    // An article on its own lists nothing
    const single = screen.getByText("Council votes budget").closest("article, div.border")!;
    expect(within(single as HTMLElement).queryByLabelText("Other sources")).toBeNull();
  });

  it("opens a source at its source and marks it opened", async () => {
    await renderFrontPage(viewMode);
    sourcesOf("Battery plant opens").getByText("Le Quotidien").click();

    expect(openSpy).toHaveBeenCalledWith("https://planet.example/batterie", "_blank");
    await waitFor(() => expect(api.openArticle).toHaveBeenCalledWith(2));
  });
});

describe("Dismissing a story", () => {
  it("is offered on Today", async () => {
    await renderFrontPage("grid");
    const story = screen.getByText("Battery plant opens").closest("article") as HTMLElement;
    within(story).getByRole("button", { name: /dismiss/i }).click();
    await waitFor(() =>
      expect(api.updateArticle).toHaveBeenCalledWith(1, { is_dismissed: true })
    );
  });

  it("is not offered on a section page, which keeps dismissed stories", async () => {
    vi.mocked(api.getCategories).mockResolvedValue([
      buildCategory({ id: 1, slug: "science", name: "Science" }),
    ]);
    renderPage(<CategoryPage />, { route: "/category/science", path: "/category/:slug" });
    await screen.findByText("Battery plant opens");
    expect(vi.mocked(api.getNewspaperArticles)).toHaveBeenCalledWith(5, "science");
    const story = screen.getByText("Battery plant opens").closest("article") as HTMLElement;
    expect(within(story).queryByRole("button", { name: /dismiss/i })).not.toBeInTheDocument();
    expect(within(story).getByLabelText("Other sources")).toBeInTheDocument();
  });
});
