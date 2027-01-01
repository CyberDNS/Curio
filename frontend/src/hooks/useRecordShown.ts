import { useEffect, type RefObject } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { markArticlesShown, markArticlesShownOnLeave } from "../services/api";
import { patchArticleInCaches, refreshMenuCounts } from "./articleCache";

/** How long an article must be on screen before it counts as shown */
export const SHOWN_AFTER_MS = 1000;
/** Shown articles are sent together, so a scroll sends one call, not dozens */
export const SHOWN_BATCH_MS = 2000;

const queued = new Set<number>();
const recorded = new Set<number>();
let flushTimer: ReturnType<typeof setTimeout> | null = null;
/** The cache of the page that is recording; batches go out without a component */
let client: QueryClient | null = null;

function flush(leaving = false) {
  if (flushTimer) {
    clearTimeout(flushTimer);
    flushTimer = null;
  }
  if (queued.size === 0) return;
  const ids = [...queued];
  queued.clear();
  const send = leaving ? markArticlesShownOnLeave : markArticlesShown;
  send(ids).then(
    () => {
      // The server holds them as seen: only now the open page drops "New",
      // in place
      const queryClient = client;
      if (queryClient) {
        ids.forEach((id) => patchArticleInCaches(queryClient, id, { is_shown: true }));
        // The menu's dot follows at once, not with its next timed check
        refreshMenuCounts(queryClient);
      }
    },
    () => {
      // Not worth bothering the reader: they stay unshown and are sent again
      ids.forEach((id) => recorded.delete(id));
    }
  );
}

function queueShown(id: number) {
  if (recorded.has(id)) return;
  recorded.add(id);
  queued.add(id);
  flushTimer ??= setTimeout(() => flush(), SHOWN_BATCH_MS);
}

if (typeof document !== "undefined") {
  // Send what is waiting before the reader leaves the tab, with a request
  // that survives a reload or close
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") flush(true);
  });
  window.addEventListener("pagehide", () => flush(true));
}

/** Forgets what was recorded; for tests */
export function resetShownRecorder() {
  if (flushTimer) clearTimeout(flushTimer);
  flushTimer = null;
  queued.clear();
  recorded.clear();
  client = null;
}

/** Whether enough of an article is on screen to be noticed: half of it, or
 * for a card taller than the screen, half of the screen */
function isNoticed(entry: IntersectionObserverEntry): boolean {
  if (!entry.isIntersecting) return false;
  if (entry.intersectionRatio >= 0.5) return true;
  const screen = entry.rootBounds?.height ?? window.innerHeight;
  return screen > 0 && entry.intersectionRect.height >= screen / 2;
}

const THRESHOLDS = [0, 0.1, 0.2, 0.3, 0.4, 0.5];

/**
 * Records that an article was seen (noticed on screen for a second). It
 * stays unread. Once the server has it, the cached article turns seen, so its
 * "New" badge fades out in place and nothing else on the page changes; the
 * next time the front page is put together it leaves it for its section.
 */
export function useRecordShown(
  ref: RefObject<HTMLElement | null>,
  article: { id: number; is_read: boolean; is_shown?: boolean },
  enabled = true
) {
  const queryClient = useQueryClient();
  const skip = !enabled || article.is_read || !!article.is_shown;

  useEffect(() => {
    const element = ref.current;
    if (skip || !element || typeof IntersectionObserver === "undefined") return;

    client = queryClient;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const stop = () => {
      if (timer) clearTimeout(timer);
      timer = null;
    };
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (isNoticed(entry)) {
            // Already counting: a scroll within the card does not restart it
            timer ??= setTimeout(() => queueShown(article.id), SHOWN_AFTER_MS);
          } else {
            stop();
          }
        });
      },
      { threshold: THRESHOLDS }
    );
    observer.observe(element);

    return () => {
      observer.disconnect();
      stop();
    };
  }, [ref, article.id, skip, queryClient]);
}
