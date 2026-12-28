import { describe, it, expect, beforeEach, vi } from "vitest";
import { screen } from "@testing-library/react";
import LLMSettings from "../../components/Settings/LLMSettings";
import * as api from "../../services/api";
import { renderPage } from "../../test/render";
import type { AppStatus, OwnAIUsage } from "../../types";

vi.mock("../../services/api");
vi.mock("../../contexts/AuthContext", () => ({
  useAuth: () => ({ user: { id: 1, is_admin: false } }),
}));

const status = (ai_usage: OwnAIUsage): AppStatus => ({
  waiting_articles: 0,
  failing_feeds: 0,
  ratings_delayed: false,
  operator: null,
  version: "1.10.0",
  ai_usage,
});

const usage: OwnAIUsage = {
  articles_today: 7,
  tokens_today: 4200,
  daily_limit: null,
  limit_reached: false,
  resets_at: new Date(Date.now() + 3600000).toISOString(),
};

describe("Own AI use under AI Settings", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getSetting).mockResolvedValue({
      id: 1,
      key: "llm_selection_prompt",
      value: "",
    } as Awaited<ReturnType<typeof api.getSetting>>);
  });

  it("shows today's use without a limit", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(status(usage));
    renderPage(<LLMSettings />);
    expect(
      await screen.findByText("The AI rated 7 articles for you today (4.2K tokens).")
    ).toBeInTheDocument();
    expect(screen.getByText("There is no daily limit.")).toBeInTheDocument();
  });

  it("shows the limit", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(status({ ...usage, daily_limit: 20 }));
    renderPage(<LLMSettings />);
    expect(
      await screen.findByText(/Your daily limit is 20 articles/)
    ).toBeInTheDocument();
  });

  it("says when the limit is reached and when rating continues", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(
      status({ ...usage, articles_today: 20, daily_limit: 20, limit_reached: true })
    );
    renderPage(<LLMSettings />);
    expect(
      await screen.findByText(
        /Your daily limit of 20 articles is reached. New articles wait; rating continues (today|tomorrow) at \d\d:\d\d\./
      )
    ).toBeInTheDocument();
  });
});
