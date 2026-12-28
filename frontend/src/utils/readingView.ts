import { useSyncExternalStore } from "react";

/**
 * Curio's reading view, for a newsletter issue that is one long text (it has
 * no page at a source) or an email that is waiting for the reader's approval.
 * A small store, so that any article link can open the one dialog in the layout.
 */
export type ReadingTarget =
  | { kind: "article"; id: number }
  | { kind: "waiting"; id: number };

/** Internal link of a newsletter issue that opens in the reading view */
export const READING_LINK_PREFIX = "newsletter:";

export const isReadingLink = (link: string | null | undefined): boolean =>
  !!link && link.startsWith(READING_LINK_PREFIX);

let current: ReadingTarget | null = null;
const listeners = new Set<() => void>();

function emit() {
  listeners.forEach((listener) => listener());
}

export function openReading(target: ReadingTarget) {
  current = target;
  emit();
}

export function closeReading() {
  current = null;
  emit();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function useReadingTarget(): ReadingTarget | null {
  return useSyncExternalStore(subscribe, () => current);
}

/**
 * The email's HTML (already sanitised by the server) as a document for the
 * sandboxed frame: images only through Curio's image proxy, links in a new
 * tab without a referrer, and a policy that blocks everything else.
 */
export function readingDocument(
  html: string,
  proxied: (url: string) => string | null
): string {
  const doc = new DOMParser().parseFromString(
    `<!doctype html><html><body>${html}</body></html>`,
    "text/html"
  );
  doc
    .querySelectorAll("script, style, link, meta, iframe, object, embed, form, base")
    .forEach((node) => node.remove());
  doc.querySelectorAll("*").forEach((node) => {
    for (const attr of Array.from(node.attributes)) {
      if (attr.name.startsWith("on") || attr.name === "style" || attr.name === "srcset") {
        node.removeAttribute(attr.name);
      }
    }
  });
  doc.querySelectorAll("img").forEach((img) => {
    const original = img.getAttribute("data-src");
    img.removeAttribute("src");
    img.removeAttribute("data-src");
    const src = original ? proxied(original) : null;
    if (src) img.setAttribute("src", src);
    else img.remove();
  });
  doc.querySelectorAll("a").forEach((a) => {
    const href = a.getAttribute("href") ?? "";
    if (!/^(https?:|mailto:)/i.test(href)) a.removeAttribute("href");
    a.setAttribute("target", "_blank");
    a.setAttribute("rel", "noopener noreferrer");
  });

  const imageOrigin = new URL(proxied("https://x.invalid/") ?? "/", window.location.href)
    .origin;
  const policy = `default-src 'none'; img-src ${imageOrigin}; style-src 'unsafe-inline'`;
  const style = `body{font-family:Georgia,serif;line-height:1.6;color:#1a1a1a;max-width:680px;margin:0 auto;padding:16px;word-wrap:break-word}
img{max-width:100%;height:auto}table{max-width:100%;border-collapse:collapse}a{color:#1d4ed8}`;
  return `<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${policy}">
<meta name="referrer" content="no-referrer">
<base target="_blank">
<style>${style}</style></head><body>${doc.body.innerHTML}</body></html>`;
}
