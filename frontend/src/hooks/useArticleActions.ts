import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getArticle,
  openArticle,
  updateArticle,
  reprocessArticle,
} from "../services/api";
import { patchArticleInCaches, refreshMenuCounts } from "./articleCache";
import { limitReachedText } from "../utils/aiUsage";
import { isReadingLink, openReading } from "../utils/readingView";

/**
 * Shared hook for common article actions (mark as read, dismiss, reprocess)
 * Used by ArticleCard, ArticleListItem, and ArticleActions components.
 *
 * None of them reloads the open page: they change the article where it is.
 */
export function useArticleActions() {
  const queryClient = useQueryClient();

  // Clicking through to the source: the article is read, and Curio learns
  // which sources the reader prefers. Being on screen is no open.
  const openMutation = useMutation({
    mutationFn: (id: number) => openArticle(id),
    onMutate: (id: number) =>
      patchArticleInCaches(queryClient, id, { is_read: true }),
    onSuccess: () => refreshMenuCounts(queryClient),
  });

  const dismissMutation = useMutation({
    mutationFn: ({ id, dismissed }: { id: number; dismissed: boolean }) =>
      updateArticle(id, { is_dismissed: dismissed }),
    // Dismissing needs the article on screen: it counts as seen, also once
    // it is brought back
    onMutate: ({ id, dismissed }) =>
      patchArticleInCaches(
        queryClient,
        id,
        dismissed ? { is_dismissed: true, is_shown: true } : { is_dismissed: false }
      ),
    onError: (_error, { id, dismissed }) =>
      patchArticleInCaches(queryClient, id, { is_dismissed: !dismissed }),
    onSuccess: () => refreshMenuCounts(queryClient),
  });

  const reprocessMutation = useMutation({
    mutationFn: async (id: number) => {
      const result = await reprocessArticle(id);
      if (result.limit_reached && result.resets_at) {
        alert(limitReachedText(result.resets_at));
      }
      return getArticle(id);
    },
    onSuccess: (article) =>
      patchArticleInCaches(queryClient, article.id, article),
  });

  /** For links that open the source themselves */
  const recordOpen = (id: number) => openMutation.mutate(id);

  /** Open an article: at its source, or in Curio's reading view for a
   * newsletter issue that has no page elsewhere. Both count as opened. */
  const handleClick = (article: { id: number; link: string }) => {
    recordOpen(article.id);
    if (isReadingLink(article.link)) {
      openReading({ kind: "article", id: article.id });
      return;
    }
    window.open(article.link, "_blank");
  };

  /** For links that open the source themselves: a reading-view article
   * opens the dialog instead of following its internal link. */
  const handleLinkClick = (
    e: React.MouseEvent,
    article: { id: number; link: string }
  ) => {
    if (isReadingLink(article.link)) {
      e.preventDefault();
      handleClick(article);
      return;
    }
    recordOpen(article.id);
  };

  const handleDismiss = (
    e: React.MouseEvent,
    article: { id: number; is_dismissed: boolean }
  ) => {
    e.stopPropagation();
    dismissMutation.mutate({ id: article.id, dismissed: !article.is_dismissed });
  };

  const handleReprocess = (
    e: React.MouseEvent,
    articleId: number,
    articleTitle?: string
  ) => {
    e.stopPropagation();
    const message = articleTitle
      ? `Recalculate LLM analysis for "${articleTitle}"?`
      : "Recalculate LLM analysis for this article?";

    if (confirm(message)) {
      reprocessMutation.mutate(articleId);
    }
  };

  return {
    openMutation,
    dismissMutation,
    reprocessMutation,
    handleClick,
    handleLinkClick,
    recordOpen,
    handleDismiss,
    handleReprocess,
  };
}
