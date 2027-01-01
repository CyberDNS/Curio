import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, screen } from "@testing-library/react";
import HomePage from "../../pages/HomePage";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import { buildArticle, buildNewspaper } from "../../test/mockData";
import { resetShownRecorder } from "../../hooks/useRecordShown";
import {
  NEWER_EDITION_CHECK_MS,
  RETURN_AFTER_HIDDEN_MS,
} from "../../components/Articles/NewspaperView";
import type { Article, Newspaper } from "../../types";

vi.mock("../../services/api");
vi.mock("../../contexts/AuthContext", async () => (await import("../../test/apiMock")).loggedInAuth);

const first = buildArticle({ id: 1, llm_title: "First story" });
const second = buildArticle({ id: 2, llm_title: "Second story" });
const arrived = buildArticle({ id: 3, llm_title: "Story that arrived later" });

/** What the server holds: the stored edition and its front-page articles */
let stored: Newspaper;
let frontPage: Article[];
let rebuilds: number;

const titles = () =>
  screen
    .getAllByRole("heading", { level: 2 })
    .map((h) => h.textContent);

/** The fetcher adds an article and the scheduler stores a newer edition */
function newerEditionArrives() {
  stored = { ...stored, structure: { ...stored.structure, today: [1, 2, 3] } };
  frontPage = [arrived, first, second];
}

function setVisibility(state: "hidden" | "visible") {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => state,
  });
  document.dispatchEvent(new Event("visibilitychange"));
}

const articleListCalls = () => vi.mocked(api.getNewspaperArticles).mock.calls.length;
const freshCalls = () =>
  vi.mocked(api.getTodayNewspaper).mock.calls.filter(([fresh]) => fresh).length;

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(new Date("2026-12-27T12:00:00"));
  vi.clearAllMocks();
  localStorage.clear();
  mockApiDefaults();
  resetShownRecorder();
  rebuilds = 0;
  stored = buildNewspaper({ id: 5, structure: { today: [1, 2], categories: {} } });
  frontPage = [first, second];
  vi.mocked(api.getTodayNewspaper).mockImplementation(async (fresh) => {
    if (fresh) {
      // Putting the edition together again stores it with a new time
      rebuilds += 1;
      stored = { ...stored, updated_at: `2026-12-27T10:0${rebuilds}:00Z` };
    }
    return stored;
  });
  vi.mocked(api.getNewspaperArticles).mockImplementation(async () => frontPage);
});

afterEach(() => {
  vi.useRealTimers();
  setVisibility("visible");
});

async function renderFrontPage() {
  const view = renderPage(<HomePage />);
  await screen.findByText("First story");
  return view;
}

describe("The front page holds still", () => {
  it("puts the edition together when it opens", async () => {
    await renderFrontPage();

    expect(api.getTodayNewspaper).toHaveBeenCalledWith(true, "today");
    expect(freshCalls()).toBe(1);
    expect(articleListCalls()).toBe(1);
  });

  it("does not change on its own, also when a newer edition arrives", async () => {
    await renderFrontPage();

    await act(() => vi.advanceTimersByTimeAsync(2 * 60 * 1000));
    newerEditionArrives();
    await act(() => vi.advanceTimersByTimeAsync(5 * 60 * 1000));

    expect(articleListCalls()).toBe(1);
    expect(freshCalls()).toBe(1);
    expect(titles()).toEqual(["First story", "Second story"]);
    expect(screen.queryByText("Story that arrived later")).not.toBeInTheDocument();
  });

  it("shows a hint for a newer edition and rebuilds only when it is clicked", async () => {
    const { user } = await renderFrontPage();
    expect(screen.queryByRole("button", { name: /New articles/ })).not.toBeInTheDocument();

    newerEditionArrives();
    await act(() => vi.advanceTimersByTimeAsync(NEWER_EDITION_CHECK_MS + 1000));

    const hint = await screen.findByRole("button", { name: /New articles/ });
    // The check reads the stored edition, never an article list
    expect(articleListCalls()).toBe(1);
    expect(titles()).toEqual(["First story", "Second story"]);

    // It stays until the reader acts on it
    await act(() => vi.advanceTimersByTimeAsync(3 * NEWER_EDITION_CHECK_MS));
    expect(screen.getByRole("button", { name: /New articles/ })).toBeInTheDocument();
    expect(articleListCalls()).toBe(1);

    await user.click(hint);

    expect(await screen.findByText("Story that arrived later")).toBeInTheDocument();
    expect(freshCalls()).toBe(2);
    expect(articleListCalls()).toBe(2);
    expect(titles()).toEqual(["Story that arrived later", "First story", "Second story"]);
    expect(screen.queryByRole("button", { name: /New articles/ })).not.toBeInTheDocument();
  });

  it("rebuilds when the reader comes back to a tab hidden for a while", async () => {
    await renderFrontPage();
    newerEditionArrives();

    setVisibility("hidden");
    await act(() => vi.advanceTimersByTimeAsync(RETURN_AFTER_HIDDEN_MS + 1000));
    act(() => setVisibility("visible"));

    expect(await screen.findByText("Story that arrived later")).toBeInTheDocument();
    expect(freshCalls()).toBe(2);
  });

  it("does not rebuild after a short look at another tab", async () => {
    await renderFrontPage();
    newerEditionArrives();

    setVisibility("hidden");
    await act(() => vi.advanceTimersByTimeAsync(2 * 60 * 1000));
    act(() => setVisibility("visible"));
    await act(() => vi.advanceTimersByTimeAsync(1000));

    expect(freshCalls()).toBe(1);
    expect(articleListCalls()).toBe(1);
    expect(titles()).toEqual(["First story", "Second story"]);
  });

  it("rebuilds when the reader navigates back to Today", async () => {
    const view = await renderFrontPage();
    view.unmount();
    newerEditionArrives();

    // The cache of the earlier visit is kept, as when navigating in the app
    renderPage(<HomePage />, { queryClient: view.queryClient });
    await screen.findByText("Story that arrived later");
    expect(freshCalls()).toBe(2);
  });
});

describe("Today's edition brings its articles along", () => {
  beforeEach(() => {
    // As the server answers: a fresh edition asked for with a section
    // carries that section's articles
    vi.mocked(api.getTodayNewspaper).mockImplementation(async (fresh, section) => {
      if (fresh) {
        rebuilds += 1;
        stored = { ...stored, updated_at: `2026-12-27T10:0${rebuilds}:00Z` };
      }
      return section ? { ...stored, articles: frontPage } : stored;
    });
  });

  it("shows the first article without a second request", async () => {
    await renderFrontPage();

    expect(api.getTodayNewspaper).toHaveBeenCalledWith(true, "today");
    expect(titles()).toEqual(["First story", "Second story"]);
    expect(articleListCalls()).toBe(0);
  });

  it("holds still, and coming back shows what is new in one request", async () => {
    const { user } = await renderFrontPage();

    newerEditionArrives();
    await act(() => vi.advanceTimersByTimeAsync(NEWER_EDITION_CHECK_MS + 1000));
    expect(titles()).toEqual(["First story", "Second story"]);

    await user.click(await screen.findByRole("button", { name: /New articles/ }));

    expect(await screen.findByText("Story that arrived later")).toBeInTheDocument();
    expect(freshCalls()).toBe(2);
    expect(articleListCalls()).toBe(0);
    expect(titles()).toEqual(["Story that arrived later", "First story", "Second story"]);
  });
});
