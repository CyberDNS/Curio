import { describe, it, expect, vi, afterEach } from "vitest";
import ArticleLayoutView from "../../components/Articles/ArticleLayoutView";
import { cardSizes } from "../../components/Articles/cardSizes";
import type { ArticleCardSize } from "../../components/Articles/types";
import { renderPage } from "../../test/render";
import { mockApiDefaults } from "../../test/apiMock";
import { buildArticle } from "../../test/mockData";

vi.mock("../../services/api");
vi.mock("../../contexts/AuthContext", async () => (await import("../../test/apiMock")).loggedInAuth);

const RANK: Record<ArticleCardSize, number> = { hero: 3, large: 2, medium: 1, small: 0 };

/** A page as the edition lists it, most important first */
const page = (count: number) =>
  Array.from({ length: count }, (_, i) =>
    buildArticle({
      id: i + 1,
      llm_title: `Story ${i + 1}`,
      // Ratings that would have mixed up the sizes when they decided them
      relevance_score: i % 2 ? 0.95 : 0.3,
    })
  );

function renderedSizes(count: number) {
  mockApiDefaults();
  const { container, unmount } = renderPage(<ArticleLayoutView articles={page(count)} />);
  const sizes = Array.from(container.querySelectorAll(".newspaper-grid > div")).map(
    (el) => el.className.replace("article-", "") as ArticleCardSize
  );
  unmount();
  return sizes;
}

afterEach(() => {
  vi.useRealTimers();
});

describe("card sizes", () => {
  it.each([1, 2, 3, 5, 8, 13, 24, 40])(
    "never gives a story a smaller card than one after it (%i stories)",
    (count) => {
      const sizes = cardSizes(count);
      expect(sizes).toHaveLength(count);
      expect(sizes[0]).toBe("hero");
      expect(sizes.filter((s) => s === "hero")).toHaveLength(1);
      for (let i = 1; i < count; i++) {
        expect(RANK[sizes[i]]).toBeLessThanOrEqual(RANK[sizes[i - 1]]);
      }
    }
  );

  it("keeps about today's mix of sizes", () => {
    const sizes = cardSizes(20);
    const count = (size: ArticleCardSize) => sizes.filter((s) => s === size).length;
    expect(count("hero")).toBe(1);
    expect(count("large")).toBe(4);
    expect(count("medium")).toBe(9);
    expect(count("small")).toBe(6);
  });

  it("leads the page with the first story and sizes by position", () => {
    const sizes = renderedSizes(10);
    expect(sizes).toEqual(cardSizes(10));
    expect(sizes[0]).toBe("hero");
  });

  it("gives the same list the same layout on every render and every day", () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-03-01T08:00:00Z"));
    const first = renderedSizes(12);
    const again = renderedSizes(12);
    vi.setSystemTime(new Date("2026-11-17T21:30:00Z"));
    const otherDay = renderedSizes(12);
    expect(again).toEqual(first);
    expect(otherDay).toEqual(first);
  });
});
