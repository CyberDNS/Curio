import { useState } from "react";
import {
  keepPreviousData,
  useQuery,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import {
  getArticles,
  getArticleStateCounts,
  getArticlesBatch,
  reprocessArticle,
  getCategories,
  getFeeds,
  getRelatedArticles,
  downvoteArticle,
  runFullUpdate,
} from "../../services/api";
import { limitReachedText } from "../../utils/aiUsage";
import type { Article, ReaderState } from "../../types";
import {
  PAGE_SIZE,
  articleStats,
  filterArticles,
  type FilterType,
} from "./articleFilters";

const withoutId = (prev: Set<number>, id: number) => {
  const next = new Set(prev);
  next.delete(id);
  return next;
};

/** State, queries and actions of the All Articles page */
export function useAllArticles() {
  const queryClient = useQueryClient();
  // What the reader did with an article; filtered by the server, which only
  // knows the signed-in reader's own state
  const [readerState, setReaderState] = useState<ReaderState | null>(null);
  // How far processing got, among the loaded articles
  const [filter, setFilter] = useState<FilterType>("all");
  const [daysBack, setDaysBack] = useState<number>(30);
  const [selectedCategoryId, setSelectedCategoryId] = useState<number | null>(
    null
  );
  const [selectedFeedId, setSelectedFeedId] = useState<number | null>(null);
  const [page, setPage] = useState(0);
  const [processingArticleIds, setProcessingArticleIds] = useState<Set<number>>(
    new Set()
  );
  const [showRelatedDialog, setShowRelatedDialog] = useState(false);
  const [selectedArticleId, setSelectedArticleId] = useState<number | null>(
    null
  );
  const [showExplanationDialog, setShowExplanationDialog] = useState(false);
  const [explanationArticleId, setExplanationArticleId] = useState<
    number | null
  >(null);
  const [explanationArticleTitle, setExplanationArticleTitle] =
    useState<string>("");

  const [selectedForComparison, setSelectedForComparison] = useState<
    Set<number>
  >(new Set());
  const [showCompareDialog, setShowCompareDialog] = useState(false);

  const scope = () => {
    const params: { days_back: number; category_id?: number; feed_id?: number } =
      { days_back: daysBack };
    if (selectedCategoryId) params.category_id = selectedCategoryId;
    if (selectedFeedId) params.feed_id = selectedFeedId;
    return params;
  };

  const { data: allArticles = [], isLoading } = useQuery({
    queryKey: [
      "articles",
      "all",
      daysBack,
      selectedCategoryId,
      selectedFeedId,
      readerState,
    ],
    queryFn: () =>
      getArticles({
        limit: 5000,
        ...scope(),
        ...(readerState ? { state: readerState } : {}),
      }),
    // The page stays while another filter's list loads
    placeholderData: keepPreviousData,
    refetchInterval: 30000,
  });

  const { data: stateCounts } = useQuery({
    queryKey: [
      "articles",
      "state-counts",
      daysBack,
      selectedCategoryId,
      selectedFeedId,
    ],
    queryFn: () => getArticleStateCounts(scope()),
    refetchInterval: 30000,
  });

  // Fetch full article details (including embeddings) for comparison
  const { data: comparisonArticles = [], isLoading: loadingComparison } =
    useQuery({
      queryKey: ["articles", "batch", Array.from(selectedForComparison)],
      queryFn: () => getArticlesBatch(Array.from(selectedForComparison)),
      enabled: showCompareDialog && selectedForComparison.size > 0,
    });

  const { data: categories = [] } = useQuery({
    queryKey: ["categories"],
    queryFn: getCategories,
  });

  const { data: feeds = [] } = useQuery({
    queryKey: ["feeds"],
    queryFn: getFeeds,
  });

  const { data: relatedArticles = [], isLoading: loadingRelated } = useQuery({
    queryKey: ["relatedArticles", selectedArticleId],
    queryFn: () => getRelatedArticles(selectedArticleId!),
    enabled: showRelatedDialog && selectedArticleId !== null,
  });

  // Map category IDs to category names
  const getCategoryName = (categoryId: number | null) => {
    if (!categoryId) return null;
    const category = categories.find((c) => c.id === categoryId);
    return category?.name || null;
  };

  const reprocessMutation = useMutation({
    mutationFn: (id: number) => reprocessArticle(id),
    onSuccess: (result, articleId) => {
      if (result.limit_reached && result.resets_at) {
        alert(limitReachedText(result.resets_at));
      }
      queryClient.invalidateQueries({ queryKey: ["articles"] });
      setProcessingArticleIds((prev) => withoutId(prev, articleId));
    },
    onError: (_, articleId) => {
      setProcessingArticleIds((prev) => withoutId(prev, articleId));
    },
  });

  const fullUpdateMutation = useMutation({
    mutationFn: runFullUpdate,
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: ["articles"] });
      queryClient.invalidateQueries({ queryKey: ["newspaper"] });
      queryClient.invalidateQueries({ queryKey: ["newspapers"] });

      alert(
        "Full update started in the background.\n\n" +
          (result.limit_reached && result.resets_at
            ? limitReachedText(result.resets_at)
            : "This may take a few minutes. Refresh the page to see new articles.")
      );
    },
    onError: (error) => {
      alert(
        `Update failed: ${
          error instanceof Error ? error.message : "Unknown error"
        }`
      );
    },
  });

  const downvoteMutation = useMutation({
    mutationFn: (articleId: number) => downvoteArticle(articleId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["articles"] });
    },
  });

  const handleReprocess = (articleId: number, title: string) => {
    if (confirm(`Recalculate LLM analysis for "${title}"?`)) {
      setProcessingArticleIds((prev) => new Set(prev).add(articleId));
      reprocessMutation.mutate(articleId);
    }
  };

  const handleDownvote = (
    articleId: number,
    isDownvoted: boolean,
    title: string
  ) => {
    if (
      confirm(
        isDownvoted
          ? `Remove downvote from "${title}"?`
          : `Downvote "${title}"? Future similar articles will be scored lower.`
      )
    ) {
      downvoteMutation.mutate(articleId);
    }
  };

  const handleExplain = (articleId: number, articleTitle: string) => {
    setExplanationArticleId(articleId);
    setExplanationArticleTitle(articleTitle);
    setShowExplanationDialog(true);
  };

  const closeExplanation = () => {
    setShowExplanationDialog(false);
    setExplanationArticleId(null);
    setExplanationArticleTitle("");
  };

  const showRelated = (articleId: number) => {
    setSelectedArticleId(articleId);
    setShowRelatedDialog(true);
  };

  const closeRelated = () => {
    setShowRelatedDialog(false);
    setSelectedArticleId(null);
  };

  const toggleArticleSelection = (articleId: number) => {
    setSelectedForComparison((prev) => {
      const next = new Set(prev);
      if (next.has(articleId)) {
        next.delete(articleId);
      } else {
        next.add(articleId);
      }
      return next;
    });
  };

  const selectArticles = (articles: Article[]) => {
    setSelectedForComparison(new Set(articles.map((a) => a.id)));
  };

  const clearSelection = () => {
    setSelectedForComparison(new Set());
  };

  const openCompare = () => {
    if (selectedForComparison.size >= 2) {
      setShowCompareDialog(true);
    }
  };

  const closeCompare = () => setShowCompareDialog(false);

  // Every filter change starts again at the first page
  const changeReaderState = (value: ReaderState | null) => {
    setReaderState(value);
    setPage(0);
  };
  const changeFilter = (value: FilterType) => {
    setFilter(value);
    setPage(0);
  };
  const changeDaysBack = (value: number) => {
    setDaysBack(value);
    setPage(0);
  };
  const changeCategory = (value: number | null) => {
    setSelectedCategoryId(value);
    setPage(0);
  };
  const changeFeed = (value: number | null) => {
    setSelectedFeedId(value);
    setPage(0);
  };

  const filteredArticles = filterArticles(allArticles, filter);
  const totalPages = Math.ceil(filteredArticles.length / PAGE_SIZE);
  const paginatedArticles = filteredArticles.slice(
    page * PAGE_SIZE,
    (page + 1) * PAGE_SIZE
  );
  const stats = articleStats(allArticles);

  return {
    isLoading,
    allArticles,
    filteredArticles,
    paginatedArticles,
    stats,
    categories,
    feeds,
    getCategoryName,

    readerState,
    changeReaderState,
    stateCounts,
    filter,
    changeFilter,
    daysBack,
    changeDaysBack,
    selectedCategoryId,
    changeCategory,
    selectedFeedId,
    changeFeed,

    page,
    totalPages,
    setPage,

    processingArticleIds,
    handleReprocess,
    downvotePending: downvoteMutation.isPending,
    handleDownvote,
    handleExplain,
    fullUpdatePending: fullUpdateMutation.isPending,
    runFullUpdate: () => fullUpdateMutation.mutate(),

    selectedForComparison,
    toggleArticleSelection,
    selectArticles,
    clearSelection,
    openCompare,
    closeCompare,
    showCompareDialog,
    comparisonArticles,
    loadingComparison,

    showRelatedDialog,
    selectedArticleId,
    relatedArticles,
    loadingRelated,
    showRelated,
    closeRelated,

    showExplanationDialog,
    explanationArticleId,
    explanationArticleTitle,
    closeExplanation,
  };
}

export type AllArticlesState = ReturnType<typeof useAllArticles>;
