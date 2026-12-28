import { useRef } from "react";
import type { Article } from "../../types";
import type { ArticleDisplayConfig, ArticleCardSize } from "./types";
import { getSizeStyles } from "./types";
import { READER_CONFIG, mergeConfig } from "./configs";
import {
  ArticleImage,
  ArticleTitle,
  ArticleSummary,
  ArticleMeta,
  ArticleScore,
  ArticleActions,
  StorySources,
  WideningMark,
  UpdateMark,
  EarlierCoverage,
} from "./sub-components";
import { useArticleActions } from "../../hooks/useArticleActions";
import { useRecordShown } from "../../hooks/useRecordShown";

interface ArticleCardProps {
  article: Article;
  size?: ArticleCardSize;
  config?: Partial<ArticleDisplayConfig>;
  onArticleClick?: (article: Article) => void;
  categoryName?: string | null;
  /** Record the article as shown after being visible for 1 second */
  recordShown?: boolean;
}

/**
 * Article card component for grid layouts
 * Displays article in a vertical card format with image on top
 * Supports multiple size variants: hero, large, medium, small
 */
export default function ArticleCard({
  article,
  size = "medium",
  config: configOverrides,
  onArticleClick,
  categoryName,
  recordShown = true,
}: ArticleCardProps) {
  const articleRef = useRef<HTMLElement | null>(null);

  const config = mergeConfig(READER_CONFIG, configOverrides);
  const styles = getSizeStyles(size);

  const { handleClick: defaultHandleClick } = useArticleActions();
  // A dismissed article stays where it is, dimmed, until the page is put
  // together again; only its actions (with Undo) keep full strength
  const dimmed = article.is_dismissed ? "opacity-40" : "";

  const handleClick = () => {
    if (onArticleClick) {
      onArticleClick(article);
    } else {
      defaultHandleClick(article);
    }
  };

  // Record "shown" once the card was on screen for a second; opening it
  // is what marks it as read
  useRecordShown(articleRef, article, recordShown);

  // Determine summary line clamp based on size
  const summaryLines =
    config.summaryLines === "full"
      ? "full"
      : size === "hero" || size === "large"
      ? "full"
      : size === "medium"
      ? 3
      : 2;

  // Compact mode for small size
  const isCompact = size === "small";

  return (
    <article
      ref={articleRef}
      data-dismissed={article.is_dismissed || undefined}
      className={`${styles.container} pb-4 bg-white hover:bg-newspaper-50 transition-colors h-full flex flex-col`}
    >
      {/* Image */}
      {config.showImage && (
        <ArticleImage
          article={article}
          className={`${styles.imageContainer} ${dimmed}`}
          onClick={handleClick}
          enableCycling={true}
        />
      )}

      {/* Content */}
      <div className={`${styles.contentPadding} flex-1 flex flex-col`}>
        <div className={`flex-1 flex flex-col ${dimmed}`}>
        {/* A story that developed since the reader saw it */}
        <UpdateMark article={article} className="mb-1" />
        {/* Why a loosely related story is on Today */}
        <WideningMark article={article} className="mb-1" />

        {/* Title */}
        <ArticleTitle
          article={article}
          className={styles.title}
          onClick={handleClick}
        />

        {/* Subtitle */}
        {config.showSubtitle && article.llm_subtitle && (
          <p className={`${styles.subtitle} text-newspaper-600`}>
            {article.llm_subtitle}
          </p>
        )}

        {/* What the reader saw of the story before its update */}
        <EarlierCoverage article={article} className="mb-1" />

        {/* Meta info row */}
        <div
          className={`flex items-center gap-2 ${styles.meta} mb-2 flex-wrap`}
        >
          <ArticleMeta
            article={article}
            config={config.showMeta}
            categoryName={categoryName}
            className={styles.meta}
            compact={isCompact}
          />

          {/* Score */}
          {config.showScore && (
            <ArticleScore
              article={article}
              className={styles.meta}
              showAsPercentage={true}
            />
          )}
        </div>

        {/* Summary */}
        {config.showSummary && (
          <ArticleSummary
            article={article}
            className={`${styles.summary} flex-1`}
            lines={summaryLines}
          />
        )}

        {/* The story's other sources */}
        <StorySources article={article} compact={isCompact} className="mt-1" />
        </div>

        {/* Actions */}
        <ArticleActions
          article={article}
          config={config.showActions}
          className="mt-auto pt-2"
          showLabels={!isCompact}
          onArticleClick={onArticleClick}
        />
      </div>
    </article>
  );
}
