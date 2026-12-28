import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getFeeds,
  updateFeed,
  deleteFeed,
  fetchFeeds,
  rediscoverFeed,
  acceptFeedSuggestion,
  getWorthSubscribing,
} from "../../services/api";
import AddSourceForm, { SourceKind } from "./AddSourceForm";
import {
  Plus,
  Trash2,
  Loader2,
  RefreshCw,
  Pencil,
  AlertTriangle,
  Search,
} from "lucide-react";
import type { Feed, FetchFeedsResult } from "../../types";
import { durationSince, parseServerDate } from "../../utils/serverTime";

function FeedRepair({ feed }: { feed: Feed }) {
  const queryClient = useQueryClient();
  const onSuccess = () =>
    queryClient.invalidateQueries({ queryKey: ["feeds"] });
  const search = useMutation({
    mutationFn: () => rediscoverFeed(feed.id),
    onSuccess,
  });
  const accept = useMutation({
    mutationFn: () => acceptFeedSuggestion(feed.id),
    onSuccess,
  });

  if (feed.suggested_url) {
    return (
      <div className="mt-2 pt-2 border-t border-red-200">
        <p className="font-semibold">
          New address found
          {feed.suggested_source_type === "news_sitemap" && " (news sitemap)"}:
        </p>
        <p className="text-xs break-all">{feed.suggested_url}</p>
        <button
          type="button"
          onClick={() => accept.mutate()}
          disabled={accept.isPending}
          className="mt-2 px-3 py-1 bg-newspaper-900 text-white text-xs hover:bg-newspaper-700 transition-colors disabled:opacity-50"
        >
          {accept.isPending ? "Switching..." : "Use this address"}
        </button>
        {accept.isError && (
          <p className="text-xs mt-1">
            Could not switch: {accept.error.message}
          </p>
        )}
      </div>
    );
  }
  return (
    <div className="mt-2">
      {feed.rediscovered_at && !search.isPending && (
        <p className="text-xs">
          Curio searched the site {durationSince(feed.rediscovered_at)} ago and
          found no new address.
        </p>
      )}
      <button
        type="button"
        onClick={() => search.mutate()}
        disabled={search.isPending}
        className="mt-1 inline-flex items-center gap-1 px-3 py-1 border border-red-300 text-xs hover:bg-red-100 transition-colors disabled:opacity-50"
      >
        {search.isPending ? (
          <Loader2 className="w-3 h-3 animate-spin" />
        ) : (
          <Search className="w-3 h-3" />
        )}
        {search.isPending
          ? "Searching..."
          : "Search the site for a new address"}
      </button>
      {search.isError && (
        <p className="text-xs mt-1">
          The search failed: {search.error.message}
        </p>
      )}
    </div>
  );
}

function FeedHealth({ feed }: { feed: Feed }) {
  if (feed.failing_since) {
    return (
      <div
        className="mt-2 p-2 bg-red-50 border border-red-200 text-sm text-red-800 flex items-start gap-2"
        role="status"
      >
        <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
        <div className="min-w-0 break-words">
          <p className="font-semibold">
            Failing for {durationSince(feed.failing_since)}
            {feed.last_error && `: ${feed.last_error}`}
          </p>
          <p className="text-xs">
            {feed.last_fetched
              ? `Last successful fetch ${durationSince(feed.last_fetched)} ago. `
              : "Never fetched successfully. "}
            Check the feed URL, or delete the feed if the site no longer offers
            it.
          </p>
          <FeedRepair feed={feed} />
        </div>
      </div>
    );
  }
  if (feed.last_fetched) {
    return (
      <p
        className="text-xs text-newspaper-500 mt-1"
        title={parseServerDate(feed.last_fetched).toLocaleString()}
      >
        Last fetched successfully {durationSince(feed.last_fetched)} ago
      </p>
    );
  }
  return null;
}

/** The reader's "I subscribe" switch for one source; saves right away */
function SubscribeSwitch({ feed }: { feed: Feed }) {
  const queryClient = useQueryClient();
  const toggle = useMutation({
    mutationFn: (subscribed: boolean) =>
      updateFeed(feed.id, { is_subscribed: subscribed }),
    onSuccess: () => {
      // Paywall marks and the hint depend on the reader's subscriptions
      for (const key of [
        "feeds",
        "worthSubscribing",
        "articles",
        "newspaper",
        "newspapers",
        "relatedArticles",
        "savedArticles",
      ]) {
        queryClient.invalidateQueries({ queryKey: [key] });
      }
    },
  });
  const checked = toggle.isPending
    ? toggle.variables
    : Boolean(feed.is_subscribed);
  return (
    <label className="inline-flex items-center gap-2 mt-1 text-sm text-newspaper-700 cursor-pointer">
      <input
        type="checkbox"
        role="switch"
        checked={checked}
        disabled={toggle.isPending}
        onChange={(e) => toggle.mutate(e.target.checked)}
        className="w-4 h-4"
        aria-label={`I subscribe to ${feed.source_title || feed.title || feed.url}`}
      />
      I subscribe
      {toggle.isError && (
        <span className="text-xs text-red-700">Could not save</span>
      )}
    </label>
  );
}

