/**
 * Defaults for a test that mocks the whole api module with
 * `vi.mock("../../services/api")`: the calls every page makes in the
 * background answer with "nothing special", so a test only sets up the
 * calls of the flow it checks.
 */
import { vi } from "vitest";
import * as api from "../services/api";
import type { AppStatus, TopicOptions } from "../types";

export const quietStatus: AppStatus = {
  waiting_articles: 0,
  failing_feeds: 0,
  ratings_delayed: false,
  operator: null,
  version: "1.0.0",
};

export const topicOptions: TopicOptions = {
  service: { name: "Bing News", url: "https://www.bing.com/news", provider: "Microsoft" },
  languages: [
    { code: "en", name: "English" },
    { code: "de", name: "German" },
  ],
  regions: [{ code: "lu", name: "Luxembourg" }],
  default_language: "de",
  daily_articles: 20,
};

export function mockApiDefaults() {
  vi.mocked(api.getTopicOptions).mockResolvedValue(topicOptions);
  vi.mocked(api.getProxiedImageUrl).mockImplementation((url) => url ?? null);
  vi.mocked(api.getStatus).mockResolvedValue(quietStatus);
  vi.mocked(api.getFirstSteps).mockResolvedValue({
    step: "none",
    sources: 1,
    articles: 0,
    rated: 0,
  });
  vi.mocked(api.getSetting).mockRejectedValue(new Error("not set"));
  vi.mocked(api.getAvailableNewspaperDates).mockResolvedValue([]);
  vi.mocked(api.checkArticleSaved).mockResolvedValue({
    is_saved: false,
    saved_article_id: null,
  });
  vi.mocked(api.getTags).mockResolvedValue([]);
  vi.mocked(api.getRelatedArticles).mockResolvedValue([]);
  vi.mocked(api.getArticles).mockResolvedValue([]);
  vi.mocked(api.getArticleStateCounts).mockResolvedValue({
    all: 0,
    not_seen: 0,
    opened: 0,
    dismissed: 0,
    saved: 0,
    downvoted: 0,
    waiting: 0,
  });
  vi.mocked(api.getCategories).mockResolvedValue([]);
  vi.mocked(api.getWorthSubscribing).mockResolvedValue(null);
  vi.mocked(api.markArticlesShown).mockResolvedValue();
  vi.mocked(api.markArticlesShownOnLeave).mockResolvedValue();
  vi.mocked(api.openArticle).mockImplementation(
    async (id) => ({ id, is_read: true }) as never
  );
  vi.mocked(api.updateArticle).mockImplementation(async (id, update) => ({
    id,
    ...update,
  }) as never);
}

/** A logged-in user for components that read the auth context */
export const loggedInAuth = {
  useAuth: () => ({
    user: { id: 1, name: "Reader", email: "reader@example.com", picture: "" },
    token: "cookie",
    isLoading: false,
    login: vi.fn(),
    logout: vi.fn(),
  }),
};
