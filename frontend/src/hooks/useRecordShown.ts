import { useEffect, type RefObject } from "react";
import { markArticlesShown } from "../services/api";

/** How long an article must be on screen before it counts as shown */
export const SHOWN_AFTER_MS = 1000;
/** Shown articles are sent together, so a scroll sends one call, not dozens */
export const SHOWN_BATCH_MS = 2000;

const queued = new Set<number>();
const recorded = new Set<number>();
let flushTimer: ReturnType<typeof setTimeout> | null = null;

function flush() {
  if (flushTimer) {
    clearTimeout(flushTimer);
    flushTimer = null;
  }
  if (queued.size === 0) return;
  const ids = [...queued];
  queued.clear();
  markArticlesShown(ids).catch(() => {
    // Not worth bothering the reader: they stay unshown and are sent again
    ids.forEach((id) => recorded.delete(id));
  });
}

function queueShown(id: number) {
  if (recorded.has(id)) return;
  recorded.add(id);
  queued.add(id);
  flushTimer ??= setTimeout(flush, SHOWN_BATCH_MS);
}

if (typeof document !== "undefined") {
  // Send what is waiting before the reader leaves the tab
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") flush();
  });
}

/** Forgets what was recorded; for tests */
export function resetShownRecorder() {
  if (flushTimer) clearTimeout(flushTimer);
  flushTimer = null;
  queued.clear();
  recorded.clear();
}

/**
 * Records that an article was on screen (half visible for a second). It
 * stays unread and keeps its "New" badge; it only moves down the next time
 * the front page is put together.
 */
export function useRecordShown(
  ref: RefObject<HTMLElement | null>,
  article: { id: number; is_read: boolean; is_shown?: boolean },
  enabled = true
) {
  const skip = !enabled || article.is_read || !!article.is_shown;

  useEffect(() => {
    const element = ref.current;
    if (skip || !element || typeof IntersectionObserver === "undefined") return;

    let timer: ReturnType<typeof setTimeout> | null = null;
    const stop = () => {
      if (timer) clearTimeout(timer);
      timer = null;
    };
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            stop();
            timer = setTimeout(() => queueShown(article.id), SHOWN_AFTER_MS);
          } else {
            stop();
          }
        });
      },
      { threshold: 0.5 }
    );
    observer.observe(element);

    return () => {
      observer.disconnect();
      stop();
    };
  }, [ref, article.id, skip]);
}