/** One quiet line: the paid source the reader ran into most often lately */
function WorthSubscribingHint() {
  const { data: hint } = useQuery({
    queryKey: ["worthSubscribing"],
    queryFn: getWorthSubscribing,
  });
  if (!hint) return null;
  const articles =
    hint.article_count === 1
      ? "1 paywalled article"
      : `${hint.article_count} paywalled articles`;
  return (
    <p className="text-sm text-newspaper-600 italic">
      You ran into {articles} from {hint.source} in the last {hint.days} days,
      which might be worth a subscription.
    </p>
  );
}

function FetchResult({ result }: { result: FetchFeedsResult }) {
  if (!result.success) {
    return (
      <div className="mb-6 p-3 bg-red-50 border border-red-200 text-sm text-red-800">
        <p className="font-semibold">The feed could not be fetched</p>
        <p>{result.error ? `Reason: ${result.error}` : result.message}</p>
      </div>
    );
  }
  return (
    <div className="mb-6 p-3 bg-newspaper-50 border border-newspaper-300 text-sm text-newspaper-800">
      <p className="font-semibold">
        {result.new_articles === 0
          ? "No new articles."
          : result.new_articles === 1
            ? "1 new article fetched."
            : `${result.new_articles} new articles fetched.`}
      </p>
      {result.new_articles > 0 && (
        <p>
          They appear in the newspaper only after the AI has rated them, which
          happens automatically in the background.
        </p>
      )}
    </div>
  );
}

