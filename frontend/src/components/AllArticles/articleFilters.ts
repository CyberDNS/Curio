import type { Article } from "../../types";

export type FilterType =
  | "all"
  | "processed"
  | "unprocessed"
  | "selected"
  | "unselected"
  | "duplicates";

export const PAGE_SIZE = 50;

export interface ArticleStats {
  total: number;
  processed: number;
  unprocessed: number;
  selected: number;
  duplicates: number;
}

/** Keeps the articles that match the status filter */
export function filterArticles(articles: Article[], filter: FilterType) {
  return articles.filter((article) => {
    switch (filter) {
      case "processed":
        return article.summary !== null;
      case "unprocessed":
        return article.summary === null;
      case "selected":
        return article.relevance_score >= 0.6;
      case "unselected":
        return article.summary !== null && article.relevance_score < 0.6;
      case "duplicates":
        return article.is_duplicate;
      default:
        return true;
    }
  });
}

export function articleStats(articles: Article[]): ArticleStats {
  return {
    total: articles.length,
    processed: articles.filter((a) => a.summary !== null).length,
    unprocessed: articles.filter((a) => a.summary === null).length,
    selected: articles.filter((a) => a.relevance_score >= 0.6).length,
    duplicates: articles.filter((a) => a.is_duplicate).length,
  };
}

/** The score after a downvote adjustment, and whether there is one */
export function articleScore(article: Article) {
  const hasAdjustment =
    article.adjusted_relevance_score !== null &&
    article.adjusted_relevance_score !== article.relevance_score;
  const displayScore = hasAdjustment
    ? article.adjusted_relevance_score!
    : article.relevance_score;
  return { hasAdjustment, displayScore };
}

/** The newspapers an article appeared in, newest first */
export function newspaperAppearances(article: Article) {
  return Object.entries(article.newspaper_appearances ?? {})
    .sort(
      ([dateA], [dateB]) =>
        new Date(dateB).getTime() - new Date(dateA).getTime()
    )
    .map(([date, section]) => ({
      date,
      formattedDate: new Date(date).toLocaleDateString("en-US", {
        month: "short",
        day: "numeric",
      }),
      sectionName: section === "today" ? "Today" : section,
    }));
}
