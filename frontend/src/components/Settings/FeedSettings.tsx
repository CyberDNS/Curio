import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getFeeds,
  updateFeed,
  deleteFeed,
  fetchFeeds,
  rediscoverFeed,
  acceptFeedSuggestion,
  getStatus,
  exportFeedList,
  getFeedListSummary,
} from "../../services/api";
import AddSourceForm, { SourceKind } from "./AddSourceForm";
import FeedListImport from "./FeedListImport";
import { leftOutSentence, saveFile, serverMessage } from "../../utils/feedList";
import NewsletterSettings from "./NewsletterSettings";
import {
  SearchServiceNote,
  TopicFields,
  topicSummary,
  useTopicOptions,
} from "./TopicForm";
import {
  Plus,
  Trash2,
  Loader2,
  RefreshCw,
  Pencil,
  AlertTriangle,
  Search,
  Upload,
  Download,
} from "lucide-react";
import type { Feed, FetchFeedsResult } from "../../types";
import { durationSince, parseServerDate } from "../../utils/serverTime";

/** How often the list asks again while new sources are being fetched */
const FETCHING_CHECK_MS = 10 * 1000;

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
  const topic = feed.source_type === "topic";
  const personal = !!feed.is_personal;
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
            {topic
              ? "Curio tries again at the next update. Check the search words, or delete the topic."
              : personal
                ? "Your personal address may have expired. Get a new one from the site and renew it under What Curio learned › Subscriptions."
                : "Check the feed URL, or delete the feed if the site no longer offers it."}
          </p>
          {!topic && !personal && <FeedRepair feed={feed} />}
        </div>
      </div>
    );
  }
  if (topic) return <TopicHealth feed={feed} />;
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

/** "at the next update, around 14:00" */
function nextSearch(feed: Feed): string {
  if (!feed.next_search_at) return "at the next update";
  const at = parseServerDate(feed.next_search_at).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
  return `at the next update, around ${at}`;
}

