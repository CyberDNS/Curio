import axios from "axios";
import type {
  Article,
  ReaderState,
  ReaderStateCounts,
  Category,
  Feed,
  UserSettings,
  FeedCreate,
  CategoryCreate,
  SettingsCreate,
  Newspaper,
  SavedArticle,
  SavedArticleWithArticle,
  Tag,
  FetchFeedsResult,
  WorthSubscribing,
  AppStatus,
  DiscoverResult,
  FeedListImportResult,
  FirstSteps,
  FeedListPreview,
  FeedListSummary,
  TopicOptions,
  TopicPreview,
  TopicRequest,
  AdminUser,
  AdminActionResult,
  SignupMode,
  UserAILimit,
  Learned,
  Newsletter,
  NewsletterMode,
  ReadingView,
  WaitingEmail,
} from "../types";

const API_BASE_URL = import.meta.env.VITE_API_URL || "/api";

const api = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    "Content-Type": "application/json",
    // Marks Curio's own page: another website cannot add this header without
    // the server's consent (the backend's site guard relies on it)
    "X-Curio-Client": "web",
  },
  withCredentials: true, // Include cookies in requests
});

// Note: Auth token is now sent via HttpOnly cookie automatically
// No need to manually add Authorization header

// Track if we're currently refreshing to prevent multiple refresh attempts
let isRefreshing = false;
let failedQueue: Array<{
  resolve: (value?: unknown) => void;
  reject: (reason?: unknown) => void;
}> = [];

const processQueue = (error: unknown = null) => {
  failedQueue.forEach((prom) => {
    if (error) {
      prom.reject(error);
    } else {
      prom.resolve();
    }
  });
  failedQueue = [];
};

export type AccessRefusal = "deactivated" | "pending";

/** Why the server refused the account, from a 403 answer, or null */
export function accessRefusal(status?: number, detail?: unknown): AccessRefusal | null {
  if (status !== 403) return null;
  if (detail === "account_deactivated") return "deactivated";
  if (detail === "account_pending") return "pending";
  return null;
}

function refusalOf(error: unknown): AccessRefusal | null {
  const response = (error as { response?: { status?: number; data?: { detail?: unknown } } })
    ?.response;
  return accessRefusal(response?.status, response?.data?.detail);
}

/** The account was deactivated or waits for approval: leave the app at once */
function announceRefusal(reason: AccessRefusal) {
  window.dispatchEvent(new CustomEvent("authRefused", { detail: reason }));
}

/** A refresh that gets no answer in this time fails, without a sign-out */
const REFRESH_TIMEOUT_MS = 15_000;

/**
 * An edition or its articles that take longer than this are asked again
 * instead of being waited for without end
 */
export const EDITION_TIMEOUT_MS = 30_000;

/** The server answered the refresh with a clear no (401 or 403) */
function refreshRefused(error: unknown): boolean {
  const status = (error as { response?: { status?: number } })?.response?.status;
  return status === 401 || status === 403;
}

// Response interceptor to handle token refresh on 401 errors
api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config;

    const refusal = refusalOf(error);
    if (refusal) {
      announceRefusal(refusal);
      return Promise.reject(error);
    }

    // If error is 401 and we haven't already tried to refresh
    if (error.response?.status === 401 && !originalRequest._retry) {

      // Don't try to refresh if we're already on auth endpoints
      if (
        originalRequest.url?.includes("/auth/refresh") ||
        originalRequest.url?.includes("/auth/login")
      ) {
        return Promise.reject(error);
      }

      if (isRefreshing) {
        // If already refreshing, queue this request
        return new Promise((resolve, reject) => {
          failedQueue.push({ resolve, reject });
        })
          .then(() => api(originalRequest))
          .catch((err) => Promise.reject(err));
      }

      originalRequest._retry = true;
      isRefreshing = true;

      try {
        // Attempt to refresh the token
        await axios.post(
          `${API_BASE_URL}/auth/refresh`,
          {},
          { withCredentials: true, timeout: REFRESH_TIMEOUT_MS }
        );

        // Token refreshed successfully, process queued requests
        processQueue();

        // Retry the original request
        return api(originalRequest);
      } catch (refreshError) {
        console.error("[Auth] Token refresh failed:", refreshError);
        // Refresh failed, process queue with error
        processQueue(refreshError);

        // Dispatch event to trigger logout/redirect to login. Only the
        // server saying no ends the session: a network gap, a timeout or a
        // server error only fails this request
        const refusal = refusalOf(refreshError);
        if (refusal) {
          announceRefusal(refusal);
        } else if (refreshRefused(refreshError)) {
          window.dispatchEvent(new Event("authExpired"));
        }

        return Promise.reject(refreshError);
      } finally {
        isRefreshing = false;
      }
    }

    return Promise.reject(error);
  }
);

