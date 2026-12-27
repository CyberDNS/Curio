import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getArticle, updateArticle, reprocessArticle } from "../services/api";
import { patchArticleInCaches } from "./articleCache";

/**
 * Shared hook for common article actions (mark as read, dismiss, reprocess)
 * Used by ArticleCard, ArticleListItem, and ArticleActions components.
 *
 * None of them reloads the open page: they change the article where it is.
 */
export function useArticleActions() {
  const queryClient = useQueryClient();

  const markReadMutation = useMutation({
    mutationFn: (id: number) => updateArticle(id, { is_read: true }),
    onMutate: (id: number) =>
      patchArticleInCaches(queryClient, id, { is_read: true }),
  });

  const dismissMutation = useMutation({
    mutationFn: ({ id, dismissed }: { id: number; dismissed: boolean }) =>
      updateArticle(id, { is_dismissed: dismissed }),
    onMutate: ({ id, dismissed }) =>
      patchArticleInCaches(queryClient, id, { is_dismissed: dismissed }),
    onError: (_error, { id, dismissed }) =>
      patchArticleInCaches(queryClient, id, { is_dismissed: !dismissed }),
  });

  const reprocessMutation = useMutation({
    mutationFn: async (id: number) => {
      await reprocessArticle(id);
      return getArticle(id);
    },
    onSuccess: (article) =>
      patchArticleInCaches(queryClient, article.id, article),
  });

  const handleClick = (article: {
    id: number;
    is_read: boolean;
    link: string;
  }) => {
    if (!article.is_read) {
      markReadMutation.mutate(article.id);
    }
    window.open(article.link, "_blank");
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
    markReadMutation,
    dismissMutation,
    reprocessMutation,
    handleClick,
    handleDismiss,
    handleReprocess,
  };
}
