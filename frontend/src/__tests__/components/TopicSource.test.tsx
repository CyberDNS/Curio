import { describe, it, expect, beforeEach, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import FeedSettings from "../../components/Settings/FeedSettings";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import { mockApiDefaults, topicOptions } from "../../test/apiMock";
import { buildFeed } from "../../test/mockData";
import type { Feed } from "../../types";

vi.mock("../../services/api");

const hoursAgo = (hours: number) =>
  new Date(Date.now() - hours * 3600000).toISOString();

const topicFeed = (overrides: Partial<Feed> = {}): Feed =>
  buildFeed({
    source_type: "topic",
    url: "topic:luxembourg?language=de&region=lu&site=",
    title: "Luxemburg",
    source_title: null,
    topic_words: "Luxemburg",
    topic_language: "de",
    topic_region: "lu",
    topic_site: null,
    ...overrides,
  });

let feeds: Feed[];

beforeEach(() => {
  vi.clearAllMocks();
  mockApiDefaults();
  feeds = [];
  vi.mocked(api.getFeeds).mockImplementation(async () => feeds);
});

async function openTopicForm() {
  const view = renderPage(<FeedSettings />);
  await view.user.click(await screen.findByRole("button", { name: "Add Source" }));
  await view.user.click(screen.getByRole("tab", { name: "Topic" }));
  await screen.findByLabelText("Search words *");
  return view;
}

describe("Following a topic", () => {
  it("previews the headlines with their publishers, then adds the topic", async () => {
    vi.mocked(api.previewTopic).mockResolvedValue({
      status: "found",
      message: "2 articles in the last day.",
      already_added: false,
      articles: [
        {
          title: "Kletterer erreichen Gipfel",
          link: "https://www.wort.lu/a",
          publisher: "Luxemburger Wort",
          published_date: hoursAgo(2),
        },
        {
          title: "Neue Kletterhalle",
          link: "https://www.tageblatt.lu/b",
          publisher: "tageblatt.lu",
          published_date: null,
        },
      ],
    });
    vi.mocked(api.createFeed).mockImplementation(async () => topicFeed());
    const { user } = await openTopicForm();

    // The form names the service that receives the words
    expect(screen.getByRole("link", { name: "GDELT" })).toHaveAttribute(
      "href",
      "https://www.gdeltproject.org/"
    );
    // The reader's story language is the default
    expect(screen.getByLabelText("Language")).toHaveValue("de");
    const follow = screen.getByRole("button", { name: "Follow topic" });
    expect(follow).toBeDisabled();

    await user.type(screen.getByLabelText("Search words *"), "climbing");
    await user.selectOptions(screen.getByLabelText("Region"), "lu");
    await user.type(screen.getByLabelText("Only from site"), "wort.lu");
    await user.click(screen.getByRole("button", { name: "Preview" }));

    expect(await screen.findByText("Kletterer erreichen Gipfel")).toBeInTheDocument();
    expect(screen.getByText(/Luxemburger Wort/)).toBeInTheDocument();
    expect(screen.getByText("tageblatt.lu")).toBeInTheDocument();
    expect(vi.mocked(api.previewTopic).mock.calls[0][0]).toEqual({
      words: "climbing",
      language: "de",
      region: "lu",
      site: "wort.lu",
    });

    await user.click(follow);
    expect(vi.mocked(api.createFeed).mock.calls[0][0]).toEqual({
      source_type: "topic",
      topic_words: "climbing",
      topic_language: "de",
      topic_region: "lu",
      topic_site: "wort.lu",
    });
  });

  it("can follow a topic whose preview failed", async () => {
    vi.mocked(api.previewTopic).mockResolvedValue({
      status: "failed",
      message: "The search did not work: the search service cannot be reached.",
      already_added: false,
      articles: [],
    });
    vi.mocked(api.createFeed).mockImplementation(async () => topicFeed());
    const { user } = await openTopicForm();
    await user.type(screen.getByLabelText("Search words *"), "battery");
    await user.click(screen.getByRole("button", { name: "Preview" }));
    expect(
      await screen.findByText(/the search service cannot be reached/)
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Follow topic" }));
    expect(api.createFeed).toHaveBeenCalled();
  });

  it("cannot follow search words the service refuses", async () => {
    vi.mocked(api.previewTopic).mockResolvedValue({
      status: "refused",
      message:
        "GDELT did not accept the search words. Use words of at least three letters.",
      already_added: false,
      articles: [],
    });
    const { user } = await openTopicForm();
    await user.type(screen.getByLabelText("Search words *"), "EU");
    await user.click(screen.getByRole("button", { name: "Preview" }));
    expect(await screen.findByText(/at least three letters/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Follow topic" })).toBeDisabled();
  });

  it("can follow a topic when the search service is busy", async () => {
    vi.mocked(api.previewTopic).mockResolvedValue({
      status: "busy",
      message:
        "GDELT is busy and asks to search less often. Curio waited, but it is still busy. You can still follow the topic: Curio searches it at the next update.",
      already_added: false,
      articles: [],
    });
    const { user } = await openTopicForm();
    await user.type(screen.getByLabelText("Search words *"), "battery");
    await user.click(screen.getByRole("button", { name: "Preview" }));
    expect(await screen.findByText(/GDELT is busy/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Follow topic" })).toBeEnabled();
  });

  it("can follow a topic when the preview request itself failed", async () => {
    vi.mocked(api.previewTopic).mockRejectedValue(new Error("Network Error"));
    vi.mocked(api.createFeed).mockImplementation(async () => topicFeed());
    const { user } = await openTopicForm();
    await user.type(screen.getByLabelText("Search words *"), "battery");
    await user.click(screen.getByRole("button", { name: "Preview" }));
    expect(await screen.findByText(/The preview failed/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Follow topic" }));
    expect(api.createFeed).toHaveBeenCalled();
  });

  it("says it is still searching while the service makes Curio wait", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      vi.mocked(api.previewTopic).mockReturnValue(new Promise(() => {}));
      const { user } = await openTopicForm();
      await user.type(screen.getByLabelText("Search words *"), "battery");
      await user.click(screen.getByRole("button", { name: "Preview" }));
      expect(screen.queryByText(/Still searching/)).not.toBeInTheDocument();
      await vi.advanceTimersByTimeAsync(6000);
      expect(await screen.findByText(/Still searching/)).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("says when topics are switched off", async () => {
    vi.mocked(api.getTopicOptions).mockResolvedValue({
      ...topicOptions,
      service: null,
    });
    const view = renderPage(<FeedSettings />);
    await view.user.click(await screen.findByRole("button", { name: "Add Source" }));
    await view.user.click(screen.getByRole("tab", { name: "Topic" }));
    expect(
      await screen.findByText("Topics are switched off on this server.")
    ).toBeInTheDocument();
  });
});

describe("A topic in the feed list", () => {
  it("shows as a topic with its words, and its failure without the site repair", async () => {
    feeds = [
      topicFeed({
        failing_since: hoursAgo(3),
        last_error: "the search service cannot be reached",
      }),
    ];
    renderPage(<FeedSettings />);
    expect(await screen.findByText("Topic")).toBeInTheDocument();
    expect(
      await screen.findByText("Luxemburg · German · Luxembourg")
    ).toBeInTheDocument();
    expect(
      screen.getByText(/the search service cannot be reached/)
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Search the site for a new address" })
    ).not.toBeInTheDocument();
  });

  it("says when a new topic is searched for the first time", async () => {
    feeds = [topicFeed({ last_fetched: null, next_search_at: null })];
    renderPage(<FeedSettings />);
    expect(
      await screen.findByText(/Not searched yet: Curio searches this topic at the next update/)
    ).toBeInTheDocument();
  });

  it("says when the search service is busy, and when Curio tries again", async () => {
    feeds = [
      topicFeed({
        last_fetched: null,
        search_busy: true,
        last_error: "the search service is busy and asks to search less often",
        last_error_at: hoursAgo(0),
        next_search_at: new Date(Date.now() + 3600000).toISOString(),
      }),
    ];
    renderPage(<FeedSettings />);
    const status = await screen.findByText(/The search service is busy/);
    expect(status).toHaveTextContent(/at the next update, around \d/);
    expect(status).toHaveTextContent("Not searched successfully yet.");
    // Busy is not a failure
    expect(screen.queryByText(/Failing for/)).not.toBeInTheDocument();
  });

  it("says when a working topic was last searched", async () => {
    feeds = [topicFeed({ last_fetched: hoursAgo(2) })];
    renderPage(<FeedSettings />);
    expect(await screen.findByText(/Last searched about 2 hours ago/)).toBeInTheDocument();
  });

  it("edits the words, language, region and site", async () => {
    feeds = [topicFeed()];
    vi.mocked(api.updateFeed).mockImplementation(async () => topicFeed());
    const { user } = renderPage(<FeedSettings />);
    await user.click(await screen.findByTitle("Edit feed"));
    const form = within(screen.getByText("Edit Topic").closest("form")!);
    const words = form.getByLabelText("Search words *");
    await user.clear(words);
    await user.type(words, "Luxemburg Politik");
    await user.selectOptions(form.getByLabelText("Language"), "");
    await user.type(form.getByLabelText("Only from site"), "wort.lu");
    expect(form.getByRole("link", { name: "GDELT" })).toBeInTheDocument();
    await user.click(form.getByRole("button", { name: "Save Changes" }));

    const [id, update] = vi.mocked(api.updateFeed).mock.calls[0];
    expect(id).toBe(feeds[0].id);
    expect(update).toMatchObject({
      topic_words: "Luxemburg Politik",
      topic_language: null,
      topic_region: "lu",
      topic_site: "wort.lu",
    });
    expect(update).not.toHaveProperty("url");
  });
});