// Articles
export const getArticles = async (params?: {
  skip?: number;
  limit?: number;
  category_id?: number;
  feed_id?: number;
  selected_only?: boolean;
  unread_only?: boolean;
  days_back?: number;
  balanced?: boolean;
  state?: ReaderState;
}): Promise<Article[]> => {
  const { data } = await api.get("/articles/", { params });
  return data;
};

/** How many of the reader's articles each reader state matches */
export const getArticleStateCounts = async (params?: {
  category_id?: number;
  feed_id?: number;
  days_back?: number;
}): Promise<ReaderStateCounts> => {
  const { data } = await api.get("/articles/state-counts", { params });
  return data;
};

export const getArticle = async (id: number): Promise<Article> => {
  const { data } = await api.get(`/articles/${id}`);
  return data;
};

export const getArticlesBatch = async (
  articleIds: number[]
): Promise<Article[]> => {
  const { data } = await api.post("/articles/batch", articleIds);
  return data;
};

/** Records that the reader clicked through to the article's source */
export const openArticle = async (id: number): Promise<Article> => {
  const { data } = await api.post(`/articles/${id}/open`);
  return data;
};

export const updateArticle = async (
  id: number,
  update: Partial<Article>
): Promise<Article> => {
  const { data } = await api.put(`/articles/${id}`, update);
  return data;
};

/** Records that articles were on screen; they stay unread */
export const markArticlesShown = async (articleIds: number[]): Promise<void> => {
  await api.post("/articles/mark-shown", { article_ids: articleIds });
};

/** Same as markArticlesShown, but the request survives the page going away
 * (reload, close). Authentication is the cookie, so no header is needed. */
export const markArticlesShownOnLeave = async (articleIds: number[]): Promise<void> => {
  const response = await fetch(`${API_BASE_URL}/articles/mark-shown`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ article_ids: articleIds }),
    credentials: "include",
    keepalive: true,
  });
  if (!response.ok) throw new Error(`mark-shown failed: ${response.status}`);
};

export const markAllRead = async (category_id?: number): Promise<void> => {
  await api.post("/articles/mark-all-read", null, { params: { category_id } });
};

export const getRelatedArticles = async (
  articleId: number
): Promise<Article[]> => {
  const { data } = await api.get(`/articles/${articleId}/related`);
  return data;
};

export const downvoteArticle = async (
  articleId: number
): Promise<{ message: string; user_vote: number }> => {
  const { data } = await api.post(`/articles/${articleId}/downvote`);
  return data;
};

export const explainScoreAdjustment = async (
  articleId: number
): Promise<{
  explanation: string;
  has_adjustment: boolean;
  original_score?: number;
  adjusted_score?: number;
  brief_reason?: string;
}> => {
  const { data } = await api.get(`/articles/${articleId}/explain-adjustment`);
  return data;
};

export const getUnreadCounts = async (): Promise<Record<string, number>> => {
  const { data } = await api.get("/articles/unread-counts");
  return data;
};

// Categories
export const getCategories = async (): Promise<Category[]> => {
  const { data } = await api.get("/categories/");
  return data;
};

export const createCategory = async (
  category: CategoryCreate
): Promise<Category> => {
  const { data } = await api.post("/categories/", category);
  return data;
};

export const updateCategory = async (
  id: number,
  update: Partial<Category>
): Promise<Category> => {
  const { data } = await api.put(`/categories/${id}`, update);
  return data;
};

export const deleteCategory = async (id: number): Promise<void> => {
  await api.delete(`/categories/${id}`);
};

export const reorderCategories = async (
  categoryIds: number[]
): Promise<Category[]> => {
  const { data } = await api.post("/categories/reorder", categoryIds);
  return data;
};

// Feeds
export const getFeeds = async (): Promise<Feed[]> => {
  const { data } = await api.get("/feeds/");
  return data;
};

/** Add a source; with fetchLater, in the first steps, it is fetched only
 * with the first newspaper */
export const createFeed = async (
  feed: FeedCreate,
  options?: { fetchLater?: boolean }
): Promise<Feed> => {
  const { data } = await api.post("/feeds/", feed, {
    params: options?.fetchLater ? { fetch_later: true } : undefined,
  });
  return data;
};

