import { describe, it, expect, beforeAll, afterAll, afterEach, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import ArticleMeta from "../../components/Articles/sub-components/ArticleMeta";
import { timeAgo } from "../../utils/serverTime";
import { mockArticle } from "../../test/mockData";

// Publication times are UTC; a browser east of UTC must not see them as newer
const NOW = new Date("2026-06-15T12:00:00Z");
let originalTz: string | undefined;

beforeAll(() => {
  originalTz = process.env.TZ;
  process.env.TZ = "Europe/Berlin";
});

afterAll(() => {
  process.env.TZ = originalTz;
});

afterEach(() => {
  vi.useRealTimers();
});

describe("publication time", () => {
  it.each([
    ["with a UTC marker", "2026-06-15T09:00:00Z"],
    ["with an offset", "2026-06-15T11:00:00+02:00"],
    ["without a marker", "2026-06-15T09:00:00"],
  ])("reads a time %s as UTC", (_, value) => {
    vi.useFakeTimers({ now: NOW });
    expect(timeAgo(value)).toBe("about 3 hours ago");
  });

  it("shows how long ago the article was published", () => {
    vi.useFakeTimers({ now: NOW });
    render(
      <ArticleMeta
        article={{ ...mockArticle, published_date: "2026-06-15T09:00:00" }}
      />
    );
    expect(screen.getByText(/about 3 hours ago/)).toBeInTheDocument();
  });
});
