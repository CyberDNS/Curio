import type { Article, StorySource } from "../../../types";
import { useArticleActions } from "../../../hooks/useArticleActions";

interface StorySourcesProps {
  /** The story's lead; its other sources are listed under it */
  article: Article;
  /** One short line instead of one line per source, for small cards */
  compact?: boolean;
  className?: string;
}

/** The label of a source: its name, and its language where it differs */
export function languageLabel(
  source: Pick<StorySource, "language">,
  lead: Pick<Article, "language">
): string | null {
  if (!source.language || !lead.language) return null;
  return source.language === lead.language ? null : source.language.toUpperCase();
}

/** The name of a source: its title, else its feed's, else the site */
export function sourceName(source: StorySource): string {
  if (source.feed_source_title) return source.feed_source_title;
  if (source.source_name) return source.source_name;
  try {
    return new URL(source.link).hostname.replace(/^www\./, "");
  } catch {
    return "Other source";
  }
}

/**
 * The other articles of a story, under its lead. Each opens at its source;
 * opening any of them counts for the whole story.
 */
export default function StorySources({
  article,
  compact = false,
  className = "",
}: StorySourcesProps) {
  const { handleClick } = useArticleActions();
  // The articles before an update are reached through the "Earlier" line
  const sources = (article.story_sources ?? []).filter((s) => !s.earlier);
  if (sources.length === 0) return null;

  const open = (e: React.MouseEvent, source: StorySource) => {
    e.preventDefault();
    e.stopPropagation();
    handleClick(source);
  };

  if (compact) {
    return (
      <p
        className={`text-xs text-newspaper-600 ${className}`}
        aria-label="Other sources"
      >
        <span className="italic">Also: </span>
        {sources.map((source, i) => {
          const label = languageLabel(source, article);
          return (
            <span key={source.id}>
              {i > 0 && " · "}
              <a
                href={source.link}
                target="_blank"
                rel="noopener noreferrer"
                onClick={(e) => open(e, source)}
                title={source.llm_title || source.title}
                className="font-semibold text-newspaper-800 hover:underline"
              >
                {sourceName(source)}
              </a>
              {label && <span className="ml-0.5 text-[10px]">({label})</span>}
            </span>
          );
        })}
      </p>
    );
  }

  return (
    <div
      className={`border-t border-newspaper-300 pt-1.5 text-xs ${className}`}
      aria-label="Other sources"
    >
      <p className="italic text-newspaper-600 mb-0.5">Also covered by</p>
      <ul className="space-y-0.5">
        {sources.map((source) => {
          const label = languageLabel(source, article);
          return (
            <li key={source.id} className="truncate">
              <a
                href={source.link}
                target="_blank"
                rel="noopener noreferrer"
                onClick={(e) => open(e, source)}
                className="hover:underline"
              >
                <span className="font-semibold text-newspaper-800">
                  {sourceName(source)}
                </span>
                {label && (
                  <span className="ml-1 px-1 border border-newspaper-400 text-[10px] text-newspaper-700">
                    {label}
                  </span>
                )}
                <span className="text-newspaper-600">
                  {" — "}
                  {source.llm_title || source.title}
                </span>
              </a>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