/** Why a topic that is not failing has no articles yet, or when it was last searched */
function TopicHealth({ feed }: { feed: Feed }) {
  const lastSearched = feed.last_fetched
    ? `Last searched ${durationSince(feed.last_fetched)} ago.`
    : "Not searched successfully yet.";
  if (feed.search_busy) {
    return (
      <p
        className="mt-1 text-xs text-amber-800"
        role="status"
        title={
          feed.last_error_at
            ? parseServerDate(feed.last_error_at).toLocaleString()
            : undefined
        }
      >
        The search service is busy and asks to search less often. Curio searches again{" "}
        {nextSearch(feed)}. {lastSearched}
      </p>
    );
  }
  if (!feed.last_fetched && feed.fetching_now) {
    return (
      <p className="mt-1 text-xs text-newspaper-600" role="status">
        Being searched now.
      </p>
    );
  }
  if (!feed.last_fetched) {
    return (
      <p className="mt-1 text-xs text-newspaper-600" role="status">
        Not searched yet: Curio searches this topic {nextSearch(feed)}.
      </p>
    );
  }
  return (
    <p
      className="text-xs text-newspaper-500 mt-1"
      title={parseServerDate(feed.last_fetched).toLocaleString()}
    >
      {lastSearched}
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
  // Same query as the notices: whether the server reads a newsletter mailbox
  const { data: status } = useQuery({
    queryKey: ["status"],
    queryFn: getStatus,
    retry: false,
  });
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
    // New sources being fetched get their name and state when it is done
    refetchInterval: (query) =>
      query.state.data?.some((f) => f.fetching_now) ? FETCHING_CHECK_MS : false,
  });
  const { data: topicOptions } = useTopicOptions();
  // A feed list (OPML file) the reader chose to import
  const [importFile, setImportFile] = useState<File | null>(null);
  const { data: feedListSummary } = useQuery({
    // Under "feeds": refreshed whenever the sources change
    queryKey: ["feeds", "opml-summary"],
    queryFn: getFeedListSummary,
    retry: false,
  });
  const exportMutation = useMutation({
    mutationFn: exportFeedList,
    onSuccess: (blob) => saveFile(blob, "curio-feeds.opml"),
  });
  const leftOut = feedListSummary ? leftOutSentence(feedListSummary) : null;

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
      const where =
        editingFeed.source_type === "topic"
          ? {
              topic_words: editingFeed.topic_words,
              topic_language: editingFeed.topic_language ?? null,
              topic_region: editingFeed.topic_region ?? null,
              topic_site: editingFeed.topic_site ?? null,
            }
          : editingFeed.is_personal
            ? {} // Renewed under Subscriptions; the shortened form is no address
            : { url: editingFeed.url };
      updateMutation.mutate({
        id: editingFeed.id,
        data: {
          ...where,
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
      <div className="flex flex-wrap items-center gap-3">
        <button
          onClick={() => setShowForm(!showForm)}
          className="flex items-center gap-2 px-4 py-2 bg-newspaper-900 text-white hover:bg-newspaper-700 transition-colors"
        >
          <Plus className="w-4 h-4" />
          Add Source
        </button>
        <label className="flex items-center gap-2 px-4 py-2 border border-newspaper-300 hover:bg-newspaper-100 transition-colors cursor-pointer focus-within:outline-2 focus-within:outline-newspaper-900">
          <Upload className="w-4 h-4" />
          Import feed list
          <input
            type="file"
            accept=".opml,.xml,text/x-opml,application/xml,text/xml"
            className="sr-only"
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (file) {
                setShowForm(false);
                setImportFile(file);
              }
            }}
          />
        </label>
        <button
          type="button"
          onClick={() => exportMutation.mutate()}
          disabled={exportMutation.isPending || feedListSummary?.exported === 0}
          className="flex items-center gap-2 px-4 py-2 border border-newspaper-300 hover:bg-newspaper-100 transition-colors disabled:opacity-50"
        >
          {exportMutation.isPending ? (
            <Loader2 className="w-4 h-4 animate-spin" />
          ) : (
            <Download className="w-4 h-4" />
          )}
          Export feed list
        </button>
      </div>
      {(leftOut || exportMutation.isError) && (
        <div className="-mt-3 space-y-1">
          {leftOut && <p className="text-xs text-newspaper-600">{leftOut}</p>}
          {exportMutation.isError && (
            <p className="text-sm text-red-800" role="alert">
              {serverMessage(
                exportMutation.error,
                "The export failed. Try again."
              )}
            </p>
          )}
        </div>
      )}

      {showForm && <AddSourceForm onClose={() => setShowForm(false)} />}
      {importFile && (
        <FeedListImport
          key={`${importFile.name}-${importFile.lastModified}-${importFile.size}`}
          file={importFile}
          onClose={() => setImportFile(null)}
        />
      )}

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

      <div className="space-y-2">
        {feeds.map((feed) => (
          <div key={feed.id}>
            {editingFeed?.id === feed.id ? (
              // Edit form
              <form
                onSubmit={handleUpdate}
                className="border border-newspaper-300 p-4 bg-newspaper-50"
              >
                <h3 className="font-semibold mb-4">
                  {editingFeed.source_type === "topic"
                    ? "Edit Topic"
                    : "Edit Feed"}
                </h3>
                <div className="space-y-4">
                  {editingFeed.source_type === "topic" ? (
                    <>
                      <TopicFields
                        value={{
                          words: editingFeed.topic_words ?? "",
                          language: editingFeed.topic_language,
                          region: editingFeed.topic_region,
                          site: editingFeed.topic_site,
                        }}
                        onChange={(topic) =>
                          setEditingFeed({
                            ...editingFeed,
                            topic_words: topic.words,
                            topic_language: topic.language,
                            topic_region: topic.region,
                            topic_site: topic.site,
                          })
                        }
                        options={topicOptions}
                      />
                      <SearchServiceNote options={topicOptions} />
                    </>
                  ) : editingFeed.is_personal ? (
                    <p className="text-sm text-newspaper-600">
                      {editingFeed.url}. Your personal address is kept
                      secret; renew it under What Curio learned ›
                      Subscriptions.
                    </p>
                  ) : (
                    <div>
                      <label className="block text-sm font-medium mb-1">
                        Feed URL *
                      </label>
                      <input
                        type="url"
                        value={editingFeed.url}
                        onChange={(e) =>
                          setEditingFeed({
                            ...editingFeed,
                            url: e.target.value,
                          })
                        }
                        className="w-full px-3 py-2 border border-newspaper-300 focus:outline-hidden focus:border-newspaper-900"
                        required
                      />
                    </div>
                  )}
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
                      {editingFeed.source_type === "topic"
                        ? "Its articles show their publisher's name instead"
                        : "Display name for this source (shown in newspaper)"}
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
                    {feed.title || feed.source_title || "Untitled Feed"}
                  </h4>
                  {(feed.source_type === "news_sitemap" ||
                    feed.source_type === "topic") && (
                    <SourceKind kind={feed.source_type} />
                  )}
                  {feed.source_title && (
                    <p className="text-sm text-newspaper-700 italic">
                      Source: {feed.source_title}
                    </p>
                  )}
                  {feed.source_type === "topic" ? (
                    <p className="text-sm text-newspaper-600 break-words">
                      {topicSummary(feed, topicOptions)}
                    </p>
                  ) : (
                    <p
                      className="text-sm text-newspaper-600 truncate"
                      title={feed.url}
                    >
                      {feed.url}
                    </p>
                  )}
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
            No feeds added yet. Click "Add Source" to get started!
          </p>
        )}
      </div>

      {status?.newsletters && <NewsletterSettings />}
    </div>
  );
}
