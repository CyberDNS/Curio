import { Loader2 } from "lucide-react";
import PageHeader from "../components/Layout/PageHeader";
import RelatedArticlesDialog from "../components/Articles/RelatedArticlesDialog";
import DownvoteExplanationDialog from "../components/Articles/DownvoteExplanationDialog";
import { useAllArticles } from "../components/AllArticles/useAllArticles";
import PageActions from "../components/AllArticles/PageActions";
import ArticleStatistics from "../components/AllArticles/ArticleStatistics";
import ArticleFilters from "../components/AllArticles/ArticleFilters";
import ArticleTable from "../components/AllArticles/ArticleTable";
import ArticleMobileList from "../components/AllArticles/ArticleMobileList";
import Pagination from "../components/AllArticles/Pagination";
import CompareDialog from "../components/AllArticles/CompareDialog";
import type { ArticleRowsProps } from "../components/AllArticles/rowProps";

export default function AllArticlesPage() {
  const state = useAllArticles();

  if (state.isLoading) {
    return (
      <div className="flex justify-center items-center py-20">
        <Loader2 className="w-8 h-8 animate-spin text-newspaper-600" />
      </div>
    );
  }

  const rows: ArticleRowsProps = {
    articles: state.paginatedArticles,
    isEmpty: state.filteredArticles.length === 0,
    getCategoryName: state.getCategoryName,
    selectedIds: state.selectedForComparison,
    onToggleSelect: state.toggleArticleSelection,
    processingIds: state.processingArticleIds,
    downvotePending: state.downvotePending,
    onDownvote: state.handleDownvote,
    onReprocess: state.handleReprocess,
    onRelated: state.showRelated,
    onExplain: state.handleExplain,
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <PageHeader
        title="All Articles"
        subtitle="View and manage all articles • Processing status and AI selections"
      />

      <PageActions
        fullUpdatePending={state.fullUpdatePending}
        onFullUpdate={state.runFullUpdate}
        selectedCount={state.selectedForComparison.size}
        onCompare={state.openCompare}
        onClearSelection={state.clearSelection}
      />

      <ArticleStatistics stats={state.stats} />

      <ArticleFilters
        stats={state.stats}
        categories={state.categories}
        feeds={state.feeds}
        filter={state.filter}
        onFilterChange={state.changeFilter}
        daysBack={state.daysBack}
        onDaysBackChange={state.changeDaysBack}
        selectedCategoryId={state.selectedCategoryId}
        onCategoryChange={state.changeCategory}
        selectedFeedId={state.selectedFeedId}
        onFeedChange={state.changeFeed}
      />

      <ArticleTable
        {...rows}
        onSelectAll={state.selectArticles}
        onClearSelection={state.clearSelection}
      />

      <ArticleMobileList {...rows} />

      <Pagination
        page={state.page}
        totalPages={state.totalPages}
        onPageChange={state.setPage}
      />

      {/* Related Articles Dialog */}
      <RelatedArticlesDialog
        isOpen={state.showRelatedDialog && state.selectedArticleId !== null}
        onClose={state.closeRelated}
        relatedArticles={state.relatedArticles}
        isLoading={state.loadingRelated}
        onArticleClick={(article) => window.open(article.link, "_blank")}
        getCategoryName={state.getCategoryName}
      />

      {/* Downvote Explanation Dialog */}
      {state.showExplanationDialog && state.explanationArticleId && (
        <DownvoteExplanationDialog
          articleId={state.explanationArticleId}
          articleTitle={state.explanationArticleTitle}
          onClose={state.closeExplanation}
        />
      )}

      {/* Compare Articles Dialog */}
      {state.showCompareDialog && (
        <CompareDialog
          selectedCount={state.selectedForComparison.size}
          articles={state.comparisonArticles}
          isLoading={state.loadingComparison}
          getCategoryName={state.getCategoryName}
          onExplain={state.handleExplain}
          onClose={state.closeCompare}
        />
      )}
    </div>
  );
}
