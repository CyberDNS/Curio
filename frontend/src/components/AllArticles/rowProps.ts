import type { Article } from "../../types";

/** What the desktop table and the mobile list need for their rows */
export interface ArticleRowsProps {
  articles: Article[];
  /** True when the filter leaves no article at all */
  isEmpty: boolean;
  getCategoryName: (categoryId: number | null) => string | null;
  selectedIds: Set<number>;
  onToggleSelect: (articleId: number) => void;
  processingIds: Set<number>;
  downvotePending: boolean;
  onDownvote: (articleId: number, isDownvoted: boolean, title: string) => void;
  onReprocess: (articleId: number, title: string) => void;
  onRelated: (articleId: number) => void;
  onExplain: (articleId: number, title: string) => void;
}

export const displayTitle = (article: Article) =>
  article.llm_title || article.title;