export default function FeedSettings() {
  const queryClient = useQueryClient();
  const [showForm, setShowForm] = useState(false);
  const [editingFeed, setEditingFeed] = useState<Feed | null>(null);
  const [showFetchDialog, setShowFetchDialog] = useState(false);
  const [fetchingFeedId, setFetchingFeedId] = useState<number | null>(null);
  const [daysBack, setDaysBack] = useState<number>(7);
  const [fetchingFeeds, setFetchingFeeds] = useState<Set<number>>(new Set());
  const [fetchResult, setFetchResult] = useState<FetchFeedsResult | null>(null);

  const { data: feeds = [], isLoading } = useQuery({
    queryKey: ["feeds"],
    queryFn: getFeeds,
  });

  const updateMutation = useMutation({
    mutationFn: ({ id, data }: { id: number; data: Partial<Feed> }) =>
      updateFeed(id, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["feeds"] });
      setEditingFeed(null);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: deleteFeed,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["feeds"] });
    },
  });

  const fetchMutation = useMutation({
    mutationFn: ({ feedId, days }: { feedId?: number; days: number }) =>
      fetchFeeds(feedId, days),
    onSuccess: (result, variables) => {
      queryClient.invalidateQueries({ queryKey: ["articles"] });
      queryClient.invalidateQueries({ queryKey: ["feeds"] });
      queryClient.invalidateQueries({ queryKey: ["status"] });
      setFetchingFeeds((prev) => {
        const next = new Set(prev);
        if (variables.feedId) {
          next.delete(variables.feedId);
        } else {
          next.clear();
        }
        return next;
      });
      setFetchResult(result);
    },
    onError: (error, variables) => {
      setFetchResult({
        success: false,
        message: `The fetch failed: ${error.message}`,
        new_articles: 0,
        error: null,
      });
      setFetchingFeeds((prev) => {
        const next = new Set(prev);
        if (variables.feedId) {
          next.delete(variables.feedId);
        } else {
          next.clear();
        }
        return next;
      });
    },
  });

  const handleUpdate = (e: React.FormEvent) => {
    e.preventDefault();
    if (editingFeed) {
      updateMutation.mutate({
        id: editingFeed.id,
        data: {
          url: editingFeed.url,
          title: editingFeed.title,
          source_title: editingFeed.source_title,
          description: editingFeed.description,
          is_active: editingFeed.is_active,
          fetch_interval: editingFeed.fetch_interval,
          load_full_text: editingFeed.load_full_text ?? true,
        },
      });
    }
  };

  const handleFetchClick = (feedId?: number) => {
    setFetchingFeedId(feedId || null);
    setFetchResult(null);
    setShowFetchDialog(true);
  };

  const closeFetchDialog = () => {
    setShowFetchDialog(false);
    setFetchingFeedId(null);
    setFetchResult(null);
  };

  const handleFetchConfirm = () => {
    if (fetchingFeedId) {
      setFetchingFeeds((prev) => new Set(prev).add(fetchingFeedId));
    } else {
      // Fetching all feeds - mark all as fetching
      setFetchingFeeds(new Set(feeds.map((f) => f.id)));
    }
    fetchMutation.mutate({
      feedId: fetchingFeedId || undefined,
      days: daysBack,
    });
  };

  if (isLoading) {
    return <Loader2 className="w-6 h-6 animate-spin" />;
  }

  return (
    <div className="space-y-6">
      <h2 className="newspaper-heading text-2xl">RSS Feeds</h2>

      {/* Page Actions */}
      <div className="flex items-center gap-3">
        <button
          onClick={() => setShowForm(!showForm)}
          className="flex items-center gap-2 px-4 py-2 bg-newspaper-900 text-white hover:bg-newspaper-700 transition-colors"
        >
          <Plus className="w-4 h-4" />
          Add Feed
        </button>
      </div>

      {showForm && <AddSourceForm onClose={() => setShowForm(false)} />}

      {/* Fetch Dialog */}
      {showFetchDialog && (
        <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50">
          <div className="bg-white p-6 max-w-md w-full mx-4 border-2 border-newspaper-900">
            <h3 className="newspaper-heading text-xl mb-4">
              {fetchingFeedId ? "Fetch Feed" : "Fetch All Feeds"}
            </h3>
            <p className="text-sm text-newspaper-600 mb-4">
              {fetchingFeedId
                ? `Fetch articles from "${
                    feeds.find((f) => f.id === fetchingFeedId)?.title ||
                    "this feed"
                  }"`
                : "Fetch articles from all RSS feeds"}
            </p>
            {fetchResult ? (
              <>
                <FetchResult result={fetchResult} />
                <button
                  onClick={closeFetchDialog}
                  className="w-full px-4 py-2 bg-newspaper-900 text-white hover:bg-newspaper-700 transition-colors"
                >
                  Close
                </button>
              </>
            ) : (
              <>
                <div className="mb-6">
                  <label className="block text-sm font-medium mb-2">
                    Days to go back
                  </label>
                  <input
                    type="number"
                    min="1"
                    max="365"
                    value={daysBack}
                    onChange={(e) => setDaysBack(parseInt(e.target.value) || 7)}
                    className="w-full px-3 py-2 border border-newspaper-300 focus:outline-hidden focus:border-newspaper-900"
                    placeholder="7"
                  />
                  <p className="text-xs text-newspaper-600 mt-1">
                    Note: Most RSS feeds only provide recent articles (typically
                    10-50 items)
                  </p>
                </div>
                <div className="flex gap-2">
                  <button
                    onClick={handleFetchConfirm}
                    disabled={fetchMutation.isPending}
                    className="flex-1 px-4 py-2 bg-blue-600 text-white hover:bg-blue-700 transition-colors disabled:opacity-50"
                  >
                    {fetchMutation.isPending ? "Fetching..." : "Fetch"}
                  </button>
                  <button
                    onClick={closeFetchDialog}
                    disabled={fetchMutation.isPending}
                    className="flex-1 px-4 py-2 border border-newspaper-300 hover:bg-newspaper-100 transition-colors disabled:opacity-50"
                  >
                    Cancel
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}

      <WorthSubscribingHint />

      <div className="space-y-2">
        {feeds.map((feed) => (
          <div key={feed.id}>
            {editingFeed?.id === feed.id ? (
              // Edit form
              <form
                onSubmit={handleUpdate}
                className="border border-newspaper-300 p-4 bg-newspaper-50"
              >
                <h3 className="font-semibold mb-4">Edit Feed</h3>
                <div className="space-y-4">
                  <div>
                    <label className="block text-sm font-medium mb-1">
                      Feed URL *
                    </label>
                    <input
                      type="url"
                      value={editingFeed.url}
                      onChange={(e) =>
                        setEditingFeed({ ...editingFeed, url: e.target.value })
                      }
                      className="w-full px-3 py-2 border border-newspaper-300 focus:outline-hidden focus:border-newspaper-900"
                      required
                    />
                  </div>
                  <div>
                    <label className="block text-sm font-medium mb-1">
                      Source Title
                    </label>
                    <input
                      type="text"
                      value={editingFeed.source_title || ""}
                      onChange={(e) =>
                        setEditingFeed({
                          ...editingFeed,
                          source_title: e.target.value,
                        })
                      }
                      className="w-full px-3 py-2 border border-newspaper-300 focus:outline-hidden focus:border-newspaper-900"
                      placeholder="New York Times"
                    />
                    <p className="text-xs text-newspaper-600 mt-1">
                      Display name for this source (shown in newspaper)
                    </p>
                  </div>
                  <div>
                    <label className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={editingFeed.is_active}
                        onChange={(e) =>
                          setEditingFeed({
                            ...editingFeed,
                            is_active: e.target.checked,
                          })
                        }
                        className="w-4 h-4"
                      />
                      <span className="text-sm font-medium">Active</span>
                    </label>
                  </div>
                  <div>
                    <label className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={editingFeed.load_full_text ?? true}
                        onChange={(e) =>
                          setEditingFeed({
                            ...editingFeed,
                            load_full_text: e.target.checked,
                          })
                        }
                        className="w-4 h-4"
                      />
                      <span className="text-sm font-medium">
                        Load full text of short articles
                      </span>
                    </label>
                    <p className="text-xs text-newspaper-600 mt-1">
                      When this source sends only a teaser, Curio reads the
                      article&apos;s page so the AI can judge and summarise it
                    </p>
                  </div>
                  <div className="flex gap-2">
                    <button
                      type="submit"
                      disabled={updateMutation.isPending}
                      className="px-4 py-2 bg-newspaper-900 text-white hover:bg-newspaper-700 transition-colors disabled:opacity-50"
                    >
                      {updateMutation.isPending ? "Saving..." : "Save Changes"}
                    </button>
                    <button
                      type="button"
                      onClick={() => setEditingFeed(null)}
                      className="px-4 py-2 border border-newspaper-300 hover:bg-newspaper-100 transition-colors"
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              </form>
            ) : (
              // Display mode
              <div
                className={`flex justify-between items-center gap-3 p-4 border bg-white ${
                  feed.failing_since ? "border-red-300" : "border-newspaper-300"
                }`}
              >
                <div className="flex-1 min-w-0 break-words">
                  <h4 className="font-semibold">
                    {feed.title || "Untitled Feed"}
                  </h4>
                  {feed.source_type === "news_sitemap" && (
                    <SourceKind kind={feed.source_type} />
                  )}
                  {feed.source_title && (
                    <p className="text-sm text-newspaper-700 italic">
                      Source: {feed.source_title}
                    </p>
                  )}
                  <p
                    className="text-sm text-newspaper-600 truncate"
                    title={feed.url}
                  >
                    {feed.url}
                  </p>
                  <SubscribeSwitch feed={feed} />
                  <FeedHealth feed={feed} />
                  {!feed.is_active && (
                    <span className="inline-block px-2 py-1 text-xs bg-gray-200 text-gray-700 rounded-sm mt-1">
                      Inactive
                    </span>
                  )}
                </div>
                <div className="flex gap-2 shrink-0">
                  <button
                    onClick={() => setEditingFeed(feed)}
                    className="p-2 text-newspaper-600 hover:bg-newspaper-100 rounded-sm transition-colors"
                    title="Edit feed"
                  >
                    <Pencil className="w-4 h-4" />
                  </button>
                  <button
                    onClick={() => handleFetchClick(feed.id)}
                    disabled={fetchingFeeds.has(feed.id)}
                    className="p-2 text-newspaper-600 hover:bg-newspaper-100 rounded-sm transition-colors disabled:opacity-50"
                    title="Fetch this feed"
                  >
                    <RefreshCw
                      className={`w-4 h-4 ${
                        fetchingFeeds.has(feed.id) ? "animate-spin" : ""
                      }`}
                    />
                  </button>
                  <button
                    onClick={() => {
                      if (confirm(`Delete feed "${feed.title || feed.url}"?`)) {
                        deleteMutation.mutate(feed.id);
                      }
                    }}
                    disabled={deleteMutation.isPending}
                    className="p-2 text-red-600 hover:bg-red-50 rounded-sm transition-colors disabled:opacity-50"
                    title="Delete feed"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              </div>
            )}
          </div>
        ))}
        {feeds.length === 0 && (
          <p className="text-center text-newspaper-600 py-8">
            No feeds added yet. Click "Add Feed" to get started!
          </p>
        )}
      </div>
    </div>
  );
}
