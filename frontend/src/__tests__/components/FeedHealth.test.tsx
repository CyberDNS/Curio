import { describe, it, expect, beforeEach, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import FeedSettings from "../../components/Settings/FeedSettings";
import * as api from "../../services/api";
import type { Feed } from "../../types";

vi.mock("../../services/api", () => ({
  getFeeds: vi.fn(),
  getWorthSubscribing: vi.fn().mockResolvedValue(null),
  // A server without a newsletter mailbox
  getStatus: vi.fn().mockResolvedValue({ newsletters: false }),
  createFeed: vi.fn(),
  updateFeed: vi.fn(),
  deleteFeed: vi.fn(),
  fetchFeeds: vi.fn(),
  getTopicOptions: vi.fn().mockResolvedValue({
    service: { name: "Bing News", url: "https://www.bing.com/news", provider: "Microsoft" },
    languages: [],
    regions: [],
    default_language: null,
    daily_articles: 20,
  }),
  previewTopic: vi.fn(),
  getFeedListSummary: vi.fn().mockResolvedValue(null),
  exportFeedList: vi.fn(),
  previewFeedList: vi.fn(),
  importFeedList: vi.fn(),
}));

const daysAgo = (days: number) =>
  new Date(Date.now() - days * 86400000).toISOString().replace("Z", "");

const feed = (overrides: Partial<Feed>): Feed => ({
  id: 1,
  url: "https://example.com/feed.xml",
  title: "Feed",
  source_title: null,
  description: null,
  is_active: true,
  fetch_interval: 60,
  last_fetched: null,
  last_error: null,
  last_error_at: null,
  failing_since: null,
  created_at: "2026-01-01T00:00:00",
  updated_at: "2026-01-01T00:00:00",
  ...overrides,
});

describe("FeedSettings feed health", () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    vi.clearAllMocks();
  });

  const renderComponent = () =>
    render(
      <QueryClientProvider client={queryClient}>
        <FeedSettings />
      </QueryClientProvider>
    );

  it("shows a failing feed with reason and duration, and a healthy one", async () => {
    vi.mocked(api.getFeeds).mockResolvedValue([
      feed({
        id: 1,
        title: "Dead Feed",
        last_fetched: daysAgo(5),
        last_error: "HTTP 404",
        last_error_at: daysAgo(0),
        failing_since: daysAgo(3),
      }),
      feed({ id: 2, title: "Good Feed", last_fetched: daysAgo(0.05) }),
    ]);

    renderComponent();

    expect(
      await screen.findByText("Failing for 3 days: HTTP 404")
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Last successful fetch 5 days ago/)
    ).toBeInTheDocument();
    expect(
      screen.getByText("Last fetched successfully about 1 hour ago")
    ).toBeInTheDocument();
    expect(screen.getAllByText(/Failing for/)).toHaveLength(1);
  });

  it("shows no error once the feed works again", async () => {
    vi.mocked(api.getFeeds).mockResolvedValue([
      feed({ title: "Feed", last_fetched: daysAgo(0) }),
    ]);
    renderComponent();
    await screen.findByText("Feed");
    expect(screen.queryByText(/Failing for/)).not.toBeInTheDocument();
  });

  const fetchOne = async () => {
    const user = userEvent.setup();
    renderComponent();
    await screen.findByText("Feed");
    await user.click(screen.getByTitle("Fetch this feed"));
    await user.click(screen.getByRole("button", { name: "Fetch" }));
  };

  it("says that fetched articles appear after the AI has rated them", async () => {
    vi.mocked(api.getFeeds).mockResolvedValue([feed({})]);
    vi.mocked(api.fetchFeeds).mockResolvedValue({
      success: true,
      message: "Feed 'Feed' fetched successfully",
      new_articles: 3,
      error: null,
    });

    await fetchOne();

    expect(
      await screen.findByText("3 new articles fetched.")
    ).toBeInTheDocument();
    expect(
      screen.getByText(/appear in the newspaper only after the AI has rated/)
    ).toBeInTheDocument();
    expect(screen.queryByText(/fetched successfully/)).not.toBeInTheDocument();
  });

  it("shows the error when the fetch failed", async () => {
    vi.mocked(api.getFeeds).mockResolvedValue([feed({})]);
    vi.mocked(api.fetchFeeds).mockResolvedValue({
      success: false,
      message: "Feed 'Feed' could not be fetched: HTTP 404",
      new_articles: 0,
      error: "HTTP 404",
    });

    await fetchOne();

    expect(
      await screen.findByText("The feed could not be fetched")
    ).toBeInTheDocument();
    expect(screen.getByText("Reason: HTTP 404")).toBeInTheDocument();
    expect(screen.queryByText(/new articles fetched/)).not.toBeInTheDocument();
  });

  it("closes the result", async () => {
    vi.mocked(api.getFeeds).mockResolvedValue([feed({})]);
    vi.mocked(api.fetchFeeds).mockResolvedValue({
      success: true,
      message: "ok",
      new_articles: 0,
      error: null,
    });
    await fetchOne();
    await userEvent.click(await screen.findByRole("button", { name: "Close" }));
    await waitFor(() =>
      expect(screen.queryByText("No new articles.")).not.toBeInTheDocument()
    );
  });
});
