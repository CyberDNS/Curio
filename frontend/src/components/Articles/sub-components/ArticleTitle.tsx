import type { Article } from "../../../types";

interface ArticleTitleProps {
  article: Article;
  className?: string;
  onClick?: () => void;
}

/**
 * Displays the article title, preferring LLM-enhanced title over original.
 * An opened article has a quieter title.
 */
export default function ArticleTitle({
  article,
  className = "",
  onClick,
}: ArticleTitleProps) {
  const displayTitle = article.llm_title || article.title;

  return (
    <h2
      className={`${className} ${
        onClick
          ? "cursor-pointer hover:text-newspaper-700 transition-colors"
          : ""
      } ${article.is_read ? "text-newspaper-500" : "text-newspaper-900"}`}
      data-read={article.is_read || undefined}
      onClick={onClick}
    >
      {displayTitle}
    </h2>
  );
}
