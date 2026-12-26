import { describe, it, expect } from "vitest";
import { cosineSimilarity } from "../../components/AllArticles/cosineSimilarity";
import {
  articleScore,
  articleStats,
  filterArticles,
  newspaperAppearances,
} from "../../components/AllArticles/articleFilters";
import { buildArticle } from "../../test/mockData";

describe("cosineSimilarity", () => {
  it("is 1 for the same direction and 0 for orthogonal vectors", () => {
    expect(cosineSimilarity([1, 2, 3], [2, 4, 6])).toBeCloseTo(1);
    expect(cosineSimilarity([1, 0], [0, 1])).toBe(0);
  });

  it("is -1 for opposite vectors", () => {
    expect(cosineSimilarity([1, 1], [-1, -1])).toBeCloseTo(-1);
  });

  it("computes the angle between two vectors", () => {
    expect(cosineSimilarity([1, 0], [0.6, 0.8])).toBeCloseTo(0.6);
  });

  it("is 0 when the vectors cannot be compared", () => {
    expect(cosineSimilarity([1, 2], [1, 2, 3])).toBe(0);
    expect(cosineSimilarity([0, 0], [1, 1])).toBe(0);
  });
});

describe("All Articles filters", () => {
  const processed = buildArticle({ summary: "s", relevance_score: 0.4 });
  const selected = buildArticle({ summary: "s", relevance_score: 0.6 });
  const pending = buildArticle({ summary: null, relevance_score: 0 });
  const duplicate = buildArticle({ summary: "s", relevance_score: 0.1, is_duplicate: true });
  const all = [processed, selected, pending, duplicate];

  it("filters by status", () => {
    expect(filterArticles(all, "all")).toEqual(all);
    expect(filterArticles(all, "processed")).toEqual([processed, selected, duplicate]);
    expect(filterArticles(all, "unprocessed")).toEqual([pending]);
    expect(filterArticles(all, "selected")).toEqual([selected]);
    expect(filterArticles(all, "unselected")).toEqual([processed, duplicate]);
    expect(filterArticles(all, "duplicates")).toEqual([duplicate]);
  });

  it("counts the articles", () => {
    expect(articleStats(all)).toEqual({
      total: 4,
      processed: 3,
      unprocessed: 1,
      selected: 1,
      duplicates: 1,
    });
  });

  it("uses the adjusted score only when it differs", () => {
    expect(
      articleScore(buildArticle({ relevance_score: 0.8, adjusted_relevance_score: 0.3 }))
    ).toEqual({ hasAdjustment: true, displayScore: 0.3 });
    expect(
      articleScore(buildArticle({ relevance_score: 0.8, adjusted_relevance_score: 0.8 }))
    ).toEqual({ hasAdjustment: false, displayScore: 0.8 });
    expect(
      articleScore(buildArticle({ relevance_score: 0.8, adjusted_relevance_score: null }))
    ).toEqual({ hasAdjustment: false, displayScore: 0.8 });
  });

  it("lists newspaper appearances newest first", () => {
    const article = buildArticle({
      newspaper_appearances: { "2026-12-01": "science", "2026-12-03": "today" },
    });
    expect(newspaperAppearances(article)).toEqual([
      { date: "2026-12-03", formattedDate: "Dec 3", sectionName: "Today" },
      { date: "2026-12-01", formattedDate: "Dec 1", sectionName: "science" },
    ]);
    expect(newspaperAppearances(buildArticle({ newspaper_appearances: null }))).toEqual([]);
  });
});
