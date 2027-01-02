import { useCallback, useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { format } from "date-fns";
import { Link } from "react-router";
import { Loader2, AlertCircle, ArrowUp } from "lucide-react";
import {
  getNewspaperByDate,
  getTodayNewspaper,
  getNewspaperArticles,
  getArticles,
  getFeeds,
  getUnreadCounts,
} from "../../services/api";
import { savedStateKey } from "./savedState";
import { MENU_COUNTS_KEY, refreshMenuCounts } from "../../hooks/articleCache";
import { useNewspaper } from "../../contexts/NewspaperContext";
import { ArticleLayoutView } from "./index";
import type { ViewMode } from "./useViewMode";
import type { Article, Newspaper } from "../../types";
import {
  ServiceNotices,
  ReaderHints,
  countNotices,
  useAppStatus,
} from "./StatusNotices";

/** Fewer articles than this count as a thin newspaper */
const THIN_NEWSPAPER = 5;

/** A tab hidden at least this long counts as the reader coming back */
export const RETURN_AFTER_HIDDEN_MS = 10 * 60 * 1000;

/** How often the open front page asks whether a newer edition exists */
export const NEWER_EDITION_CHECK_MS = 60 * 1000;

/** How often a page without its edition or without articles asks again */
export const ASK_AGAIN_MS = 15 * 1000;

/** The server has no edition for that date: nothing to ask again */
function isMissing(error: unknown): boolean {
  return (error as { response?: { status?: number } })?.response?.status === 404;
}

// A failed request is tried again a few times at once (1 s, 2 s, 4 s), then
// every ASK_AGAIN_MS until it succeeds. The requests go out even when the
// browser believes it is offline: it is sometimes wrong, and a request held
// back that way would never be sent.
const askUntilAnswered = {
  retry: (failures: number, error: unknown) => failures < 3 && !isMissing(error),
  networkMode: "always" as const,
};

// Dismissing takes an article off the front page: a section keeps it, so its
// cards have no Dismiss
const SECTION_CONFIG = { showActions: { dismiss: false } };

interface NewspaperViewProps {
  /** Category slug for filtering, or null for "today" (all categories) */
  categorySlug?: string | null;
  /** Optional fallback when no newspaper exists (only for today/homepage) */
  showFallback?: boolean;
  /** View mode (grid/list) - controlled externally */
  viewMode?: ViewMode;
}

export default function NewspaperView({
  categorySlug = null,
  showFallback = false,
  viewMode = "grid",
}: NewspaperViewProps) {
  const { selectedDate, followsToday, catchUpWithToday } = useNewspaper();
  const status = useAppStatus();
  const queryClient = useQueryClient();
  const dateKey = format(selectedDate, "yyyy-MM-dd");
  // Today stays Today past midnight until the reader comes back: a re-render
  // never swaps the page for the stored edition of that date
  const isToday = followsToday;
  const isFrontPage = isToday && !categorySlug;

  // Today's edition is put together again whenever a page with it opens
  // (Curio opened, reloaded, or navigated back to), and then holds still
  // while the reader looks at it: it is kept for good while the page is
  // open (no timed reload, no reload on focus or reconnect). Every visit has
  // its own cache entry, so the next one never starts from an old page.
  const [visit] = useState(() => Date.now());
  const holdStill = isToday
    ? { staleTime: Infinity, gcTime: 0, refetchOnReconnect: false }
    : {};

  const section = categorySlug || "today";
  // A rebuilt edition keeps its id, so its time tells the versions apart
  const articlesKey = (paper?: Newspaper) => [
    "newspaper",
    "articles",
    paper?.id,
    section,
    paper?.updated_at,
  ];
  /** The saved state comes with the articles: no card asks on its own */
  const rememberSavedState = useCallback(
    (list: Article[]) => {
      for (const article of list) {
        if (article.is_saved === undefined) continue;
        queryClient.setQueryData(savedStateKey(article.id), {
          is_saved: article.is_saved,
          saved_article_id: article.saved_article_id ?? null,
        });
      }
    },
    [queryClient]
  );

  const {
    data: newspaper,
    error: newspaperError,
    isLoading: isLoadingNewspaper,
    refetch: rebuildNewspaper,
  } = useQuery({
    queryKey: isToday ? ["newspaper", dateKey, visit] : ["newspaper", dateKey],
    queryFn: async () => {
      if (!isToday) return getNewspaperByDate(dateKey);
      // Today's edition comes with this page's articles in one request, so
      // the first article shows without a second round trip
      const paper = await getTodayNewspaper(true, section);
      if (Array.isArray(paper.articles)) {
        rememberSavedState(paper.articles);
        queryClient.setQueryData(articlesKey(paper), paper.articles);
      }
      return paper;
    },
    ...askUntilAnswered,
    // Only while the page has no edition: one that came holds still
    refetchInterval: (query) =>
      query.state.data || isMissing(query.state.error) ? false : ASK_AGAIN_MS,
    ...holdStill,
  });

  // Get articles for the newspaper (filtered by section if categorySlug
  // provided); for today's edition they usually came with it already
  const {
    data: articleList,
    isError: articlesFailed,
    isLoading: isLoadingArticles,
  } = useQuery({
    queryKey: articlesKey(newspaper),
    queryFn: async () => {
      const list = await getNewspaperArticles(newspaper!.id, section);
      rememberSavedState(list);
      return list;
    },
    enabled: !!newspaper,
    ...askUntilAnswered,
    ...holdStill,
    // A page that got no articles asks again, also when it is opened again
    // with the empty list still cached; one with articles holds still
    refetchInterval: (query) =>
      query.state.data?.length ? false : ASK_AGAIN_MS,
    refetchOnMount: (query) => (query.state.data?.length ? true : "always"),
  });
  const articles = articleList ?? [];

  /** Puts the page together again, as if the reader came back */
  const comeBack = useCallback(() => {
    rebuildNewspaper();
    window.scrollTo?.({ top: 0 });
  }, [rebuildNewspaper]);

  /** Shows the newer edition; after midnight that is the new day's one */
  const showNewer = useCallback(() => {
    // A new date has its own cache entry, which is built fresh anyway
    if (catchUpWithToday()) window.scrollTo?.({ top: 0 });
    else comeBack();
  }, [catchUpWithToday, comeBack]);

  // Coming back to a tab that was hidden for a while counts as a return
  useEffect(() => {
    if (!isToday) return;
    let hiddenAt: number | null = null;
    const onVisibilityChange = () => {
      if (document.visibilityState === "hidden") {
        hiddenAt = Date.now();
      } else if (hiddenAt !== null) {
        if (Date.now() - hiddenAt >= RETURN_AFTER_HIDDEN_MS) comeBack();
        hiddenAt = null;
      }
    };
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () =>
      document.removeEventListener("visibilitychange", onVisibilityChange);
  }, [isToday, comeBack]);

  // The page was put together again: the menu's counts follow it
  useEffect(() => {
    if (isToday && newspaper) refreshMenuCounts(queryClient);
  }, [isToday, newspaper, queryClient]);

  // Whether a newer edition has articles this page does not show. It reads
  // the stored edition (article ids only), never the article list.
  const { data: latestEdition } = useQuery({
    queryKey: ["front-page-check", newspaper?.id, newspaper?.updated_at],
    queryFn: () => getTodayNewspaper(),
    enabled: isToday && !!newspaper,
    refetchInterval: NEWER_EDITION_CHECK_MS,
    staleTime: NEWER_EDITION_CHECK_MS,
    gcTime: 0,
    retry: false,
  });
  const sectionIds = (paper: typeof newspaper) =>
    (categorySlug
      ? paper?.structure.categories?.[categorySlug]
      : paper?.structure.today) ?? [];
  const onPage = new Set(sectionIds(newspaper));
  const hasMoreInEdition =
    isToday &&
    !!latestEdition &&
    sectionIds(latestEdition).some((id) => !onPage.has(id));

  // A section also gets stories that only left Today, so it offers the newer
  // edition only when the menu counts stories not yet seen that this page
  // does not show
  const { data: menuCounts } = useQuery({
    queryKey: MENU_COUNTS_KEY,
    queryFn: () => getUnreadCounts(),
    enabled: hasMoreInEdition && !!categorySlug,
  });
  const newOnPage = articles.filter(
    (a) => !a.is_shown && !a.is_read && !a.is_dismissed
  ).length;
  const hasNewerEdition =
    hasMoreInEdition &&
    (!categorySlug || (menuCounts?.[categorySlug] ?? 0) > newOnPage);

  // Fallback: fetch all articles if no newspaper exists (homepage only)
  const { data: fallbackArticles = [] } = useQuery({
    queryKey: ["articles", "all", 100],
    queryFn: () => getArticles({ limit: 100 }),
    enabled: showFallback && !newspaper && !isLoadingNewspaper,
  });

  // An empty front page of a reader with sources means they are up to date;
  // without sources they still have to add some
  const frontPageEmpty =
    isFrontPage && !!newspaper && !isLoadingArticles && articles.length === 0;
  const { data: feeds, isFetched: feedsChecked } = useQuery({
    queryKey: ["feeds"],
    queryFn: getFeeds,
    enabled: frontPageEmpty,
    retry: false,
  });
  // New sources are fetched and rated right after they were added
  const fetchingServer = isFrontPage && !!status?.fetching_new_sources;
  // When the server is done, the empty page has not asked for the new edition
  // yet: it keeps saying so until that answer is in, so "up to date" never
  // shows for an edition the page has not seen
  const [wasFetching, setWasFetching] = useState(false);
  const [settling, setSettling] = useState(false);
  if (fetchingServer !== wasFetching) {
    setWasFetching(fetchingServer);
    if (wasFetching && isFrontPage && articles.length === 0) setSettling(true);
  }
  useEffect(() => {
    if (!settling) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const ask = async () => {
      const result = await rebuildNewspaper();
      if (cancelled) return;
      if (result.isSuccess) setSettling(false);
      else timer = setTimeout(ask, ASK_AGAIN_MS);
    };
    ask();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [settling, rebuildNewspaper]);
  const fetchingNew = fetchingServer || (isFrontPage && settling);
  const upToDate = frontPageEmpty && !fetchingNew && (feeds?.length ?? 0) > 0;

  const displayArticles =
    articles.length > 0 ? articles : showFallback ? fallbackArticles : [];
  // While a failed request is asked again the page keeps loading: an edition
  // or section that did not arrive is not an empty one
  const editionFailed =
    !newspaper && !!newspaperError && !isMissing(newspaperError);
  const articlesMissing = !!newspaper && articlesFailed && !articleList;
  const isLoading =
    isLoadingNewspaper || isLoadingArticles || editionFailed || articlesMissing;
  const showingFallback =
    showFallback && !newspaper && fallbackArticles.length > 0;

  if (isLoading) {
    return (
      <div className="flex justify-center items-center py-20">
        <Loader2 className="w-8 h-8 animate-spin text-newspaper-600" />
      </div>
    );
  }

  const isEmpty = displayArticles.length === 0;
  const isThin = displayArticles.length < THIN_NEWSPAPER;
  const noticeCount = status ? countNotices(status) : 0;
  // Waiting articles and failing feeds only matter when they explain a thin paper
  const hasReaderHints =
    !!status && (status.waiting_articles > 0 || status.failing_feeds > 0);

  return (
    <>
      {/* Problems of the shared services, always at the top */}
      {status && (
        <div className="mb-6 space-y-2 empty:hidden">
          <ServiceNotices status={status} />
          {isThin && !isEmpty && <ReaderHints status={status} />}
        </div>
      )}

      {/* Fallback warning (homepage only) */}
      {showingFallback && (
        <div className="mb-6 p-4 bg-yellow-50 border border-yellow-200 rounded-lg flex items-start gap-3">
          <AlertCircle className="w-5 h-5 text-yellow-600 shrink-0 mt-0.5" />
          <div className="text-sm text-yellow-800">
            <p className="font-semibold mb-1">No newspaper edition yet</p>
            <p>
              The newspaper for this date is being generated. Articles are
              processed and curated automatically every hour.
            </p>
          </div>
        </div>
      )}

      {/* No newspaper warning (category pages) */}
      {!showingFallback && !newspaper && (
        <div className="mb-6 p-4 bg-yellow-50 border border-yellow-200 rounded-lg flex items-start gap-3">
          <AlertCircle className="w-5 h-5 text-yellow-600 shrink-0 mt-0.5" />
          <div className="text-sm text-yellow-800">
            <p className="font-semibold mb-1">No newspaper edition yet</p>
            <p>
              {categorySlug
                ? "Today's newspaper is being generated. Category sections will appear once the newspaper is ready."
                : "The newspaper for this date is being generated. Articles are processed and curated automatically every hour."}
            </p>
          </div>
        </div>
      )}

      {/* A calm hint; it floats over the page, so nothing in it moves */}
      {hasNewerEdition && (
        <div className="fixed bottom-6 inset-x-0 z-30 flex justify-center pointer-events-none">
          <button
            type="button"
            onClick={showNewer}
            className="pointer-events-auto inline-flex items-center gap-2 px-4 py-2 rounded-full border border-newspaper-300 bg-white/95 shadow-md text-sm font-serif text-newspaper-800 hover:bg-newspaper-50"
          >
            New articles
            <span className="inline-flex items-center gap-1 font-semibold text-newspaper-900">
              <ArrowUp className="w-3 h-3" />
              Show
            </span>
          </button>
        </div>
      )}

      {/* View toggle and articles */}
      {displayArticles.length > 0 && (
        <ArticleLayoutView
          articles={displayArticles}
          viewMode={viewMode}
          config={categorySlug ? SECTION_CONFIG : undefined}
        />
      )}

      {/* New articles are on their way: on an empty page in its place, on a
          thin one below its stories, so nothing the reader looks at moves */}
      {fetchingNew && isThin && (
        <div className={`text-center ${isEmpty ? "py-12" : "pt-10 pb-4"}`}>
          <p
            className={`font-serif text-newspaper-600 ${isEmpty ? "text-xl" : "text-base"}`}
            role="status"
          >
            New articles are being fetched and rated.
          </p>
          <p className="text-sm text-newspaper-500 mt-2">
            They appear here in a few minutes.
          </p>
        </div>
      )}

      {/* Nothing left to see: a calm line, not an error */}
      {isEmpty && upToDate && (
        <div className="text-center py-12">
          <p className="text-xl font-serif text-newspaper-600">
            You&rsquo;re up to date.
          </p>
          <p className="text-sm text-newspaper-500 mt-2">
            New stories appear here as they come in.
          </p>
        </div>
      )}

      {/* No articles message - Newspaper-style centered text */}
      {isEmpty &&
        !upToDate &&
        !fetchingNew &&
        (!frontPageEmpty || feedsChecked) &&
        (newspaper || showingFallback) && (
        <div className="text-center py-12">
          <p className="text-xl font-serif text-newspaper-600">
            {categorySlug
              ? "No articles in this section."
              : "No articles available yet."}
          </p>
          {noticeCount === 0 && (
            <p className="text-sm text-newspaper-500 mt-2">
              {categorySlug ? (
                "The AI editor hasn't curated any articles for this section in today's edition yet."
              ) : (
                <>
                  Add a news site in{" "}
                  <Link
                    to="/settings"
                    className="underline underline-offset-2 hover:text-newspaper-900"
                  >
                    Settings &gt; Feeds
                  </Link>{" "}
                  to get started.
                </>
              )}
            </p>
          )}
        </div>
      )}
      {isEmpty && hasReaderHints && (
        <div className="max-w-2xl mx-auto space-y-2 text-left">
          <ReaderHints status={status} />
        </div>
      )}
    </>
  );
}