export const updateFeed = async (
  id: number,
  update: Partial<Feed>
): Promise<Feed> => {
  const { data } = await api.put(`/feeds/${id}`, update);
  return data;
};

/** The paid source the reader ran into most often lately, or null */
export const getWorthSubscribing =
  async (): Promise<WorthSubscribing | null> => {
    const { data } = await api.get("/feeds/worth-subscribing");
    return data ?? null;
  };

export const deleteFeed = async (id: number): Promise<void> => {
  await api.delete(`/feeds/${id}`);
};

/** What a feed list (OPML file) would add; adds nothing */
export const previewFeedList = async (file: Blob): Promise<FeedListPreview> => {
  const { data } = await api.post("/feeds/opml/preview", file, {
    headers: { "Content-Type": "application/xml" },
  });
  return data;
};

/** Add the sources the reader confirmed from a feed list */
export const importFeedList = async (
  sources: { url: string; name: string }[],
  options?: { fetchLater?: boolean }
): Promise<FeedListImportResult> => {
  const { data } = await api.post(
    "/feeds/opml/import",
    { sources },
    { params: options?.fetchLater ? { fetch_later: true } : undefined }
  );
  return data;
};

// First steps of a new reader
export const getFirstSteps = async (): Promise<FirstSteps> => {
  const { data } = await api.get("/first-steps");
  return data;
};

/** Fetch the reader's sources, rate them and make the first newspaper */
export const startFirstNewspaper = async (): Promise<FirstSteps> => {
  const { data } = await api.post("/first-steps/start");
  return data;
};

export const skipFirstSteps = async (): Promise<FirstSteps> => {
  const { data } = await api.post("/first-steps/skip");
  return data;
};

/** Back to the setup when the first newspaper could not be made */
export const reopenFirstSteps = async (): Promise<FirstSteps> => {
  const { data } = await api.post("/first-steps/reopen");
  return data;
};

/** The reader's feeds as an OPML file */
export const exportFeedList = async (): Promise<Blob> => {
  const { data } = await api.get("/feeds/opml", { responseType: "blob" });
  return data;
};

/** How many feeds an export holds, and what it leaves out */
export const getFeedListSummary = async (): Promise<FeedListSummary> => {
  const { data } = await api.get("/feeds/opml/summary");
  return data;
};

/** Find the feeds and news sitemaps of a site (or check one address) */
export const discoverSources = async (url: string): Promise<DiscoverResult> => {
  const { data } = await api.post("/feeds/discover", { url });
  return data;
};

/** The search service for topics and the choices of the topic form */
export const getTopicOptions = async (): Promise<TopicOptions> => {
  const { data } = await api.get("/feeds/topic-options");
  return data;
};

/** The latest headlines a topic would bring */
export const previewTopic = async (
  topic: TopicRequest
): Promise<TopicPreview> => {
  const { data } = await api.post("/feeds/topic-preview", topic);
  return data;
};

/** Search a failing feed's site again for a new address */
export const rediscoverFeed = async (id: number): Promise<Feed> => {
  const { data } = await api.post(`/feeds/${id}/rediscover`);
  return data;
};

/** Switch a feed to the address Curio found for it */
export const acceptFeedSuggestion = async (id: number): Promise<Feed> => {
  const { data } = await api.post(`/feeds/${id}/accept-suggestion`);
  return data;
};

// Settings
export const getSettings = async (): Promise<UserSettings[]> => {
  const { data } = await api.get("/settings/");
  return data;
};

export const getSetting = async (key: string): Promise<UserSettings> => {
  const { data } = await api.get(`/settings/${key}`);
  return data;
};

export const createOrUpdateSetting = async (
  setting: SettingsCreate
): Promise<UserSettings> => {
  const { data } = await api.post("/settings/", setting);
  return data;
};

// Actions
export const fetchFeeds = async (
  feedId?: number,
  daysBack?: number
): Promise<FetchFeedsResult> => {
  const { data } = await api.post("/actions/fetch-feeds", null, {
    params: { feed_id: feedId, days_back: daysBack },
  });
  return data;
};

export const getStatus = async (): Promise<AppStatus> => {
  const { data } = await api.get("/status");
  return data;
};

export const processArticles = async (
  daysBack?: number
): Promise<{ message: string; processed_count: number }> => {
  const { data } = await api.post("/actions/process-articles", null, {
    params: { days_back: daysBack },
  });
  return data;
};

export const regenerateSummaries = async (
  category_id?: number
): Promise<{ message: string; count: number }> => {
  const { data } = await api.post("/actions/regenerate-summaries", null, {
    params: { category_id },
  });
  return data;
};

