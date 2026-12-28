import { ExternalLink, Info, Loader2 } from "lucide-react";
import type { Article } from "../../types";
import { useArticleActions } from "../../hooks/useArticleActions";
import { articleScore } from "./articleFilters";
import { cosineSimilarity } from "./cosineSimilarity";
import { displayTitle } from "./rowProps";

interface CompareDialogProps {
  selectedCount: number;
  articles: Article[];
  isLoading: boolean;
  getCategoryName: (categoryId: number | null) => string | null;
  onExplain: (articleId: number, title: string) => void;
  onClose: () => void;
}

function ArticleDetails({
  article,
  getCategoryName,
  onExplain,
}: {
  article: Article;
  getCategoryName: CompareDialogProps["getCategoryName"];
  onExplain: CompareDialogProps["onExplain"];
}) {
  const { hasAdjustment, displayScore } = articleScore(article);
  const { handleLinkClick } = useArticleActions();
  const embedding = article.title_embedding
    ? JSON.parse(article.title_embedding)
    : null;

  return (
    <div className="border-2 border-newspaper-300 p-4 bg-newspaper-50">
      <h3 className="newspaper-heading text-lg mb-3 border-b border-newspaper-400 pb-2">
        {displayTitle(article)}
      </h3>

      <div className="space-y-2 text-sm">
        <div>
          <span className="font-semibold">ID:</span> {article.id}
        </div>
        <div>
          <span className="font-semibold">Source:</span>{" "}
          {article.feed_source_title || "Unknown"}
        </div>
        <div>
          <span className="font-semibold">Category:</span>{" "}
          {getCategoryName(article.category_id) || "None"}
        </div>
        <div>
          <span className="font-semibold">Original Score:</span>{" "}
          <span className={hasAdjustment ? "line-through text-gray-400" : ""}>
            {article.relevance_score?.toFixed(3) || "N/A"}
          </span>
        </div>
        {hasAdjustment && (
          <div>
            <span className="font-semibold">Adjusted Score:</span>{" "}
            <span className="text-orange-600 font-semibold">
              {displayScore?.toFixed(3)}
            </span>
          </div>
        )}
        <div>
          <span className="font-semibold">User Vote:</span>{" "}
          {article.user_vote === -1 ? (
            <span className="text-red-600 font-semibold">Downvoted</span>
          ) : (
            <span className="text-gray-500">Neutral</span>
          )}
        </div>
        <div>
          <span className="font-semibold">Is Duplicate:</span>{" "}
          {article.is_duplicate ? "Yes" : "No"}
        </div>
        <div>
          <span className="font-semibold">Has Embedding:</span>{" "}
          {embedding ? `Yes (${embedding.length}D)` : "No"}
        </div>
        {article.score_adjustment_reason && (
          <div className="mt-2 pt-2 border-t border-newspaper-300">
            <button
              onClick={() => onExplain(article.id, displayTitle(article))}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 bg-orange-50 hover:bg-orange-100 border border-orange-200 rounded-lg transition-colors text-xs font-medium text-orange-800"
            >
              <Info className="w-3.5 h-3.5" />
              View Score Adjustment Details
            </button>
          </div>
        )}
      </div>

      <a
        href={article.link}
        target="_blank"
        rel="noopener noreferrer"
        onClick={(e) => handleLinkClick(e, article)}
        className="inline-flex items-center gap-1 mt-3 text-xs font-semibold text-blue-600 hover:text-blue-800"
      >
        <ExternalLink className="w-3 h-3" />
        View Article
      </a>
    </div>
  );
}

function SimilarityMatrix({ articles }: { articles: Article[] }) {
  return (
    <div className="mt-6 border-t-2 border-newspaper-900 pt-6">
      <h3 className="newspaper-heading text-xl mb-4">
        Embedding Similarity Matrix
      </h3>
      <div className="overflow-x-auto">
        <table className="w-full border border-newspaper-300 text-sm">
          <thead className="bg-newspaper-100">
            <tr>
              <th className="border border-newspaper-300 p-2 text-left">
                Article
              </th>
              {articles.map((article) => (
                <th
                  key={article.id}
                  className="border border-newspaper-300 p-2 text-center"
                >
                  #{article.id}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {articles.map((article1) => {
              const emb1 = JSON.parse(article1.title_embedding!);
              return (
                <tr key={article1.id}>
                  <td className="border border-newspaper-300 p-2 font-semibold bg-newspaper-50">
                    #{article1.id}
                  </td>
                  {articles.map((article2) => {
                    const emb2 = JSON.parse(article2.title_embedding!);
                    const similarity = cosineSimilarity(emb1, emb2);
                    const isHigh =
                      similarity > 0.8 && article1.id !== article2.id;
                    const isSelf = article1.id === article2.id;

                    return (
                      <td
                        key={article2.id}
                        className={`border border-newspaper-300 p-2 text-center ${
                          isSelf
                            ? "bg-gray-200 font-semibold"
                            : isHigh
                            ? "bg-red-100 font-semibold"
                            : similarity > 0.6
                            ? "bg-yellow-100"
                            : ""
                        }`}
                      >
                        {similarity.toFixed(3)}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
        <p className="text-xs text-newspaper-600 mt-2">
          <span className="font-semibold">Legend:</span>{" "}
          <span className="inline-block w-4 h-4 bg-red-100 border border-newspaper-300 align-middle"></span>{" "}
          High similarity ({">"} 0.8) •{" "}
          <span className="inline-block w-4 h-4 bg-yellow-100 border border-newspaper-300 align-middle"></span>{" "}
          Medium similarity ({">"} 0.6)
        </p>
      </div>
    </div>
  );
}

/** Side-by-side details of the selected articles and how similar their titles are */
export default function CompareDialog({
  selectedCount,
  articles,
  isLoading,
  getCategoryName,
  onExplain,
  onClose,
}: CompareDialogProps) {
  return (
    <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4">
      <div className="bg-white max-w-6xl w-full max-h-[90vh] overflow-y-auto border-2 border-newspaper-900">
        <div className="sticky top-0 bg-white border-b-2 border-newspaper-900 p-6 z-10">
          <div className="flex items-center justify-between">
            <h2 className="newspaper-heading text-2xl">
              Compare Articles ({selectedCount})
            </h2>
            <button
              onClick={onClose}
              className="text-2xl font-bold hover:text-newspaper-700"
            >
              ×
            </button>
          </div>
        </div>

        <div className="p-6 space-y-6">
          {/* Loading state for comparison data */}
          {isLoading ? (
            <div className="flex items-center justify-center py-12">
              <Loader2 className="w-8 h-8 animate-spin text-newspaper-600" />
              <span className="ml-3 text-newspaper-600">
                Loading article details...
              </span>
            </div>
          ) : (
            <>
              {/* Comparison Grid */}
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                {articles.map((article) => (
                  <ArticleDetails
                    key={article.id}
                    article={article}
                    getCategoryName={getCategoryName}
                    onExplain={onExplain}
                  />
                ))}
              </div>

              {/* Similarity Matrix */}
              {articles.every((a) => a.title_embedding) && (
                <SimilarityMatrix articles={articles} />
              )}
            </>
          )}

          {/* Close Button */}
          <div className="flex justify-end pt-4 border-t border-newspaper-300">
            <button
              onClick={onClose}
              className="px-6 py-2 bg-newspaper-900 text-white hover:bg-newspaper-700 transition-colors"
            >
              Close
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
