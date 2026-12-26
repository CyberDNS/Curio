import { Check, X } from "lucide-react";
import type { Article } from "../../types";

/** Processed or Pending, and Recommended for a high score */
export default function StatusBadges({ article }: { article: Article }) {
  return (
    <>
      {article.summary ? (
        <span className="inline-flex items-center gap-1 text-xs text-green-700">
          <Check className="w-3 h-3" />
          Processed
        </span>
      ) : (
        <span className="inline-flex items-center gap-1 text-xs text-orange-600">
          <X className="w-3 h-3" />
          Pending
        </span>
      )}
      {article.relevance_score >= 0.6 && (
        <span className="inline-flex items-center gap-1 text-xs text-green-700">
          <Check className="w-3 h-3" />
          Recommended
        </span>
      )}
    </>
  );
}
