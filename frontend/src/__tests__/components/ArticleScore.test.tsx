import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import ArticleScore from "../../components/Articles/sub-components/ArticleScore";
import { buildArticle } from "../../test/mockData";

describe("ArticleScore", () => {
  it("explains a raised score in plain words, without the AI dialog", () => {
    const article = buildArticle({
      relevance_score: 0.5,
      adjusted_relevance_score: 0.56,
      score_adjustment_reason: "You opened 4 articles on a similar subject",
    });
    render(<ArticleScore article={article} />);

    expect(screen.getByText("→ 56%")).toBeInTheDocument();
    expect(
      screen.getByLabelText("You opened 4 articles on a similar subject")
    ).toBeInTheDocument();
    expect(screen.queryByTitle("Explain adjustment")).not.toBeInTheDocument();
  });

  it("offers the explanation of a lowered score", () => {
    const article = buildArticle({
      relevance_score: 0.5,
      adjusted_relevance_score: 0.3,
      score_adjustment_reason: "Similar to downvoted content",
    });
    render(<ArticleScore article={article} />);

    expect(screen.getByTitle("Explain adjustment")).toBeInTheDocument();
  });
});
