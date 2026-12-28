import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { History } from "lucide-react";
import type { Article } from "../../../types";
import { getRelatedArticles } from "../../../services/api";
import { useArticleActions } from "../../../hooks/useArticleActions";
import RelatedArticlesDialog from "../RelatedArticlesDialog";

/**
 * The kicker above the headline of a story that came back as an update: a
 * later article added something new to a story the reader had already seen.
 */
export default function UpdateMark({
  article,
  className = "",
}: {
  article: Pick<Article, "update_of_id" | "update_of">;
  className?: string;
}) {
  if (!article.update_of_id && !article.update_of) return null;
  return (
    <p
      className={`flex items-center gap-1 text-[0.7rem] uppercase tracking-wider font-semibold text-newspaper-900 ${className}`}
      title="This story developed since you saw it"
    >
      <History className="w-3 h-3 shrink-0" aria-hidden="true" />
      <span>Update</span>
    </p>
  );
}

/**
 * Under the headline of an update on the newspaper: what the reader saw of
 * the story before. Opens the story's articles, the earlier ones marked.
 */
export function EarlierCoverage({
  article,
  className = "",
}: {
  article: Article;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const { handleClick } = useArticleActions();
  const { data: related = [], isLoading } = useQuery({
    queryKey: ["relatedArticles", article.id],
    queryFn: () => getRelatedArticles(article.id),
    enabled: open,
  });
  const seen = article.update_of;
  if (!seen) return null;
  const earlier = (article.story_sources ?? []).filter((s) => s.earlier).length;
  const more = Math.max(earlier - 1, 0);

  return (
    <>
      <button
        type="button"
        onClick={(e) => {
          e.preventDefault();
          e.stopPropagation();
          setOpen(true);
        }}
        className={`block w-full text-left text-xs text-newspaper-600 hover:text-newspaper-900 ${className}`}
        title="Show the earlier articles of this story"
      >
        <span className="italic">Earlier: </span>
        <span className="hover:underline">{seen.llm_title || seen.title}</span>
        {(seen.is_read || seen.is_dismissed) && (
          <span className="ml-1 text-[10px] uppercase tracking-wider">
            · seen
          </span>
        )}
        {more > 0 && <span> (+{more} more)</span>}
      </button>
      <RelatedArticlesDialog
        isOpen={open}
        onClose={() => setOpen(false)}
        relatedArticles={related}
        isLoading={isLoading}
        onArticleClick={handleClick}
      />
    </>
  );
}
