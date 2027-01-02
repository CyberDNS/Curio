import { describe, it, expect, beforeEach, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import FeedSettings from "../../components/Settings/FeedSettings";
import * as api from "../../services/api";
import { leftOutSentence } from "../../utils/feedList";
import type { FeedListPreview, FeedListSummary } from "../../types";

vi.mock("../../services/api", () => ({
  getFeeds: vi.fn(),
  getWorthSubscribing: vi.fn().mockResolvedValue(null),
  getStatus: vi.fn().mockResolvedValue({ newsletters: false }),
  createFeed: vi.fn(),
  updateFeed: vi.fn(),
  deleteFeed: vi.fn(),
  fetchFeeds: vi.fn(),
  getTopicOptions: vi.fn().mockResolvedValue({
    service: null,
    languages: [],
    regions: [],
    default_language: null,
    daily_articles: 20,
  }),
  previewTopic: vi.fn(),
  getFeedListSummary: vi.fn(),
  exportFeedList: vi.fn(),
  previewFeedList: vi.fn(),
  importFeedList: vi.fn(),
}));

const nothingLeftOut: FeedListSummary = {
  exported: 3,
  personal: 0,
  newsletters: 0,
  topics: 0,
  news_sitemaps: 0,
};

const preview: FeedListPreview = {
  daily_limit: null,
  sources: [
    { url: "https://a.example/feed", name: "Alpha", status: "new" },
    { url: "https://b.example/feed", name: "Beta", status: "new" },
    {
      url: "https://have.example/feed",
      name: "Had",
      status: "already_added",
      reason: "You have this source already",
    },
    {
      url: "ftp://c.example/feed",
      name: "Gamma",
      status: "unusable",
      reason: "Not a web address (http or https)",
    },
  ],
};

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <FeedSettings />
    </QueryClientProvider>
  );
}

async function chooseFile(content = "<opml/>", size?: number) {
  const user = userEvent.setup();
  const file = new File([content], "subscriptions.opml", {
    type: "text/x-opml",
  });
  if (size !== undefined) Object.defineProperty(file, "size", { value: size });
  await user.upload(await screen.findByLabelText("Import feed list"), file);
  return { user, file };
}

