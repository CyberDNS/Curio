import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bookmark, Loader2 } from "lucide-react";
import { checkArticleSaved, unsaveArticle } from "../../services/api";
import { savedStateKey } from "./savedState";
import SaveArticleDialog from "./SaveArticleDialog";
import type { Article } from "../../types";

interface BookmarkButtonProps {
  article: Article;
  className?: string;
  showLabel?: boolean;
}

export default function BookmarkButton({
  article,
  className = "",
  showLabel = false,
}: BookmarkButtonProps) {
  const [showSaveDialog, setShowSaveDialog] = useState(false);
  const queryClient = useQueryClient();

  // Whether the article is saved. The newspaper pages send it with the
  // articles, so the card only asks again after saving or unsaving it.
  const sentWithArticle = article.is_saved !== undefined;
  const { data: savedStatus } = useQuery({
    queryKey: savedStateKey(article.id),
    queryFn: () => checkArticleSaved(article.id),
    initialData: sentWithArticle
      ? {
          is_saved: !!article.is_saved,
          saved_article_id: article.saved_article_id ?? null,
        }
      : undefined,
    staleTime: sentWithArticle ? Infinity : 0,
  });

  const isSaved = savedStatus?.is_saved || false;
  const savedArticleId = savedStatus?.saved_article_id;

  // Unsave mutation
  const unsaveMutation = useMutation({
    mutationFn: () => unsaveArticle(savedArticleId!),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: savedStateKey(article.id) });
      queryClient.invalidateQueries({ queryKey: ["savedArticles"] });
    },
  });

  const handleClick = (e: React.MouseEvent) => {
    e.stopPropagation();

    if (isSaved) {
      // Unsave
      if (confirm("Remove this article from saved articles?")) {
        unsaveMutation.mutate();
      }
    } else {
      // Show save dialog
      setShowSaveDialog(true);
    }
  };

  const isLoading = unsaveMutation.isPending;

  return (
    <>
      <button
        onClick={handleClick}
        disabled={isLoading}
        className={`inline-flex items-center gap-1 text-xs font-semibold transition-colors ${
          isSaved
            ? "text-blue-600 hover:text-blue-800"
            : "text-gray-600 hover:text-gray-800"
        } ${className}`}
        title={isSaved ? "Remove from saved" : "Save article"}
      >
        {isLoading ? (
          <Loader2 className="w-4 h-4 animate-spin" />
        ) : (
          <Bookmark
            className="w-4 h-4"
            fill={isSaved ? "currentColor" : "none"}
          />
        )}
        {showLabel && (isSaved ? "Saved" : "Save")}
      </button>

      {showSaveDialog && (
        <SaveArticleDialog
          articleId={article.id}
          articleTitle={article.llm_title || article.title}
          onClose={() => setShowSaveDialog(false)}
          onSuccess={() => {
            queryClient.invalidateQueries({
              queryKey: savedStateKey(article.id),
            });
          }}
        />
      )}
    </>
  );
}
