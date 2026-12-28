import type { ArticleCardSize } from "./types";

/** Share of a page's cards, after the lead, that are large */
const LARGE_SHARE = 0.2;
/** Cards from this share of the page on are small */
const SMALL_FROM_SHARE = 0.7;

/**
 * The card size of each story on a page of `count` stories.
 *
 * The edition lists its stories most important first, so the size follows
 * the position: the first story is the lead headline, about a fifth of the
 * rest are large, then medium, and the tail is small. A card is never larger
 * than one before it. Nothing else goes in, no chance and no date: the same
 * list always gets the same layout.
 */
export function cardSizes(count: number): ArticleCardSize[] {
  const large = Math.ceil((count - 1) * LARGE_SHARE);
  const smallFrom = Math.max(1 + large, Math.ceil(count * SMALL_FROM_SHARE));
  return Array.from({ length: count }, (_, index) => {
    if (index === 0) return "hero";
    if (index <= large) return "large";
    if (index < smallFrom) return "medium";
    return "small";
  });
}