describe("Importing a feed list", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getFeeds).mockResolvedValue([]);
    vi.mocked(api.getFeedListSummary).mockResolvedValue(nothingLeftOut);
  });

  it("shows what is in the file before adding anything", async () => {
    vi.mocked(api.previewFeedList).mockResolvedValue(preview);
    renderPage();
    const { file } = await chooseFile();

    expect(
      await screen.findByText("2 sources of 4 in the file will be added.")
    ).toBeInTheDocument();
    expect(api.previewFeedList).toHaveBeenCalledWith(file);
    expect(screen.getByText("Already in Curio (1)")).toBeInTheDocument();
    expect(screen.getByText("Had")).toBeInTheDocument();
    expect(screen.getByText("Cannot be used (1)")).toBeInTheDocument();
    expect(
      screen.getByText("Not a web address (http or https)")
    ).toBeInTheDocument();
    expect(screen.getAllByRole("checkbox")).toHaveLength(2);
    expect(api.importFeedList).not.toHaveBeenCalled();
  });

  it("adds only the ticked sources, after the reader confirms", async () => {
    vi.mocked(api.previewFeedList).mockResolvedValue(preview);
    vi.mocked(api.importFeedList).mockResolvedValue({
      added: 1,
      not_added: [],
    });
    renderPage();
    const { user } = await chooseFile();

    await user.click(await screen.findByRole("checkbox", { name: /Beta/ }));
    expect(
      screen.getByText("1 source of 4 in the file will be added.")
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add 1 source" }));

    expect(vi.mocked(api.importFeedList).mock.calls[0][0]).toEqual([
      { url: "https://a.example/feed", name: "Alpha" },
    ]);
    expect(
      await screen.findByText(
        "1 source added. Curio is fetching it now."
      )
    ).toBeInTheDocument();
  });

  it("says Curio is fetching several added sources now", async () => {
    vi.mocked(api.previewFeedList).mockResolvedValue(preview);
    vi.mocked(api.importFeedList).mockResolvedValue({
      added: 2,
      not_added: [],
    });
    renderPage();
    const { user } = await chooseFile();

    await user.click(await screen.findByRole("button", { name: "Add 2 sources" }));

    expect(
      await screen.findByText("2 sources added. Curio is fetching them now.")
    ).toBeInTheDocument();
    expect(screen.queryByText(/next update/)).not.toBeInTheDocument();
  });

  it("does not mention fetching when nothing was added", async () => {
    vi.mocked(api.previewFeedList).mockResolvedValue(preview);
    vi.mocked(api.importFeedList).mockResolvedValue({
      added: 0,
      not_added: [],
    });
    renderPage();
    const { user } = await chooseFile();

    await user.click(await screen.findByRole("button", { name: "Add 2 sources" }));

    expect(await screen.findByText("No sources were added.")).toBeInTheDocument();
    expect(screen.queryByText(/fetching/)).not.toBeInTheDocument();
  });

  it("cannot confirm with nothing ticked", async () => {
    vi.mocked(api.previewFeedList).mockResolvedValue(preview);
    renderPage();
    const { user } = await chooseFile();

    await user.click(await screen.findByRole("button", { name: "Untick all" }));
    expect(screen.getByRole("button", { name: "Add 0 sources" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Tick all" }));
    expect(
      screen.getByRole("button", { name: "Add 2 sources" })
    ).not.toBeDisabled();
  });

  it("mentions the daily AI limit calmly when the reader has one", async () => {
    vi.mocked(api.previewFeedList).mockResolvedValue({
      ...preview,
      daily_limit: 50,
    });
    renderPage();
    await chooseFile();

    expect(
      await screen.findByText(/Your daily AI limit is 50 articles/)
    ).toBeInTheDocument();
  });

  it("says nothing about a limit without one", async () => {
    vi.mocked(api.previewFeedList).mockResolvedValue(preview);
    renderPage();
    await chooseFile();

    await screen.findByText("2 sources of 4 in the file will be added.");
    expect(screen.queryByText(/daily AI limit/)).not.toBeInTheDocument();
  });

  it("shows why the server refused the file", async () => {
    vi.mocked(api.previewFeedList).mockRejectedValue({
      response: {
        status: 400,
        data: { detail: "The file is not a readable OPML file: its XML is broken." },
      },
    });
    renderPage();
    await chooseFile();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "its XML is broken"
    );
  });

  it("refuses a huge file without sending it", async () => {
    renderPage();
    await chooseFile("<opml/>", 5 * 1024 * 1024);

    expect(await screen.findByRole("alert")).toHaveTextContent("larger than");
    expect(api.previewFeedList).not.toHaveBeenCalled();
  });
});

describe("Exporting the feed list", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getFeeds).mockResolvedValue([]);
  });

  it("says nothing when nothing is left out", async () => {
    vi.mocked(api.getFeedListSummary).mockResolvedValue(nothingLeftOut);
    renderPage();
    await screen.findByRole("button", { name: /Export feed list/ });
    await waitFor(() => expect(api.getFeedListSummary).toHaveBeenCalled());
    expect(screen.queryByText(/leaves out/)).not.toBeInTheDocument();
  });

  it("says in one sentence what is left out", async () => {
    vi.mocked(api.getFeedListSummary).mockResolvedValue({
      ...nothingLeftOut,
      personal: 1,
      topics: 2,
    });
    renderPage();
    expect(
      await screen.findByText(
        "The export leaves out your 1 personal address and 2 topics, because other RSS readers cannot use them."
      )
    ).toBeInTheDocument();
  });

  it("downloads the file", async () => {
    vi.mocked(api.getFeedListSummary).mockResolvedValue(nothingLeftOut);
    vi.mocked(api.exportFeedList).mockResolvedValue(new Blob(["<opml/>"]));
    const createUrl = vi.fn(() => "blob:feeds");
    URL.createObjectURL = createUrl;
    URL.revokeObjectURL = vi.fn();
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    renderPage();

    await userEvent.click(
      await screen.findByRole("button", { name: /Export feed list/ })
    );

    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(createUrl).toHaveBeenCalled();
    click.mockRestore();
  });
});

describe("leftOutSentence", () => {
  it("names every kind left out", () => {
    expect(
      leftOutSentence({
        personal: 2,
        newsletters: 1,
        topics: 1,
        news_sitemaps: 3,
      })
    ).toBe(
      "The export leaves out your 2 personal addresses, 1 newsletter, 1 topic and 3 news sitemaps, because other RSS readers cannot use them."
    );
  });

  it("is null when nothing is left out", () => {
    expect(
      leftOutSentence({ personal: 0, newsletters: 0, topics: 0, news_sitemaps: 0 })
    ).toBeNull();
  });
});
