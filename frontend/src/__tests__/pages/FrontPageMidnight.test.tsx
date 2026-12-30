import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, screen } from "@testing-library/react";
import HomePage from "../../pages/HomePage";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import { buildArticle, buildNewspaper } from "../../test/mockData";
import { resetShownRecorder } from "../../hooks/useRecordShown";
import { useNewspaper } from "../../contexts/NewspaperContext";
import Header from "../../components/Layout/Header";
import { NEWER_EDITION_CHECK_MS } from "../../components/Articles/NewspaperView";

vi.mock("../../services/api");
vi.mock("../../contexts/AuthContext", async () => (await import("../../test/apiMock")).loggedInAuth);

function setVisibility(state: "hidden" | "visible") {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => state,
  });
  document.dispatchEvent(new Event("visibilitychange"));
}

/** Stands in for the date picker */
function Picker({ day }: { day: Date }) {
  const { setSelectedDate } = useNewspaper();
  return <button onClick={() => setSelectedDate(day)}>pick</button>;
}

const todayCalls = () => vi.mocked(api.getTodayNewspaper).mock.calls.length;
const dateCalls = () => vi.mocked(api.getNewspaperByDate).mock.calls;

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(new Date("2026-12-27T23:59:00"));
  vi.clearAllMocks();
  localStorage.clear();
  mockApiDefaults();
  resetShownRecorder();
  const paper = buildNewspaper({ id: 5, structure: { today: [1], categories: {} } });
  vi.mocked(api.getTodayNewspaper).mockResolvedValue(paper);
  vi.mocked(api.getNewspaperByDate).mockResolvedValue(paper);
  vi.mocked(api.getNewspaperArticles).mockResolvedValue([
    buildArticle({ id: 1, llm_title: "First story" }),
  ]);
});

afterEach(() => {
  vi.useRealTimers();
  setVisibility("visible");
});

describe("Coming back after midnight", () => {
  it("shows today's edition when the date changed while the tab was hidden", async () => {
    renderPage(<HomePage />);
    await screen.findByText("First story");
    expect(todayCalls()).toBeGreaterThan(0);
    const before = vi.mocked(api.getTodayNewspaper).mock.calls.filter(([f]) => f).length;

    setVisibility("hidden");
    await act(() => vi.advanceTimersByTimeAsync(2 * 60 * 1000));
    act(() => setVisibility("visible"));
    await act(() => vi.advanceTimersByTimeAsync(1000));

    const after = vi.mocked(api.getTodayNewspaper).mock.calls.filter(([f]) => f).length;
    expect(after).toBe(before + 1);
    expect(dateCalls()).toHaveLength(0);
  });

  it("keeps a date picked by hand", async () => {
    const { user } = renderPage(
      <>
        <Picker day={new Date("2026-12-20T00:00:00")} />
        <HomePage />
      </>
    );
    await screen.findByText("First story");
    await user.click(screen.getByText("pick"));
    await vi.waitFor(() => expect(dateCalls()).toEqual([["2026-12-20"]]));

    setVisibility("hidden");
    await act(() => vi.advanceTimersByTimeAsync(2 * 60 * 1000));
    act(() => setVisibility("visible"));
    await act(() => vi.advanceTimersByTimeAsync(1000));

    expect(dateCalls()).toEqual([["2026-12-20"]]);
  });
});

const forcedCalls = () =>
  vi.mocked(api.getTodayNewspaper).mock.calls.filter(([f]) => f).length;

/** The date line of the header */
const dateLine = () => screen.getByText("TODAY").parentElement!.textContent;

/** Opens Today at 23:59 with the header and lets the clock pass midnight */
async function openTodayAndPassMidnight() {
  const page = renderPage(
    <>
      <Header />
      <HomePage />
    </>
  );
  await screen.findByText("First story");
  expect(dateLine()).toContain("December 27, 2026");
  const before = forcedCalls();

  // 00:05, with the minute checks running on a visible tab
  await act(() => vi.advanceTimersByTimeAsync(6 * 60 * 1000));
  expect(new Date().getDate()).toBe(28);
  expect(dateCalls()).toHaveLength(0);
  expect(forcedCalls()).toBe(before);
  expect(screen.getByText("First story")).toBeInTheDocument();
  expect(dateLine()).toContain("December 27, 2026");
  return { ...page, before };
}

/** From now on the server has a new edition with a second story */
function publishNewEdition() {
  const newer = buildNewspaper({ id: 6, structure: { today: [1, 2], categories: {} } });
  vi.mocked(api.getTodayNewspaper).mockResolvedValue(newer);
  vi.mocked(api.getNewspaperArticles).mockImplementation(async (id) =>
    id === 6
      ? [
          buildArticle({ id: 1, llm_title: "First story" }),
          buildArticle({ id: 2, llm_title: "Second story" }),
        ]
      : [buildArticle({ id: 1, llm_title: "First story" })]
  );
}

describe("A Today tab that stays visible past midnight", () => {
  it("keeps the page still and shows the new day's edition on Show", async () => {
    const { user, before } = await openTodayAndPassMidnight();

    publishNewEdition();
    await act(() => vi.advanceTimersByTimeAsync(NEWER_EDITION_CHECK_MS + 1000));
    const show = await screen.findByText("New articles");
    expect(screen.queryByText("Second story")).not.toBeInTheDocument();
    expect(dateCalls()).toHaveLength(0);

    await user.click(show);
    await screen.findByText("Second story");
    expect(forcedCalls()).toBe(before + 1);
    expect(dateCalls()).toHaveLength(0);
    expect(dateLine()).toContain("December 28, 2026");
  });

  it.each(["focus", "pageshow"])(
    "moves to the new day when the reader comes back (%s)",
    async (event) => {
      const { before } = await openTodayAndPassMidnight();

      publishNewEdition();
      act(() => {
        window.dispatchEvent(new Event(event));
      });
      await screen.findByText("Second story");
      expect(forcedCalls()).toBe(before + 1);
      expect(dateCalls()).toHaveLength(0);
      expect(dateLine()).toContain("December 28, 2026");
    }
  );

  it("does not rebuild the page on focus during the same day", async () => {
    renderPage(
      <>
        <Header />
        <HomePage />
      </>
    );
    await screen.findByText("First story");
    const before = forcedCalls();

    await act(() => vi.advanceTimersByTimeAsync(30 * 1000));
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    await act(() => vi.advanceTimersByTimeAsync(1000));

    expect(forcedCalls()).toBe(before);
    expect(dateCalls()).toHaveLength(0);
    expect(dateLine()).toContain("December 27, 2026");
  });
});
