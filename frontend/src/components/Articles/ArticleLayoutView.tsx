import { useMemo } from "react";
import type { Article } from "../../types";
import type { ArticleCardSize, ArticleDisplayConfig } from "./types";
import { ArticleCard, ArticleListItem, NewspaperGrid, ArticleList } from "./index";
import { cardSizes } from "./cardSizes";

interface ArticleLayoutViewProps {
  articles: Article[];
  viewMode?: "grid" | "list";
  config?: Partial<ArticleDisplayConfig>;
}

interface LayoutArticle {
  article: Article;
  size: ArticleCardSize;
}

/**
 * Displays articles in either grid or list layout
 * Grid layout sizes the cards newspaper-style by their position in the list,
 * which the edition orders by importance
 */
export default function ArticleLayoutView({
  articles,
  viewMode = "grid",
  config,
}: ArticleLayoutViewProps) {
  // Most important first: the edition's order decides the card sizes
  const layout = useMemo<LayoutArticle[]>(() => {
    const sizes = cardSizes(articles.length);
    return articles.map((article, index) => ({ article, size: sizes[index] }));
  }, [articles]);

  if (layout.length === 0) {
    return (
      <div className="text-center py-12 text-newspaper-600">
        <p className="text-lg">No articles available</p>
      </div>
    );
  }

  // List view
  if (viewMode === "list") {
    return (
      <ArticleList>
        {layout.map(({ article }) => (
          <ArticleListItem
            key={article.id}
            article={article}
            config={config}
          />
        ))}
      </ArticleList>
    );
  }

  // Grid view (newspaper-style)
  return (
    <NewspaperGrid>
      {layout.map(({ article, size }) => (
        <div
          key={article.id}
          className={`article-${size}`}
        >
          <ArticleCard
            article={article}
            size={size}
            config={config}
          />
        </div>
      ))}
    </NewspaperGrid>
  );
}
