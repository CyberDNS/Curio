import { describe, it, expect, beforeEach, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import NewspaperView from "../../components/Articles/NewspaperView";
import { NewspaperProvider } from "../../contexts/NewspaperContext";
import * as api from "../../services/api";
import type { AppStatus } from "../../types";
import { mockArticle } from "../../test/mockData";

vi.mock("../../services/api", () => ({
  getNewspaperByDate: vi.fn(),
  getTodayNewspaper: vi.fn(),
  getNewspaperArticles: vi.fn(),
  getArticles: vi.fn(),
  getFeeds: vi.fn(),
  getStatus: vi.fn(),
}));

// The article cards are not under test here
vi.mock("../../components/Articles/index", () => ({
  ArticleLayoutView: ({ articles }: { articles: { llm_title: string }[] }) => (
    <ul>
      {articles.map((a) => (
        <li key={a.llm_title}>{a.llm_title}</li>
      ))}
    </ul>
  ),
}));

const auth = vi.hoisted(() => ({ isOperator: false }));
vi.mock("../../contexts/AuthContext", () => ({
  useAuth: () => ({ user: { id: 1, is_admin: auth.isOperator } }),
}));

const since = new Date(Date.now() - 2 * 86400000)
  .toISOString()
  .replace("Z", "");

const fine: AppStatus = {
  waiting_articles: 0,
  failing_feeds: 0,
  ratings_delayed: false,
  operator: null,
  version: "1.10.0",
};

const operatorProblems: AppStatus = {
  waiting_articles: 12,
  failing_feeds: 3,
  ratings_delayed: true,
  operator: {
    ai: {
      failing: true,
      error_kind: "model_unavailable",
      failing_since: since,
      last_success_at: null,
    },
    storage: { full: true, full_since: since, data_unmapped: true },
  },
  version: "1.10.0",
};

describe("NewspaperView notices", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getTodayNewspaper).mockResolvedValue({
      id: 1,
      user_id: 1,
      date: "2026-12-26",
      structure: { today: [], categories: {} },
      created_at: "2026-12-26T00:00:00",
      updated_at: "2026-12-26T00:00:00",
    });
    vi.mocked(api.getNewspaperArticles).mockResolvedValue([]);
    vi.mocked(api.getArticles).mockResolvedValue([]);
    vi.mocked(api.getFeeds).mockResolvedValue([]);
  });

  const renderView = (status: AppStatus) => {
    vi.mocked(api.getStatus).mockResolvedValue(status);
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    return {
      queryClient,
      ...render(
        <QueryClientProvider client={queryClient}>
          <MemoryRouter>
            <NewspaperProvider>
              <NewspaperView showFallback={true} />
            </NewspaperProvider>
          </MemoryRouter>
        </QueryClientProvider>
      ),
    };
  };

  it("shows the operator what to fix", async () => {
    auth.isOperator = true;
    renderView(operatorProblems);

    expect(
      await screen.findByText("Article rating has been failing for 2 days")
    ).toBeInTheDocument();
    expect(screen.getByText(/model was not found/)).toBeInTheDocument();
    expect(
      screen.getByText("Image storage has been full for 2 days")
    ).toBeInTheDocument();
    expect(
      screen.getByText("The database will be lost with the next update")
    ).toBeInTheDocument();
    expect(
      screen.getByText("12 articles are waiting to be rated")
    ).toBeInTheDocument();
    expect(screen.getByText("3 feeds are failing")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "feed settings" })).toHaveAttribute(
      "href",
      "/settings"
    );
  });

  it("says that articles wait for the daily AI limit, in local time", async () => {
    auth.isOperator = false;
    const resetsAt = new Date(Date.now() + 3 * 3600000);
    resetsAt.setUTCSeconds(0, 0);
    renderView({
      ...fine,
      waiting_articles: 4,
      ai_usage: {
        articles_today: 20,
        tokens_today: 1000,
        daily_limit: 20,
        limit_reached: true,
        resets_at: resetsAt.toISOString(),
      },
    });

    expect(
      await screen.findByText("4 articles are waiting to be rated")
    ).toBeInTheDocument();
    const hh = String(resetsAt.getHours()).padStart(2, "0");
    const mm = String(resetsAt.getMinutes()).padStart(2, "0");
    expect(
      screen.getByText(
        new RegExp(`daily AI limit is reached. Rating continues (today|tomorrow) at ${hh}:${mm}`)
      )
    ).toBeInTheDocument();
  });

  it("does not mention the limit while it is not reached", async () => {
    auth.isOperator = false;
    renderView({
      ...fine,
      waiting_articles: 2,
      ai_usage: {
        articles_today: 1,
        tokens_today: 10,
        daily_limit: 20,
        limit_reached: false,
        resets_at: new Date().toISOString(),
      },
    });

    expect(
      await screen.findByText(/once the AI has rated them/)
    ).toBeInTheDocument();
    expect(screen.queryByText(/daily AI limit/)).not.toBeInTheDocument();
  });

  it("tells other users only that ratings are delayed", async () => {
    auth.isOperator = false;
    renderView({
      ...operatorProblems,
      failing_feeds: 1,
      waiting_articles: 1,
      operator: null,
    });

    expect(
      await screen.findByText("Article ratings are delayed")
    ).toBeInTheDocument();
    expect(screen.getByText(/operator has been informed/)).toBeInTheDocument();
    expect(
      screen.getByText("1 article is waiting to be rated")
    ).toBeInTheDocument();
    expect(screen.getByText("1 feed is failing")).toBeInTheDocument();
    expect(screen.queryByText(/model/)).not.toBeInTheDocument();
    expect(screen.queryByText(/storage/i)).not.toBeInTheDocument();
  });

  it("shows no notice when everything is fine", async () => {
    auth.isOperator = true;
    renderView({
      ...fine,
      operator: {
        ai: {
          failing: false,
          error_kind: null,
          failing_since: null,
          last_success_at: since,
        },
        storage: { full: false, full_since: null },
      },
    });

    expect(
      await screen.findByText("No articles available yet.")
    ).toBeInTheDocument();
    expect(await screen.findByText(/Add some RSS feeds/)).toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("says calmly that a reader with sources is up to date", async () => {
    vi.mocked(api.getFeeds).mockResolvedValue([
      { id: 1 } as Awaited<ReturnType<typeof api.getFeeds>>[number],
    ]);
    renderView(fine);

    expect(
      await screen.findByText("You\u2019re up to date.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("New stories appear here as they come in.")
    ).toBeInTheDocument();
    expect(screen.queryByText(/Add some RSS feeds/)).not.toBeInTheDocument();
    expect(
      screen.queryByText("No articles available yet.")
    ).not.toBeInTheDocument();
  });

  it("still shows waiting articles to a reader who is up to date", async () => {
    vi.mocked(api.getFeeds).mockResolvedValue([
      { id: 1 } as Awaited<ReturnType<typeof api.getFeeds>>[number],
    ]);
    renderView({ ...fine, waiting_articles: 1 });

    expect(
      await screen.findByText("You\u2019re up to date.")
    ).toBeInTheDocument();
    expect(
      await screen.findByText("1 article is waiting to be rated")
    ).toBeInTheDocument();
  });

  it("tells a reader without sources how to start", async () => {
    renderView(fine);

    expect(
      await screen.findByText("No articles available yet.")
    ).toBeInTheDocument();
    expect(screen.getByText(/Add some RSS feeds/)).toBeInTheDocument();
    expect(screen.queryByText(/up to date/)).not.toBeInTheDocument();
  });

  const withArticles = (count: number) =>
    vi.mocked(api.getNewspaperArticles).mockResolvedValue(
      Array.from({ length: count }, (_, i) => ({
        ...mockArticle,
        id: i + 1,
        llm_title: `Headline ${i + 1}`,
      }))
    );

  it("keeps service notices but hides reader hints on a full newspaper", async () => {
    auth.isOperator = true;
    withArticles(6);
    renderView(operatorProblems);

    expect(await screen.findByText("Headline 1")).toBeInTheDocument();
    expect(
      await screen.findByText("Article rating has been failing for 2 days")
    ).toBeInTheDocument();
    expect(screen.queryByText(/waiting to be rated/)).not.toBeInTheDocument();
    expect(screen.queryByText(/feeds are failing/)).not.toBeInTheDocument();
  });

  it("shows reader hints above a thin newspaper", async () => {
    auth.isOperator = false;
    withArticles(2);
    renderView({ ...fine, waiting_articles: 7, failing_feeds: 2 });

    expect(await screen.findByText("Headline 1")).toBeInTheDocument();
    expect(
      await screen.findByText("7 articles are waiting to be rated")
    ).toBeInTheDocument();
    expect(screen.getByText("2 feeds are failing")).toBeInTheDocument();
    expect(screen.queryByText(/ratings are delayed/)).not.toBeInTheDocument();
  });

  describe("while new sources are fetched", () => {
    const fetching = { ...fine, fetching_new_sources: true };
    const withFeeds = () =>
      vi.mocked(api.getFeeds).mockResolvedValue([
        { id: 1 } as Awaited<ReturnType<typeof api.getFeeds>>[number],
      ]);

    it("says so on an empty front page instead of up to date", async () => {
      withFeeds();
      renderView(fetching);

      expect(
        await screen.findByText("New articles are being fetched and rated.")
      ).toBeInTheDocument();
      expect(screen.queryByText(/up to date/)).not.toBeInTheDocument();
      expect(
        screen.queryByText("No articles available yet.")
      ).not.toBeInTheDocument();
    });

    it("says so below the stories of a thin front page", async () => {
      withArticles(2);
      renderView(fetching);

      expect(await screen.findByText("Headline 1")).toBeInTheDocument();
      expect(
        await screen.findByText("New articles are being fetched and rated.")
      ).toBeInTheDocument();
    });

    it("leaves a full front page as it is", async () => {
      withArticles(6);
      renderView(fetching);

      expect(await screen.findByText("Headline 6")).toBeInTheDocument();
      expect(screen.queryByText(/being fetched/)).not.toBeInTheDocument();
    });

    it("keeps the failing feeds hint", async () => {
      withFeeds();
      renderView({ ...fetching, failing_feeds: 1 });

      expect(
        await screen.findByText("New articles are being fetched and rated.")
      ).toBeInTheDocument();
      expect(await screen.findByText("1 feed is failing")).toBeInTheDocument();
    });

    describe("when the server is done", () => {
      const edition = (updated: string, ids: number[]) => ({
        id: 1,
        user_id: 1,
        date: "2026-12-26",
        structure: { today: ids, categories: {} },
        created_at: "2026-12-26T00:00:00",
        updated_at: updated,
        articles: ids.map((id) => ({
          ...mockArticle,
          id,
          llm_title: `Headline ${id}`,
        })),
      });

      it("keeps the line until the new edition answered, then shows its stories", async () => {
        withFeeds();
        const { queryClient } = renderView(fetching);
        expect(
          await screen.findByText("New articles are being fetched and rated.")
        ).toBeInTheDocument();

        let answer: (paper: ReturnType<typeof edition>) => void = () => {};
        vi.mocked(api.getTodayNewspaper).mockImplementation(
          () =>
            new Promise((resolve) => {
              answer = resolve as typeof answer;
            }) as ReturnType<typeof api.getTodayNewspaper>
        );
        vi.mocked(api.getStatus).mockResolvedValue(fine);
        await queryClient.invalidateQueries({ queryKey: ["status"] });

        await waitFor(() => expect(api.getTodayNewspaper).toHaveBeenCalled());
        expect(
          screen.getByText("New articles are being fetched and rated.")
        ).toBeInTheDocument();
        expect(screen.queryByText(/up to date/)).not.toBeInTheDocument();

        answer(edition("2026-12-26T01:00:00", [7]));
        expect(await screen.findByText("Headline 7")).toBeInTheDocument();
        expect(screen.queryByText(/being fetched/)).not.toBeInTheDocument();
        expect(screen.queryByText(/up to date/)).not.toBeInTheDocument();
      });

      it("says up to date when the new edition is really empty", async () => {
        withFeeds();
        const { queryClient } = renderView(fetching);
        expect(
          await screen.findByText("New articles are being fetched and rated.")
        ).toBeInTheDocument();

        vi.mocked(api.getStatus).mockResolvedValue(fine);
        await queryClient.invalidateQueries({ queryKey: ["status"] });

        expect(
          await screen.findByText("You\u2019re up to date.")
        ).toBeInTheDocument();
        expect(screen.queryByText(/being fetched/)).not.toBeInTheDocument();
      });
    });
  });
});
