import { useEffect, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2, X } from "lucide-react";
import {
  getProxiedImageUrl,
  getReadingView,
  getWaitingEmail,
} from "../../services/api";
import {
  closeReading,
  readingDocument,
  useReadingTarget,
  type ReadingTarget,
} from "../../utils/readingView";
import { parseServerDate } from "../../utils/serverTime";

/**
 * Curio's reading view: one email in a sandboxed frame. The frame runs no
 * scripts and loads nothing but images through Curio's image proxy.
 * allow-same-origin (without allow-scripts) lets those image requests carry
 * the reader's sign-in; links open in a new tab without a referrer.
 */
function Reading({ target }: { target: ReadingTarget }) {
  const { data, isLoading, isError } = useQuery({
    queryKey: ["reading", target.kind, target.id],
    queryFn: () =>
      target.kind === "article"
        ? getReadingView(target.id)
        : getWaitingEmail(target.id),
  });
  const srcDoc = useMemo(
    () => (data ? readingDocument(data.html, getProxiedImageUrl) : ""),
    [data]
  );

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeReading();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  const sent = data?.sent_at ? parseServerDate(data.sent_at) : null;

  return (
    <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50">
      <div className="absolute inset-0" onClick={closeReading} />
      <div
        role="dialog"
        aria-modal="true"
        aria-label={data?.title ?? "Newsletter"}
        className="relative bg-white w-full max-w-3xl h-[90vh] mx-2 sm:mx-4 flex flex-col border-2 border-newspaper-900"
      >
        <div className="flex items-start justify-between gap-3 p-4 border-b border-newspaper-300">
          <div className="min-w-0">
            {data?.source && (
              <p className="text-xs uppercase tracking-wide text-newspaper-600">
                {data.source}
                {sent && ` · ${sent.toLocaleDateString()}`}
              </p>
            )}
            <h3 className="newspaper-heading text-xl break-words">
              {data?.title ?? "Newsletter"}
            </h3>
          </div>
          <button
            type="button"
            onClick={closeReading}
            className="p-2 text-newspaper-700 hover:bg-newspaper-100"
            aria-label="Close"
            title="Close"
          >
            <X className="w-5 h-5" />
          </button>
        </div>
        {isLoading && (
          <div className="flex-1 flex items-center justify-center">
            <Loader2 className="w-6 h-6 animate-spin" />
          </div>
        )}
        {isError && (
          <p className="p-4 text-sm text-red-700">
            This email could not be loaded.
          </p>
        )}
        {data && (
          <iframe
            title={data.title}
            srcDoc={srcDoc}
            sandbox="allow-same-origin allow-popups allow-popups-to-escape-sandbox"
            referrerPolicy="no-referrer"
            className="flex-1 w-full"
          />
        )}
      </div>
    </div>
  );
}

/** The one reading dialog of the app; opened with openReading(). */
export default function ReadingDialog() {
  const target = useReadingTarget();
  if (!target) return null;
  return <Reading key={`${target.kind}-${target.id}`} target={target} />;
}