export const reprocessArticle = async (
  article_id: number
): Promise<{
  message: string;
  processed: boolean;
  /** The user's daily AI limit is reached: the article kept its rating */
  limit_reached?: boolean;
  resets_at?: string;
}> => {
  const { data } = await api.post(`/actions/reprocess-article/${article_id}`);
  return data;
};

export const runFullUpdate = async (): Promise<{
  message: string;
  status?: string;
  limit_reached?: boolean;
  resets_at?: string;
  new_articles?: number;
  processed_articles?: number;
  today_count?: number;
  category_count?: number;
}> => {
  // Extended timeout for long-running operation (5 minutes)
  // Note: This operation now runs in background and returns immediately
  const { data } = await api.post("/actions/run-full-update", null, {
    timeout: 300000, // 5 minutes fallback
  });
  return data;
};

// Newspapers
/**
 * Today's edition. With `fresh` the server puts it together again first,
 * which the front page asks for when the reader comes back.
 */
/**
 * Today's edition; ``fresh`` puts it together again first. With a ``section``
 * the answer also carries that section's articles, so the page needs no
 * second request before it can show them.
 */
export const getTodayNewspaper = async (
  fresh: boolean = false,
  section?: string
): Promise<Newspaper> => {
  const params: Record<string, string | boolean> = {};
  if (fresh) params.fresh = true;
  if (section) params.section = section;
  const { data } = await api.get("/newspapers/today", {
    params: Object.keys(params).length ? params : undefined,
    timeout: EDITION_TIMEOUT_MS,
  });
  return data;
};

export const getNewspaperByDate = async (date: string): Promise<Newspaper> => {
  const { data } = await api.get(`/newspapers/date/${date}`, {
    timeout: EDITION_TIMEOUT_MS,
  });
  return data;
};

export const getNewspaperHistory = async (
  daysBack: number = 7
): Promise<Newspaper[]> => {
  const { data } = await api.get("/newspapers/history", {
    params: { days_back: daysBack },
  });
  return data;
};

export const getAvailableNewspaperDates = async (
  daysBack: number = 7
): Promise<string[]> => {
  const { data } = await api.get("/newspapers/dates", {
    params: { days_back: daysBack },
  });
  return data;
};

export const regenerateTodayNewspaper = async (): Promise<{
  message: string;
  date: string;
  today_count: number;
  category_count: number;
}> => {
  const { data } = await api.post("/newspapers/regenerate");
  return data;
};

/** The articles of a newspaper page, with whether the reader saved each */
export const getNewspaperArticles = async (
  newspaperId: number,
  section?: string
): Promise<Article[]> => {
  const { data } = await api.get(`/newspapers/${newspaperId}/articles`, {
    params: { section },
    timeout: EDITION_TIMEOUT_MS,
  });
  return data;
};

// Image URL handler - Returns local path for downloaded images, or proxy for external URLs
export const getProxiedImageUrl = (
  imageUrl: string | null | undefined
): string | null => {
  if (!imageUrl) return null;

  // If it's already a local media path, return it with the API base URL
  if (imageUrl.startsWith("/media/")) {
    return `${API_BASE_URL}${imageUrl}`;
  }

  // Legacy support for old static paths
  if (imageUrl.startsWith("/static/")) {
    return `${API_BASE_URL}${imageUrl}`;
  }

  // For external URLs, use the proxy (though this should rarely happen now)
  const encodedUrl = encodeURIComponent(imageUrl);
  return `${API_BASE_URL}/proxy/image?url=${encodedUrl}`;
};

// Saved Articles
export const saveArticle = async (articleData: {
  article_id: number;
  tag_names?: string[];
}): Promise<SavedArticle> => {
  const { data } = await api.post("/saved-articles/", articleData);
  return data;
};

export const getSavedArticles = async (params?: {
  skip?: number;
  limit?: number;
  tags?: string[];
}): Promise<SavedArticleWithArticle[]> => {
  const { data } = await api.get("/saved-articles/", {
    params,
    paramsSerializer: {
      indexes: null, // Use tags=value1&tags=value2 format instead of tags[0]=value1
    },
  });
  return data;
};

export const getSavedArticle = async (
  id: number
): Promise<SavedArticleWithArticle> => {
  const { data } = await api.get(`/saved-articles/${id}`);
  return data;
};

export const updateSavedArticleTags = async (
  id: number,
  tagData: { tag_names: string[] }
): Promise<SavedArticle> => {
  const { data } = await api.put(`/saved-articles/${id}/tags`, tagData);
  return data;
};

