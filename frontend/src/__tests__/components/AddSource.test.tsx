import { describe, it, expect, beforeEach, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import FeedSettings from "../../components/Settings/FeedSettings";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import { buildFeed } from "../../test/mockData";
import type { Feed, SourceOffer } from "../../types";

vi.mock("../../services/api");

const hoursAgo = (hours: number) =>
  new Date(Date.now() - hours * 3600000).toISOString();

const offer = (overrides: Partial<SourceOffer>): SourceOffer => ({
  kind: "news_sitemap",
  url: "https://gazette.example/sitemaps/fr/news.xml",
  title: "Example Gazette (fr)",
  article_count: 58,
  latest: [
    {
      title: "Premier article",
      link: "https://gazette.example/fr/story/1",
      published_date: hoursAgo(2),
    },
  ],
  already_added: false,
  ...overrides,
});

let feeds: Feed[];

beforeEach(() => {
  vi.clearAllMocks();
  mockApiDefaults();
  feeds = [];
  vi.mocked(api.getFeeds).mockImplementation(async () => feeds);
});

async function searchFor(address: string) {
  const view = renderPage(<FeedSettings />);
  await view.user.click(await screen.findByRole("button", { name: "Add Source" }));
  await view.user.type(screen.getByLabelText("Site or feed address *"), address);
  await view.user.click(screen.getByRole("button", { name: "Find sources" }));
  return view;
}

describe("Adding a source from a site's address", () => {
  it("lists the offers with a preview and adds the chosen ones", async () => {
    vi.mocked(api.discoverSources).mockResolvedValue({
      status: "found",
      message: "",
      offers: [
        offer({}),
        offer({
          url: "https://gazette.example/sitemaps/de/news.xml",
          title: "Example Gazette (de)",
          article_count: 53,
        }),
        offer({
          kind: "rss",
          url: "https://gazette.example/rss",
          title: "Gazette feed",
          already_added: true,
        }),
      ],
    });
    vi.mocked(api.createFeed).mockImplementation(async (feed) =>
      buildFeed({ url: feed.url })
    );
    const { user } = await searchFor("gazette.example");

    expect(vi.mocked(api.discoverSources).mock.calls[0][0]).toBe("gazette.example");
    expect(await screen.findByText("Found 3 sources. Choose the ones to add:")).toBeInTheDocument();
    expect(screen.getByText("53 articles")).toBeInTheDocument();
    expect(screen.getAllByText("Premier article")).toHaveLength(3);
    expect(screen.getAllByText("News sitemap")).toHaveLength(2);
    // An offer the user has is marked and cannot be added again
    const added = screen.getByRole("checkbox", { name: "Add Gazette feed" });
    expect(added).toBeDisabled();
    expect(screen.getByText("Already added")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add source" })).toBeDisabled();

    await user.click(screen.getByRole("checkbox", { name: "Add Example Gazette (fr)" }));
    await user.click(screen.getByRole("checkbox", { name: "Add Example Gazette (de)" }));
    await user.click(screen.getByRole("button", { name: "Add 2 sources" }));

    await waitFor(() => expect(api.createFeed).toHaveBeenCalledTimes(2));
    expect(vi.mocked(api.createFeed).mock.calls.map((c) => c[0])).toEqual([
      {
        url: "https://gazette.example/sitemaps/fr/news.xml",
        source_type: "news_sitemap",
        title: "Example Gazette (fr)",
      },
      {
        url: "https://gazette.example/sitemaps/de/news.xml",
        source_type: "news_sitemap",
        title: "Example Gazette (de)",
      },
    ]);
    await waitFor(() => expect(screen.queryByText("Add a Source")).not.toBeInTheDocument());
  });

  it("says plainly when nothing was found", async () => {
    vi.mocked(api.discoverSources).mockResolvedValue({
      status: "nothing_found",
      message:
        "No feed or news list was found on this site. Ask the site for the address of its RSS feed, or enter a feed address directly.",
      offers: [],
    });
    await searchFor("plain.example");

    const message = await screen.findByRole("status");
    expect(message).toHaveTextContent(/No feed or news list was found/);
    expect(message).toHaveTextContent(/enter a feed address directly/);
    expect(screen.queryByRole("button", { name: "Add source" })).not.toBeInTheDocument();
  });
});

describe("Repairing a feed that died", () => {
  const failing = (overrides: Partial<Feed>) =>
    buildFeed({
      id: 7,
      title: "Daily",
      url: "https://daily.example/rss.xml",
      failing_since: hoursAgo(48),
      last_error: "HTTP 404",
      ...overrides,
    });
  const row = () =>
    within(screen.getByRole("heading", { name: "Daily" }).closest("div.border") as HTMLElement);

  it("offers the new address and switches on confirmation", async () => {
    feeds = [failing({ suggested_url: "https://daily.example/news.rss", suggested_source_type: "rss" })];
    vi.mocked(api.acceptFeedSuggestion).mockImplementation(async () => {
      feeds = [failing({ url: "https://daily.example/news.rss", failing_since: null })];
      return feeds[0];
    });
    const { user } = renderPage(<FeedSettings />);
    await screen.findByText("Daily");

    expect(row().getByText("New address found:")).toBeInTheDocument();
    expect(row().getByText("https://daily.example/news.rss")).toBeInTheDocument();
    await user.click(row().getByRole("button", { name: "Use this address" }));

    await waitFor(() => expect(api.acceptFeedSuggestion).toHaveBeenCalledWith(7));
    await waitFor(() => expect(row().queryByRole("status")).not.toBeInTheDocument());
    expect(row().getByText("https://daily.example/news.rss")).toBeInTheDocument();
  });

  it("searches the site by hand", async () => {
    feeds = [failing({})];
    vi.mocked(api.rediscoverFeed).mockImplementation(async () => {
      feeds = [failing({ rediscovered_at: hoursAgo(0) })];
      return feeds[0];
    });
    const { user } = renderPage(<FeedSettings />);
    await screen.findByText("Daily");

    await user.click(row().getByRole("button", { name: "Search the site for a new address" }));

    await waitFor(() => expect(api.rediscoverFeed).toHaveBeenCalledWith(7));
    expect(await row().findByText(/found no new address/)).toBeInTheDocument();
  });
});
