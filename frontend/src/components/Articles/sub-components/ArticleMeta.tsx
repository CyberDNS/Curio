import { useState } from "react";
import { BookmarkCheck } from "lucide-react";
import type { Article } from "../../../types";
import PaywallMark from "./PaywallMark";
import { timeAgo } from "../../../utils/serverTime";

interface ArticleMetaConfig {
  source?: boolean;
  author?: boolean;
  date?: boolean;
  category?: boolean;
  newBadge?: boolean;
  recommendedBadge?: boolean;
}

interface ArticleMetaProps {
  article: Article;
  config?: ArticleMetaConfig;
  categoryName?: string | null;
  className?: string;
  /** Show compact version (less text) */
  compact?: boolean;
}

/**
 * Displays article metadata (source, author, date, category, badges)
 */
export default function ArticleMeta({
  article,
  config = {
    source: true,
    author: true,
    date: true,
    category: false,
    newBadge: true,
    recommendedBadge: true,
  },
  categoryName,
  className = "",
  compact = false,
}: ArticleMetaProps) {
  const publishedDate = article.published_date
    ? timeAgo(article.published_date)
    : null;

  const isRecommended = article.relevance_score >= 0.6;

  // New: not seen, opened or dismissed (the server tells for the whole story)
  const showsBadge =
    config.newBadge &&
    !article.is_shown &&
    !article.is_read &&
    !article.is_dismissed;
  // Once the badge was drawn, its space stays until the article is opened
  const [badgeWasShown, setBadgeWasShown] = useState(false);
  if (showsBadge && !badgeWasShown) setBadgeWasShown(true);

  return (
    <div className={`flex items-center gap-2 text-newspaper-600 flex-wrap ${className}`}>
      {/* Source */}
      {config.source && article.feed_source_title && (
        <span className="font-semibold text-newspaper-800">
          {article.feed_source_title}
        </span>
      )}

      {/* Paywall: shown in every layout, whatever else the config hides */}
      <PaywallMark article={article} />

      {/* Author */}
      {config.author && article.author && (
        <span className="font-semibold">{article.author}</span>
      )}

      {/* Date */}
      {config.date && publishedDate && <span>{publishedDate}</span>}

      {/* Category */}
      {config.category && categoryName && (
        <span className="px-2 py-0.5 bg-blue-100 text-blue-800 rounded-sm text-xs">
          {categoryName}
        </span>
      )}

      {/* Not yet seen. Once seen it fades out but keeps its space, so nothing
          next to it moves; opening the article takes it away at once */}
      {config.newBadge && !article.is_read && badgeWasShown && (
        <span
          aria-hidden={!showsBadge}
          style={{ opacity: showsBadge ? 1 : 0 }}
          className="bg-blue-500 text-white px-2 py-0.5 rounded-sm text-xs uppercase transition-opacity duration-500 motion-reduce:transition-none"
        >
          New
        </span>
      )}

      {/* Recommended Badge */}
      {config.recommendedBadge && isRecommended && (
        <span className="flex items-center gap-1 text-green-700">
          <BookmarkCheck className="w-3 h-3" />
          {!compact && <span className="text-xs">Recommended</span>}
        </span>
      )}
    </div>
  );
}
