/** Helpers for the feed list (OPML file): kept out of the api module, which
 * tests replace as a whole. */

// The server refuses larger files; a feed list is far smaller
export const MAX_FEED_LIST_BYTES = 1024 * 1024;

/** Hand a file to the browser as a download */
export function saveFile(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

/** The server's explanation of a refused request, or a general one */
export function serverMessage(error: unknown, fallback: string): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })
    ?.response?.data?.detail;
  return typeof detail === "string" ? detail : fallback;
}

export interface LeftOut {
  personal: number;
  newsletters: number;
  topics: number;
  news_sitemaps: number;
}

function counted(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** One sentence on what an export leaves out, or null when it leaves out nothing */
export function leftOutSentence(summary: LeftOut): string | null {
  const parts = [
    summary.personal &&
      counted(summary.personal, "personal address", "personal addresses"),
    summary.newsletters &&
      counted(summary.newsletters, "newsletter", "newsletters"),
    summary.topics && counted(summary.topics, "topic", "topics"),
    summary.news_sitemaps &&
      counted(summary.news_sitemaps, "news sitemap", "news sitemaps"),
  ].filter((part): part is string => !!part);
  if (parts.length === 0) return null;
  const list =
    parts.length === 1
      ? parts[0]
      : `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}`;
  return `The export leaves out your ${list}, because other RSS readers cannot use them.`;
}
