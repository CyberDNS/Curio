import { Compass } from "lucide-react";

/**
 * The kicker above the headline of a loosely related story on Today (score
 * band 0.4-0.6). Says why the story is there; regular stories carry no mark.
 */
export default function WideningMark({
  article,
  className = "",
}: {
  article: { widens_view?: boolean; widens_view_section?: string | null };
  className?: string;
}) {
  if (!article.widens_view) return null;
  return (
    <p
      className={`flex items-center gap-1 text-[0.7rem] uppercase tracking-wider font-semibold text-newspaper-600 ${className}`}
      title="Loosely related to your interests. You can change how many of these you see in Settings → Appearance."
    >
      <Compass className="w-3 h-3 shrink-0" aria-hidden="true" />
      <span>Beside your interests</span>
      {article.widens_view_section && (
        <span className="font-normal">· {article.widens_view_section}</span>
      )}
    </p>
  );
}
