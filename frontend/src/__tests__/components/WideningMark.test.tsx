import { describe, it, expect, beforeEach, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import HomePage from "../../pages/HomePage";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import { buildArticle, buildNewspaper } from "../../test/mockData";
import type { Article } from "../../types";

vi.mock("../../services/api");
vi.mock("../../contexts/AuthContext", async () => (await import("../../test/apiMock")).loggedInAuth);

const regular = buildArticle({ id: 1, llm_title: "Battery plant opens" });
const widening = buildArticle({
  id: 2,
  llm_title: "Beekeepers count a good year",
  widens_view: true,
  widens_view_section: "Science",
});
const withoutSection = buildArticle({
  id: 3,
  llm_title: "A quiet village festival",
  widens_view: true,
  widens_view_section: null,
});

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  mockApiDefaults();
  vi.mocked(api.getTodayNewspaper).mockResolvedValue(buildNewspaper({ id: 5 }));
  vi.mocked(api.getNewspaperArticles).mockResolvedValue([
    regular,
    widening,
    withoutSection,
  ] as Article[]);
});

const card = (title: string) =>
  within(screen.getByText(title).closest("article, div.border") as HTMLElement);

describe.each(["grid", "list"] as const)("A loosely related story (%s view)", (viewMode) => {
  beforeEach(async () => {
    localStorage.setItem("article-view-mode", viewMode);
    renderPage(<HomePage />);
    await screen.findByText("Battery plant opens");
  });

  it("says why it is there, with its section", () => {
    const story = card("Beekeepers count a good year");
    expect(story.getByText("Beside your interests")).toBeInTheDocument();
    expect(story.getByText("· Science")).toBeInTheDocument();
  });

  it("is marked also without a section", () => {
    const story = card("A quiet village festival");
    expect(story.getByText("Beside your interests")).toBeInTheDocument();
    expect(story.queryByText(/^·/)).toBeNull();
  });

  it("leaves regular stories unmarked", () => {
    expect(card("Battery plant opens").queryByText("Beside your interests")).toBeNull();
    expect(screen.getAllByText("Beside your interests")).toHaveLength(2);
  });
});
