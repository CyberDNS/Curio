import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import HomePage from "../../pages/HomePage";
import CategoryPage from "../../pages/CategoryPage";
import Navigation from "../../components/Layout/Navigation";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import { showElement } from "../../test/intersectionObserver";
import {
  resetShownRecorder,
  SHOWN_AFTER_MS,
  SHOWN_BATCH_MS,
} from "../../hooks/useRecordShown";
import {
  NEWER_EDITION_CHECK_MS,
  RETURN_AFTER_HIDDEN_MS,
} from "../../components/Articles/NewspaperView";
import {
  buildArticle,
  buildCategory,
  buildNewspaper,
} from "../../test/mockData";
import type { Article, Newspaper } from "../../types";

vi.mock("../../services/api");
vi.mock("../../contexts/AuthContext", async () => (await import("../../test/apiMock")).loggedInAuth);

const tech = buildCategory({ id: 7, name: "Tech", slug: "tech" });
const story = buildArticle({ id: 1, llm_title: "Only story", is_read: false, is_shown: false });
const later = buildArticle({ id: 2, llm_title: "Story that arrived later" });

/** What the server holds */
let stored: Newspaper;
let pageArticles: Article[];
let counts: Record<string, number>;

const countCalls = () => vi.mocked(api.getUnreadCounts).mock.calls.length;
const articleListCalls = () => vi.mocked(api.getNewspaperArticles).mock.calls.length;
const card = (title: string) =>
  within(screen.getByText(title).closest("article, div.border") as HTMLElement);
/** The dot of a menu entry */
const dotOf = (name: RegExp) =>
  screen.getByRole("link", { name }).querySelector(".bg-red-500");

function setVisibility(state: "hidden" | "visible") {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => state,
  });
  document.dispatchEvent(new Event("visibilitychange"));
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(new Date("2026-12-27T12:00:00"));
  vi.clearAllMocks();
  localStorage.clear();
  localStorage.setItem("article-view-mode", "list");
  mockApiDefaults();
  resetShownRecorder();
  stored = buildNewspaper({
    id: 5,
    structure: { today: [1], categories: { tech: [1] } },
  });
  pageArticles = [story];
  counts = { today: 1, tech: 1 };
  vi.mocked(api.getCategories).mockResolvedValue([tech]);
  vi.mocked(api.getUnreadCounts).mockImplementation(async () => ({ ...counts }));
  let rebuilds = 0;
  vi.mocked(api.getTodayNewspaper).mockImplementation(async (fresh) => {
    if (fresh) {
      // Putting the edition together again stores it with a new time
      rebuilds += 1;
      stored = { ...stored, updated_at: `2026-12-27T10:0${rebuilds}:00Z` };
    }
    return stored;
  });
  vi.mocked(api.getNewspaperArticles).mockImplementation(async () => pageArticles);
  vi.spyOn(window, "open").mockReturnValue(null);
  // The menu measures its entries; jsdom has nothing to measure with
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    }
  );
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  setVisibility("visible");
});

async function renderWithMenu() {
  const view = renderPage(
    <>
      <Navigation />
      <HomePage />
    </>
  );
  await screen.findByText("Only story");
  await waitFor(() => expect(dotOf(/Today/)).not.toBeNull());
  return view;
}

describe("The menu's counts follow reading at once", () => {
  it("drops the dot once a seen batch is confirmed, without reloading the page", async () => {
    await renderWithMenu();
    const before = countCalls();
    const lists = articleListCalls();

    counts = { today: 0, tech: 0 };
    showElement(screen.getByText("Only story").closest("article, div.border")!);
    // On screen for a second, then the batch: well within the aimed 3 seconds
    await act(() => vi.advanceTimersByTimeAsync(SHOWN_AFTER_MS + SHOWN_BATCH_MS + 100));

    expect(api.markArticlesShown).toHaveBeenCalledWith([1]);
    await waitFor(() => expect(countCalls()).toBeGreaterThan(before));
    await waitFor(() => expect(dotOf(/Today/)).toBeNull());
    expect(articleListCalls()).toBe(lists);
  });

  it("asks again after opening an article", async () => {
    const { user } = await renderWithMenu();
    const before = countCalls();

    await user.click(screen.getByRole("heading", { name: "Only story" }));

    await waitFor(() => expect(api.openArticle).toHaveBeenCalledWith(1));
    await waitFor(() => expect(countCalls()).toBeGreaterThan(before));
  });

  it("asks again after dismissing and after bringing back", async () => {
    const { user } = await renderWithMenu();
    const lists = articleListCalls();
    let before = countCalls();

    await user.click(card("Only story").getByRole("button", { name: "Dismiss" }));
    await waitFor(() => expect(countCalls()).toBeGreaterThan(before));
    // Dismissed is seen: no "New" mark, also once it is brought back
    expect(card("Only story").getByText("New")).not.toBeVisible();

    before = countCalls();
    await user.click(card("Only story").getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(countCalls()).toBeGreaterThan(before));
    expect(card("Only story").getByText("New")).not.toBeVisible();
    expect(articleListCalls()).toBe(lists);
  });

  it("asks again when the page is put together again", async () => {
    await renderWithMenu();
    const before = countCalls();

    setVisibility("hidden");
    await act(() => vi.advanceTimersByTimeAsync(RETURN_AFTER_HIDDEN_MS + 1000));
    setVisibility("visible");

    await waitFor(() => expect(countCalls()).toBeGreaterThan(before));
  });
});

describe("A section page offers stories it does not show yet", () => {
  async function renderSection() {
    pageArticles = [{ ...story, is_shown: true }];
    counts = { today: 0, tech: 0 };
    const view = renderPage(<CategoryPage />, {
      route: "/category/tech",
      path: "/category/:slug",
    });
    await screen.findByText("Only story");
    return view;
  }

  it("shows the hint when the stored section holds a story not yet seen", async () => {
    const { user } = await renderSection();
    expect(screen.queryByRole("button", { name: /New articles/ })).not.toBeInTheDocument();

    stored = { ...stored, structure: { ...stored.structure, categories: { tech: [2, 1] } } };
    counts = { today: 0, tech: 1 };
    await act(() => vi.advanceTimersByTimeAsync(NEWER_EDITION_CHECK_MS + 1000));

    const hint = await screen.findByRole("button", { name: /New articles/ });
    pageArticles = [later, { ...story, is_shown: true }];
    await user.click(hint);

    expect(await screen.findByText("Story that arrived later")).toBeInTheDocument();
  });

  it("stays quiet when the section only got stories already seen", async () => {
    await renderSection();

    // A seen story left Today for this section: nothing new for the reader
    stored = { ...stored, structure: { ...stored.structure, categories: { tech: [2, 1] } } };
    await act(() => vi.advanceTimersByTimeAsync(NEWER_EDITION_CHECK_MS + 1000));
    await act(() => vi.advanceTimersByTimeAsync(1000));

    expect(screen.queryByRole("button", { name: /New articles/ })).not.toBeInTheDocument();
  });
});
