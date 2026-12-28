import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import ArticleMeta from "../../components/Articles/sub-components/ArticleMeta";
import ArticleTable from "../../components/AllArticles/ArticleTable";
import ArticleMobileList from "../../components/AllArticles/ArticleMobileList";
import { mockArticle } from "../../test/mockData";

const paywalled = { ...mockArticle, is_paywalled: true };
const MARK = /paywalled – needs a subscription/i;

const rowProps = {
  isEmpty: false,
  getCategoryName: () => null,
  selectedIds: new Set<number>(),
  onToggleSelect: vi.fn(),
  processingIds: new Set<number>(),
  downvotePending: false,
  onDownvote: vi.fn(),
  onReprocess: vi.fn(),
  onRelated: vi.fn(),
  onExplain: vi.fn(),
};

describe("paywall mark", () => {
  it("shows on article metadata even when every other part is hidden", () => {
    render(<ArticleMeta article={paywalled} config={{}} />);
    expect(screen.getByText(MARK)).toBeInTheDocument();
    expect(screen.getByText("Subscription")).toBeInTheDocument();
  });

  it.each([
    ["false", { ...mockArticle, is_paywalled: false }],
    ["missing", { ...mockArticle, is_paywalled: undefined }],
  ])("is absent when the field is %s", (_, article) => {
    render(<ArticleMeta article={article} />);
    expect(screen.queryByText(MARK)).not.toBeInTheDocument();
  });

  it("shows in the All table", () => {
    render(
      
        <ArticleTable
          {...rowProps}
          articles={[paywalled]}
          onSelectAll={vi.fn()}
          onClearSelection={vi.fn()}
        />
      
    );
    expect(screen.getAllByText(MARK)).toHaveLength(1);
  });

  it("shows in the All phone list", () => {
    render(
      
        <ArticleMobileList {...rowProps} articles={[paywalled]} />
      
    );
    expect(screen.getAllByText(MARK)).toHaveLength(1);
  });
});
