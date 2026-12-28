import { Lock } from "lucide-react";

/**
 * The one paywall mark: shown wherever an article is listed, when the article
 * needs a subscription the reader does not have. Quiet and in the metadata colour.
 */
export default function PaywallMark({
  article,
  className = "",
}: {
  article: { is_paywalled?: boolean };
  className?: string;
}) {
  if (!article.is_paywalled) return null;
  return (
    <span
      className={`inline-flex items-center gap-1 text-xs font-normal text-newspaper-600 ${className}`}
    >
      <span className="sr-only">Paywalled – needs a subscription</span>
      <Lock className="w-3 h-3" aria-hidden="true" />
      <span aria-hidden="true">Subscription</span>
    </span>
  );
}
