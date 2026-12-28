import { RefreshCw } from "lucide-react";
import type { Article } from "../../types";
import { useArticleActions } from "../../hooks/useArticleActions";
import { ArticleListItem, ArticleList, COMPACT_CONFIG } from "./index";

interface RelatedArticlesDialogProps {
  isOpen: boolean;
  onClose: () => void;
  relatedArticles: Article[];
  isLoading: boolean;
  /** Default: open the source and record the open */
  onArticleClick?: (article: Article) => void;
  getCategoryName?: (categoryId: number | null) => string | null;
}

export default function RelatedArticlesDialog({
  isOpen,
  onClose,
  relatedArticles,
  isLoading,
  onArticleClick,
  getCategoryName,
}: RelatedArticlesDialogProps) {
  const { handleClick } = useArticleActions();
  if (!isOpen) return null;

  const handleArticleClick = (article: Article) => {
    (onArticleClick ?? handleClick)(article);
    onClose();
  };

  // The article that stands for the story on the front page; the backend
  // sends it first
  const lead = relatedArticles.find((a) => a.leads_story);
  const leadSource = lead?.feed_source_title;

  return (
    <div
      className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4"
      onClick={onClose}
    >
      <div
        className="bg-white max-w-2xl w-full max-h-[80vh] overflow-auto border-4 border-newspaper-900 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Dialog Header */}
        <div className="sticky top-0 bg-white border-b-2 border-newspaper-900 p-4">
          <div className="flex items-center justify-between">
            <h3 className="newspaper-heading text-2xl">Related Articles</h3>
            <button
              onClick={onClose}
              className="text-newspaper-600 hover:text-newspaper-900 text-2xl leading-none"
              aria-label="Close"
            >
              ×
            </button>
          </div>
          <p className="text-sm text-newspaper-600 mt-1">
            {lead?.update_of_id ? (
              <>
                This story developed since you saw it.{" "}
                {leadSource && (
                  <span className="font-semibold text-newspaper-900">
                    {leadSource}
                  </span>
                )}{" "}
                leads the update; the earlier articles are listed below.
              </>
            ) : leadSource ? (
              <>
                <span className="font-semibold text-newspaper-900">
                  {leadSource}
                </span>{" "}
                leads this story; the other sources are listed with it.
              </>
            ) : (
              "These articles are similar or duplicate stories detected by our system"
            )}
          </p>
        </div>

        {/* Dialog Content */}
        <div className="p-4">
          {isLoading ? (
            <div className="flex items-center justify-center py-8">
              <RefreshCw className="w-6 h-6 animate-spin text-newspaper-600" />
              <span className="ml-2 text-newspaper-600">
                Loading related articles...
              </span>
            </div>
          ) : relatedArticles.length === 0 ? (
            <div className="text-center py-8 text-newspaper-600">
              No related articles found
            </div>
          ) : (
            <ArticleList>
              {relatedArticles.map((relatedArticle) => {
                const item = (
                  <ArticleListItem
                    key={relatedArticle.id}
                    article={relatedArticle}
                    recordShown={false}
                    onArticleClick={handleArticleClick}
                    categoryName={
                      getCategoryName
                        ? getCategoryName(relatedArticle.category_id)
                        : undefined
                    }
                    config={COMPACT_CONFIG}
                  />
                );
                if (relatedArticle.earlier) {
                  const seen =
                    relatedArticle.is_read || relatedArticle.is_dismissed;
                  return (
                    <div
                      key={relatedArticle.id}
                      data-testid="story-earlier"
                      className="border-l-4 border-newspaper-300"
                    >
                      <div className="px-3 pt-1 text-xs font-semibold uppercase tracking-wider text-newspaper-600">
                        Earlier{seen && " · you saw this"}
                      </div>
                      {item}
                    </div>
                  );
                }
                if (!relatedArticle.leads_story) return item;
                return (
                  <div
                    key={relatedArticle.id}
                    data-testid="story-lead"
                    className="border-l-4 border-newspaper-900"
                  >
                    <div className="px-3 pt-1 text-xs font-bold uppercase tracking-wider text-newspaper-900">
                      Leads
                      {relatedArticle.feed_source_title &&
                        ` · ${relatedArticle.feed_source_title}`}
                    </div>
                    {item}
                  </div>
                );
              })}
            </ArticleList>
          )}
        </div>
      </div>
    </div>
  );
}
