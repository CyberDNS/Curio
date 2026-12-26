import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import SavedArticlesPage from "../../pages/SavedArticlesPage";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import { buildArticle, buildSavedArticle, buildTag } from "../../test/mockData";
import type { SavedArticleWithArticle } from "../../types";

vi.mock("../../services/api");

const ai = buildTag("ai", { usage_count: 1 });
const climate = buildTag("climate", { usage_count: 1 });
const robots = buildSavedArticle(buildArticle({ id: 1, llm_title: "Robots learn to cook" }), [ai], { id: 31 });
const glaciers = buildSavedArticle(buildArticle({ id: 2, llm_title: "Glaciers melt faster" }), [climate], { id: 32 });

/** The saved articles the backend holds; tests change it to simulate updates */
let saved: SavedArticleWithArticle[];

/** The saved article's box: its card plus its tags */
const savedEntry = (title: string) =>
  within(screen.getByText(title).closest("div.rounded-lg") as HTMLElement);

let confirmSpy: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  mockApiDefaults();
  saved = [robots, glaciers];
  vi.mocked(api.getTags).mockResolvedValue([ai, climate]);
  vi.mocked(api.getSavedArticles).mockImplementation(async (params) =>
    saved.filter(
      (s) => !params?.tags || params.tags.every((t) => s.tags.some((tag) => tag.name === t))
    )
  );
  vi.mocked(api.checkArticleSaved).mockImplementation(async (articleId) => {
    const entry = saved.find((s) => s.article_id === articleId);
    return { is_saved: !!entry, saved_article_id: entry?.id ?? null };
  });
  confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
});

afterEach(() => confirmSpy.mockRestore());

async function renderSavedPage() {
  const view = renderPage(<SavedArticlesPage />, { route: "/saved" });
  await screen.findByText("Robots learn to cook");
  return view;
}

describe("Saved articles page", () => {
  it("lists the saved articles with their tags", async () => {
    await renderSavedPage();

    expect(screen.getByText("Glaciers melt faster")).toBeInTheDocument();
    expect(savedEntry("Robots learn to cook").getByText("ai")).toBeInTheDocument();
    expect(savedEntry("Glaciers melt faster").getByText("climate")).toBeInTheDocument();
    expect(api.getSavedArticles).toHaveBeenCalledWith({ tags: undefined });
  });

  it("filters by tag", async () => {
    const { user } = await renderSavedPage();
    const filter = within(screen.getByText("Filter by Tags").parentElement!);

    await user.click(filter.getByRole("button", { name: /climate/ }));

    await waitFor(() =>
      expect(screen.queryByText("Robots learn to cook")).not.toBeInTheDocument()
    );
    expect(screen.getByText("Glaciers melt faster")).toBeInTheDocument();
    expect(api.getSavedArticles).toHaveBeenLastCalledWith({ tags: ["climate"] });

    await user.click(filter.getByRole("button", { name: "Clear filters" }));
    expect(await screen.findByText("Robots learn to cook")).toBeInTheDocument();
  });

  it("removes an article from the saved articles", async () => {
    vi.mocked(api.unsaveArticle).mockImplementation(async (id) => {
      saved = saved.filter((s) => s.id !== id);
    });
    const { user } = await renderSavedPage();

    await user.click(
      await savedEntry("Robots learn to cook").findByTitle("Remove from saved")
    );

    expect(confirmSpy).toHaveBeenCalledWith("Remove this article from saved articles?");
    await waitFor(() => expect(api.unsaveArticle).toHaveBeenCalledWith(31));
    await waitFor(() =>
      expect(screen.queryByText("Robots learn to cook")).not.toBeInTheDocument()
    );
    expect(screen.getByText("Glaciers melt faster")).toBeInTheDocument();
  });

  it("changes the tags of a saved article", async () => {
    vi.mocked(api.updateSavedArticleTags).mockImplementation(async (id, { tag_names }) => {
      saved = saved.map((s) =>
        s.id === id ? { ...s, tags: tag_names.map((name) => buildTag(name)) } : s
      );
      return saved.find((s) => s.id === id)!;
    });
    const { user } = await renderSavedPage();
    const entry = savedEntry("Robots learn to cook");

    await user.click(entry.getByTitle("Edit tags"));
    await user.type(entry.getByPlaceholderText("Add tag..."), "Kitchen{Enter}");
    await user.click(entry.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(api.updateSavedArticleTags).toHaveBeenCalledWith(31, {
        tag_names: ["ai", "kitchen"],
      })
    );
    expect(await savedEntry("Robots learn to cook").findByText("kitchen")).toBeInTheDocument();
  });

  it("says when nothing is saved", async () => {
    saved = [];
    renderPage(<SavedArticlesPage />, { route: "/saved" });

    expect(await screen.findByText("No saved articles yet")).toBeInTheDocument();
  });
});
