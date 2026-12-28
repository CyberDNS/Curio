import PaywallMark from "../Articles/sub-components/PaywallMark";
import { Info, Newspaper } from "lucide-react";
import { timeAgo } from "../../utils/serverTime";
import type { Article } from "../../types";
import { articleScore, newspaperAppearances } from "./articleFilters";
import { displayTitle, type ArticleRowsProps } from "./rowProps";
import RowActions from "./RowActions";
import StatusBadges from "./StatusBadges";

function Score({
  article,
  onExplain,
}: {
  article: Article;
  onExplain: ArticleRowsProps["onExplain"];
}) {
  const { hasAdjustment, displayScore } = articleScore(article);
  return (
    <div className="flex items-center gap-1">
      {hasAdjustment ? (
        <>
          <span className="text-gray-400 line-through">
            {(article.relevance_score * 100).toFixed(0)}%
          </span>
          <span className="font-semibold text-orange-600">
            {(displayScore * 100).toFixed(0)}%
          </span>
          <button
            onClick={() => onExplain(article.id, displayTitle(article))}
            className="text-blue-600 hover:text-blue-800"
            title="Explain adjustment"
          >
            <Info className="w-3 h-3" />
          </button>
        </>
      ) : (
        <span className="font-semibold">
          Score: {(displayScore * 100).toFixed(0)}%
        </span>
      )}
    </div>
  );
}

/** The article cards of the mobile layout */
export default function ArticleMobileList({
  articles,
  isEmpty,
  getCategoryName,
  selectedIds,
  onToggleSelect,
  onExplain,
  ...actions
}: ArticleRowsProps) {
  return (
    <div className="md:hidden space-y-3">
      {articles.map((article) => {
        const categoryName = getCategoryName(article.category_id);
        const appearances = newspaperAppearances(article);
        return (
          <div key={article.id} className="bg-white border border-newspaper-300 p-4">
            <div className="space-y-2">
              {/* Checkbox and Title row */}
              <div className="flex items-start gap-3">
                <input
                  type="checkbox"
                  checked={selectedIds.has(article.id)}
                  onChange={() => onToggleSelect(article.id)}
                  className="w-5 h-5 cursor-pointer mt-0.5 shrink-0"
                />
                <div className="font-semibold text-sm flex-1">
                  {displayTitle(article)}
                </div>
              </div>

              {/* Source */}
              {(article.feed_source_title || article.is_paywalled) && (
                <div className="text-xs text-newspaper-800 font-semibold flex items-center gap-2 flex-wrap">
                  {article.feed_source_title}
                  <PaywallMark article={article} />
                </div>
              )}

              {/* Category */}
              {categoryName && (
                <div>
                  <span className="inline-block px-2 py-1 text-xs bg-blue-100 text-blue-800 rounded-sm">
                    {categoryName}
                  </span>
                </div>
              )}

              {/* Summary */}
              {article.summary && (
                <div className="text-xs text-newspaper-600 line-clamp-3">
                  {article.summary}
                </div>
              )}

              {/* Status badges */}
              <div className="flex flex-wrap gap-2">
                <StatusBadges article={article} />
              </div>

              {/* Newspaper Appearances */}
              {appearances.length > 0 && (
                <div className="flex items-start gap-2 text-xs">
                  <Newspaper className="w-3 h-3 text-newspaper-600 mt-0.5 shrink-0" />
                  <div className="text-newspaper-600">
                    <span className="font-semibold">Appeared in: </span>
                    {appearances.map(
                      ({ date, formattedDate, sectionName }, idx, arr) => (
                        <span key={date}>
                          {formattedDate} ({sectionName})
                          {idx < arr.length - 1 && ", "}
                        </span>
                      )
                    )}
                  </div>
                </div>
              )}

              {/* Score and Published */}
              <div className="flex items-center justify-between text-xs text-newspaper-600">
                <div>
                  {article.summary && (
                    <Score article={article} onExplain={onExplain} />
                  )}
                </div>
                <div>
                  {article.published_date
                    ? timeAgo(article.published_date)
                    : "Unknown"}
                </div>
              </div>

              {/* Actions */}
              <RowActions article={article} variant="card" {...actions} />
            </div>
          </div>
        );
      })}

      {isEmpty && (
        <div className="text-center py-12 text-newspaper-600 bg-white border border-newspaper-300">
          <p className="text-lg">No articles found</p>
          <p className="text-sm mt-2">Try adjusting your filter</p>
        </div>
      )}
    </div>
  );
}
