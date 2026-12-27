import { describe, it, expect, beforeEach, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import FeedSettings from "../../components/Settings/FeedSettings";
import * as api from "../../services/api";
import type { Feed } from "../../types";

vi.mock("../../services/api");

function feed(overrides: Partial<Feed>): Feed {
  return {
    id: 1,
    url: "https://paid.example/feed.xml",
    title: "Paid Daily feed",
    source_title: "Paid Daily",
    description: null,
    is_active: true,
    is_subscribed: false,
    fetch_interval: 60,
    last_fetched: null,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    ...overrides,
  };
}

function renderSettings() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <FeedSettings />
    </QueryClientProvider>
  );
}

let feeds: Feed[];

beforeEach(() => {
  vi.clearAllMocks();
  feeds = [feed({})];
  vi.mocked(api.getFeeds).mockImplementation(async () => feeds);
  vi.mocked(api.getWorthSubscribing).mockResolvedValue(null);
});

describe("I subscribe", () => {
  it("shows a switch per source that saves right away", async () => {
    vi.mocked(api.updateFeed).mockImplementation(async (id, update) => {
      feeds = feeds.map((f) => (f.id === id ? { ...f, ...update } : f));
      return feeds[0];
    });
    const user = userEvent.setup();
    renderSettings();

    const toggle = await screen.findByRole("switch", {
      name: "I subscribe to Paid Daily",
    });
    expect(toggle).not.toBeChecked();

    await user.click(toggle);

    expect(api.updateFeed).toHaveBeenCalledWith(1, { is_subscribed: true });
    await waitFor(() => expect(toggle).toBeChecked());
    await waitFor(() => expect(toggle).toBeEnabled());

    await user.click(toggle);
    expect(api.updateFeed).toHaveBeenLastCalledWith(1, {
      is_subscribed: false,
    });
    await waitFor(() => expect(toggle).not.toBeChecked());
  });

  it("shows a subscribed source as switched on", async () => {
    feeds = [feed({ is_subscribed: true })];
    renderSettings();
    expect(
      await screen.findByRole("switch", { name: "I subscribe to Paid Daily" })
    ).toBeChecked();
  });
});

describe("Worth subscribing", () => {
  it("names the paid source the reader ran into most", async () => {
    vi.mocked(api.getWorthSubscribing).mockResolvedValue({
      feed_id: 1,
      source: "Paid Daily",
      article_count: 12,
      days: 30,
    });
    renderSettings();
    expect(
      await screen.findByText(
        "You ran into 12 paywalled articles from Paid Daily in the last 30 days, which might be worth a subscription."
      )
    ).toBeInTheDocument();
  });

  it("says nothing when there is no paid source", async () => {
    renderSettings();
    await screen.findByRole("switch", { name: "I subscribe to Paid Daily" });
    await waitFor(() => expect(api.getWorthSubscribing).toHaveBeenCalled());
    expect(screen.queryByText(/paywalled article/)).not.toBeInTheDocument();
  });
});