export const unsaveArticle = async (id: number): Promise<void> => {
  await api.delete(`/saved-articles/${id}`);
};

export const checkArticleSaved = async (
  articleId: number
): Promise<{ is_saved: boolean; saved_article_id: number | null }> => {
  const { data } = await api.get(`/saved-articles/check/${articleId}`);
  return data;
};

// Tags
export const getTags = async (params?: { search?: string }): Promise<Tag[]> => {
  const { data } = await api.get("/tags/", { params });
  return data;
};

// Administration (administrators only)
export const getAdminUsers = async (): Promise<AdminUser[]> => {
  const { data } = await api.get("/admin/users");
  return data;
};

export const setUserState = async (
  id: number,
  action: "deactivate" | "reactivate" | "approve"
): Promise<AdminUser> => {
  const { data } = await api.post(`/admin/users/${id}/${action}`);
  return data;
};

export const deleteUser = async (id: number): Promise<AdminActionResult> => {
  const { data } = await api.delete(`/admin/users/${id}`);
  return data;
};

export const getSignupMode = async (): Promise<SignupMode> => {
  const { data } = await api.get("/admin/signup");
  return data.mode;
};

export const setSignupMode = async (mode: SignupMode): Promise<SignupMode> => {
  const { data } = await api.put("/admin/signup", { mode });
  return data.mode;
};

/** The default daily AI limit of every user; null for no limit */
export const getDefaultAILimit = async (): Promise<number | null> => {
  const { data } = await api.get("/admin/ai-limit");
  return data.limit;
};

export const setDefaultAILimit = async (
  limit: number | null
): Promise<number | null> => {
  const { data } = await api.put("/admin/ai-limit", { limit });
  return data.limit;
};

export const setUserAILimit = async (
  id: number,
  limit: UserAILimit
): Promise<AdminUser> => {
  const { data } = await api.put(`/admin/users/${id}/ai-limit`, limit);
  return data;
};

export const runInstanceAction = async (
  action: "cleanup" | "fetch-all"
): Promise<AdminActionResult> => {
  const { data } = await api.post(`/admin/actions/${action}`);
  return data;
};

export default api;

/** What Curio learned about the signed-in reader */
export const getLearned = async (): Promise<Learned> => {
  const { data } = await api.get("/learned");
  return data;
};

/** Forget a learned subject: undoes that down-vote */
export const removeLearnedSubject = async (articleId: number): Promise<void> => {
  await api.delete(`/learned/subjects/${articleId}`);
};

/** Forget the opens of one subject the reader reads more of */
export const removeOpenedSubject = async (openIds: number[]): Promise<void> => {
  await api.post("/learned/opened/remove", { open_ids: openIds });
};

/** Make a source neutral again */
export const resetLearnedSource = async (feedId: number): Promise<void> => {
  await api.delete(`/learned/sources/${feedId}`);
};

// Newsletters (only when the server reads a newsletter mailbox)
export const getNewsletterAddress = async (): Promise<string> => {
  const { data } = await api.get("/newsletters/address");
  return data.address;
};

export const renewNewsletterAddress = async (): Promise<string> => {
  const { data } = await api.post("/newsletters/address/renew");
  return data.address;
};

export const getWaitingEmails = async (): Promise<WaitingEmail[]> => {
  const { data } = await api.get("/newsletters/waiting");
  return data;
};

export const getWaitingEmail = async (id: number): Promise<ReadingView> => {
  const { data } = await api.get(`/newsletters/waiting/${id}`);
  return data;
};

export const approveWaitingEmail = async (
  id: number
): Promise<{ newsletter: Newsletter; new_articles: number }> => {
  const { data } = await api.post(`/newsletters/waiting/${id}/approve`);
  return data;
};

export const discardWaitingEmail = async (id: number): Promise<void> => {
  await api.delete(`/newsletters/waiting/${id}`);
};

export const getNewsletters = async (): Promise<Newsletter[]> => {
  const { data } = await api.get("/newsletters");
  return data;
};

export const updateNewsletter = async (
  id: number,
  update: { mode?: NewsletterMode; is_active?: boolean; name?: string }
): Promise<Newsletter> => {
  const { data } = await api.put(`/newsletters/${id}`, update);
  return data;
};

/** A newsletter issue that is one long text, for the reading view */
export const getReadingView = async (articleId: number): Promise<ReadingView> => {
  const { data } = await api.get(`/articles/${articleId}/reading`);
  return data;
};
