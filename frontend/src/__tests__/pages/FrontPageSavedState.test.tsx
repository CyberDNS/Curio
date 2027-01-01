import { describe, it, expect, beforeEach, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import HomePage from "../../pages/HomePage";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import { buildArticle, buildNewspaper } from "../../test/mockData";
import { resetShownRecorder } from "../../hooks/useRecordShown";

vi.mock("../../services/api");
vi.mock("../../contexts/AuthContext", async () => (await import("../../test/apiMock")).loggedInAuth);

const kept = buildArticle({
  id: 1,
  llm_title: "Story kept for later",
  is_saved: true,
  saved_article_id: 40,
});
const other = buildArticle({
  id: 2,
  llm_title: "Story not kept",
  is_saved: false,
  saved_article_id: null,
});

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  mockApiDefaults();
  resetShownRecorder();
  vi.mocked(api.getTodayNewspaper).mockResolvedValue(
    buildNewspaper({ id: 5, structure: { today: [1, 2], categories: {} } })
  );
  vi.mocked(api.getNewspaperArticles).mockResolvedValue([kept, other]);
});

describe("saved state on the front page", () => {
  it("comes with the articles: no card asks on its own", async () => {
    renderPage(<HomePage />);
    await screen.findByText("Story kept for later");

    expect(screen.getAllByTitle("Remove from saved")).toHaveLength(1);
    expect(screen.getAllByTitle("Save article")).toHaveLength(1);
    expect(api.checkArticleSaved).not.toHaveBeenCalled();
  });

  it("follows unsaving right away", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.mocked(api.unsaveArticle).mockResolvedValue();
    renderPage(<HomePage />);
    await screen.findByText("Story kept for later");

    await userEvent.click(screen.getByTitle("Remove from saved"));

    expect(api.unsaveArticle).toHaveBeenCalledWith(40);
    await waitFor(() =>
      expect(screen.queryByTitle("Remove from saved")).not.toBeInTheDocument()
    );
    expect(screen.getAllByTitle("Save article")).toHaveLength(2);
    // Only the card that changed asks again
    expect(vi.mocked(api.checkArticleSaved).mock.calls).toEqual([[1]]);
  });
});
