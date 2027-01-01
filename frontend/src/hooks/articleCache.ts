import type { QueryClient } from "@tanstack/react-query";
import type { Article } from "../types";

/** Query keys whose data are lists of articles shown on a page */
const ARTICLE_LISTS = [["newspaper", "articles"], ["articles"], ["relatedArticles"]];

/**
 * Changes one article in every cached article list, in place. The open
 * front page then shows the new state (read, dismissed, voted) without being
 * fetched again, so nothing on it moves.
 */
export function patchArticleInCaches(
  queryClient: QueryClient,
  id: number,
  patch: Partial<Article>
) {
  for (const queryKey of ARTICLE_LISTS) {
    queryClient.setQueriesData({ queryKey }, (data: unknown) =>
      Array.isArray(data)
        ? data.map((item: Article) =>
            item && item.id === id ? { ...item, ...patch } : item
          )
        : data
    );
  }
  // Lists not on screen fetch again the next time they are opened
  queryClient.invalidateQueries({ queryKey: ["articles"], refetchType: "none" });
}

/** The menu's counts of stories not yet seen, per section */
export const MENU_COUNTS_KEY = ["unreadCounts"];

/**
 * Asks the menu for its counts again, after the server recorded that an
 * article was seen, opened, dismissed or brought back, or after the page was
 * put together again. Only the counts are fetched: the open page stays.
 */
export function refreshMenuCounts(queryClient: QueryClient) {
  queryClient.invalidateQueries({ queryKey: MENU_COUNTS_KEY, exact: true });
}
