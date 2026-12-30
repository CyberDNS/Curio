import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, screen } from "@testing-library/react";
import HomePage from "../../pages/HomePage";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import { buildArticle, buildNewspaper } from "../../test/mockData";
import { resetShownRecorder } from "../../hooks/useRecordShown";
import { useNewspaper } from "../../contexts/NewspaperContext";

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
