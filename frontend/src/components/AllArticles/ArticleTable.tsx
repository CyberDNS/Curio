import PaywallMark from "../Articles/sub-components/PaywallMark";
import { Info, Newspaper } from "lucide-react";
import { timeAgo } from "../../utils/serverTime";
import type { Article } from "../../types";
import { articleScore, newspaperAppearances } from "./articleFilters";
import { displayTitle, type ArticleRowsProps } from "./rowProps";
import RowActions from "./RowActions";
import StatusBadges from "./StatusBadges";

interface ArticleTableProps extends ArticleRowsProps {
  onSelectAll: (articles: Article[]) => void;
  onClearSelection: () => void;
}

function ScoreCell({
  article,
  onExplain,
}: {
  article: Article;
  onExplain: ArticleRowsProps["onExplain"];
}) {
  const { hasAdjustment, displayScore } = articleScore(article);
  return (
    <div className="text-sm space-y-1">
      {hasAdjustment ? (
        <div className="flex items-center gap-1 flex-wrap">
          <span className="text-gray-400 line-through text-xs">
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
        </div>
      ) : (
        <div className="font-semibold">{(displayScore * 100).toFixed(0)}%</div>
      )}
      <div className="w-16 h-2 bg-newspaper-200">
        <div
          className="h-full bg-blue-600"
          style={{
            width: `${displayScore * 100}%`,
          }}
        />
      </div>
    </div>
  );
}

/** The article table of the desktop layout */
export default function ArticleTable({
  articles,
  isEmpty,
  getCategoryName,
  selectedIds,
  onToggleSelect,
  onSelectAll,
  onClearSelection,
  onExplain,
  ...actions
}: ArticleTableProps) {
  return (
    <div className="hidden md:block bg-white border border-newspaper-300 overflow-x-auto">
      <table className="w-full">
        <thead className="bg-newspaper-100 border-b border-newspaper-300">
          <tr>
            <th className="text-left p-3 text-sm font-semibold w-12">
              <input
                type="checkbox"
                checked={
                  selectedIds.size === articles.length && articles.length > 0
                }
                onChange={(e) => {
                  if (e.target.checked) {
                    onSelectAll(articles);
                  } else {
                    onClearSelection();
                  }
                }}
                className="w-4 h-4 cursor-pointer"
                title="Select all"
              />
            </th>
            <th className="text-left p-3 text-sm font-semibold">Title</th>
            <th className="text-left p-3 text-sm font-semibold w-32">
              Category
            </th>
            <th className="text-left p-3 text-sm font-semibold w-32">Status</th>
            <th className="text-left p-3 text-sm font-semibold w-48">
              Appeared In
            </th>
            <th className="text-left p-3 text-sm font-semibold w-24">Score</th>
            <th className="text-left p-3 text-sm font-semibold w-32">
              Published
            </th>
            <th className="text-left p-3 text-sm font-semibold w-32">
              Actions
            </th>
          </tr>
        </thead>
        <tbody>
          {articles.map((article) => {
            const categoryName = getCategoryName(article.category_id);
            const appearances = newspaperAppearances(article);
            return (
              <tr
                key={article.id}
                className="border-b border-newspaper-200 hover:bg-newspaper-50"
              >
                <td className="p-3">
                  <input
                    type="checkbox"
                    checked={selectedIds.has(article.id)}
                    onChange={() => onToggleSelect(article.id)}
                    className="w-4 h-4 cursor-pointer"
                    onClick={(e) => e.stopPropagation()}
                  />
                </td>
                <td className="p-3">
                  <div className="font-semibold text-sm">
                    {displayTitle(article)}
                  </div>
                  {(article.feed_source_title || article.is_paywalled) && (
                    <div className="text-xs text-newspaper-800 font-semibold mt-1 flex items-center gap-2 flex-wrap">
                      {article.feed_source_title}
                      <PaywallMark article={article} />
                    </div>
                  )}
                  {article.summary && (
                    <div className="text-xs text-newspaper-600 mt-1 line-clamp-2">
                      {article.summary}
                    </div>
                  )}
                </td>
                <td className="p-3">
                  {categoryName ? (
                    <span className="inline-block px-2 py-1 text-xs bg-blue-100 text-blue-800 rounded-sm">
                      {categoryName}
                    </span>
                  ) : (
                    <span className="text-xs text-newspaper-400">—</span>
                  )}
                </td>
                <td className="p-3">
                  <div className="flex flex-col gap-1">
                    <StatusBadges article={article} />
                  </div>
                </td>
                <td className="p-3">
                  {appearances.length > 0 ? (
                    <div className="text-xs text-newspaper-600 space-y-0.5">
                      {appearances.map(({ date, formattedDate, sectionName }) => (
                        <div key={date} className="flex items-center gap-1">
                          <Newspaper className="w-3 h-3 shrink-0" />
                          <span>
                            {formattedDate} ({sectionName})
                          </span>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <span className="text-xs text-newspaper-400">—</span>
                  )}
                </td>
                <td className="p-3">
                  {article.summary && (
                    <ScoreCell article={article} onExplain={onExplain} />
                  )}
                </td>
                <td className="p-3 text-xs text-newspaper-600">
                  {article.published_date
                    ? timeAgo(article.published_date)
                    : "Unknown"}
                </td>
                <td className="p-3">
                  <RowActions article={article} variant="table" {...actions} />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>

      {isEmpty && (
        <div className="text-center py-12 text-newspaper-600">
          <p className="text-lg">No articles found</p>
          <p className="text-sm mt-2">Try adjusting your filter</p>
        </div>
      )}
    </div>
  );
}
