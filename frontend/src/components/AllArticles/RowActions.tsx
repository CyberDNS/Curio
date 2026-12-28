import { Copy, ExternalLink, RefreshCw, ThumbsDown } from "lucide-react";
import type { Article } from "../../types";
import { useArticleActions } from "../../hooks/useArticleActions";
import { displayTitle, type ArticleRowsProps } from "./rowProps";

type RowActionsProps = Pick<
  ArticleRowsProps,
  "processingIds" | "downvotePending" | "onDownvote" | "onReprocess" | "onRelated"
> & {
  article: Article;
  /** "table": icon buttons of the desktop table; "card": labelled buttons of the mobile list */
  variant: "table" | "card";
};

/** View, downvote, related and reprocess of one article */
export default function RowActions({
  article,
  variant,
  processingIds,
  downvotePending,
  onDownvote,
  onReprocess,
  onRelated,
}: RowActionsProps) {
  const isTable = variant === "table";
  const { handleLinkClick } = useArticleActions();
  const isDownvoted = article.user_vote === -1;
  const isProcessing = processingIds.has(article.id);
  const iconSize = isTable ? "w-4 h-4" : "w-3 h-3";

  return (
    <div
      className={
        isTable
          ? "flex items-center gap-2"
          : "flex items-center gap-3 pt-2 border-t border-newspaper-200"
      }
    >
      <a
        href={article.link}
        target="_blank"
        rel="noopener noreferrer"
        onClick={(e) => handleLinkClick(e, article)}
        className="inline-flex items-center gap-1 text-xs text-newspaper-700 hover:text-newspaper-900"
      >
        <ExternalLink className="w-3 h-3" />
        {isTable ? "View" : "View Article"}
      </a>
      <button
        onClick={() =>
          onDownvote(article.id, isDownvoted, displayTitle(article))
        }
        disabled={downvotePending}
        className={
          isTable
            ? `p-2 rounded-sm transition-colors disabled:opacity-50 ${
                isDownvoted
                  ? "text-red-600 hover:bg-red-50"
                  : "text-gray-600 hover:bg-gray-100"
              }`
            : `inline-flex items-center gap-1 text-xs disabled:opacity-50 ${
                isDownvoted
                  ? "text-red-600 hover:text-red-800"
                  : "text-gray-600 hover:text-gray-800"
              }`
        }
        title={
          isDownvoted
            ? "Remove downvote"
            : isTable
            ? "Downvote (less like this)"
            : "Downvote"
        }
      >
        <ThumbsDown
          className={`${iconSize} ${isDownvoted ? "fill-current" : ""}`}
        />
        {!isTable && (isDownvoted ? "Downvoted" : "Downvote")}
      </button>
      {article.is_duplicate && (
        <button
          onClick={() => onRelated(article.id)}
          className={
            isTable
              ? "p-2 text-purple-600 hover:bg-purple-50 rounded-sm transition-colors"
              : "inline-flex items-center gap-1 text-xs text-purple-700 hover:text-purple-900"
          }
          title="View related articles"
        >
          <Copy className={iconSize} />
          {!isTable && "Related"}
        </button>
      )}
      <button
        onClick={() => onReprocess(article.id, displayTitle(article))}
        disabled={isProcessing}
        className={
          isTable
            ? "p-2 text-newspaper-600 hover:bg-newspaper-100 rounded-sm transition-colors disabled:opacity-50"
            : "inline-flex items-center gap-1 text-xs text-newspaper-600 hover:text-newspaper-900 disabled:opacity-50"
        }
        title="Recalculate LLM analysis"
      >
        <RefreshCw
          className={`${iconSize} ${isProcessing ? "animate-spin" : ""}`}
        />
        {!isTable && "Reprocess"}
      </button>
    </div>
  );
}
