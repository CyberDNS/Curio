import { describe, it, expect, beforeEach, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import HomePage from "../../pages/HomePage";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import { buildArticle, buildNewspaper } from "../../test/mockData";
import type { Article, StorySource } from "../../types";

vi.mock("../../services/api");
vi.mock("../../contexts/AuthContext", async () => (await import("../../test/apiMock")).loggedInAuth);

const seen: StorySource = {
  id: 10,
  title: "A battery that charges in five minutes",
  llm_title: null,
  link: "https://morning-post.example/battery",
  feed_source_title: "Morning Post",
  language: "en",
  is_paywalled: false,
  is_read: true,
  earlier: true,
};

const update = buildArticle({
  id: 11,
  llm_title: "Battery factory opens a year early",
  feed_source_title: "Wire",
  update_of_id: 10,
  update_of: seen,
  story_sources: [
    seen,
    {
      ...seen,
      id: 12,
      title: "Republished battery news",
      link: "https://wire.example/again",
      feed_source_title: "Science Weekly",
      is_read: false,
      earlier: false,
    },
  ],
});
const regular = buildArticle({ id: 1, llm_title: "Bridge reopens" });

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  mockApiDefaults();
  vi.mocked(api.getTodayNewspaper).mockResolvedValue(buildNewspaper({ id: 5 }));
  vi.mocked(api.getNewspaperArticles).mockResolvedValue([update, regular] as Article[]);
  vi.mocked(api.getRelatedArticles).mockResolvedValue([
    { ...update, leads_story: true, story_sources: [], update_of: null },
    buildArticle({
      id: 10,
      title: seen.title,
      llm_title: null,
      feed_source_title: "Morning Post",
      is_read: true,
      is_duplicate: true,
      duplicate_of_id: 11,
      earlier: true,
    }),
  ] as Article[]);
});

const card = (title: string) =>
  within(screen.getByText(title).closest("article, div.border") as HTMLElement);

describe.each(["grid", "list"] as const)("A story that came back as an update (%s view)", (viewMode) => {
  beforeEach(async () => {
    localStorage.setItem("article-view-mode", viewMode);
    renderPage(<HomePage />);
    await screen.findByText("Battery factory opens a year early");
  });

  it("is marked as an update and names what the reader saw", () => {
    const story = card("Battery factory opens a year early");
    expect(story.getByText("Update")).toBeInTheDocument();
    expect(story.getByText("A battery that charges in five minutes")).toBeInTheDocument();
    expect(story.getByText("· seen")).toBeInTheDocument();
  });

  it("lists only the newer sources as other sources", () => {
    const story = card("Battery factory opens a year early");
    expect(story.getByText("Science Weekly")).toBeInTheDocument();
    expect(story.queryByText("Morning Post")).toBeNull();
  });

  it("reaches the earlier, seen article", async () => {
    await userEvent.click(screen.getByTitle("Show the earlier articles of this story"));
    expect(await screen.findByText("Related Articles")).toBeInTheDocument();
    expect(api.getRelatedArticles).toHaveBeenCalledWith(11);
    const earlier = within(await screen.findByTestId("story-earlier"));
    expect(earlier.getByText("Earlier · you saw this")).toBeInTheDocument();
    expect(earlier.getByText("A battery that charges in five minutes")).toBeInTheDocument();
  });

  it("leaves regular stories unmarked", () => {
    expect(card("Bridge reopens").queryByText("Update")).toBeNull();
    expect(screen.getAllByText("Update")).toHaveLength(1);
  });
});
