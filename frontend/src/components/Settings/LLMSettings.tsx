import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { getSetting, createOrUpdateSetting } from "../../services/api";
import { Gauge, Save } from "lucide-react";
import { useAppStatus } from "../Articles/StatusNotices";
import {
  articleCount,
  formatTokens,
  localTimeAhead,
} from "../../utils/aiUsage";

/** The reader's own AI use today and their daily limit */
function OwnAIUsage() {
  const usage = useAppStatus()?.ai_usage;
  if (!usage) return null;
  return (
    <section
      aria-labelledby="own-ai-usage"
      className="border border-newspaper-300 bg-white p-4 text-sm space-y-1"
    >
      <h3 id="own-ai-usage" className="font-semibold flex items-center gap-2">
        <Gauge className="w-4 h-4" aria-hidden="true" />
        Your AI use today
      </h3>
      <p>
        {`The AI rated ${articleCount(usage.articles_today)} for you today ` +
          `(${formatTokens(usage.tokens_today)} tokens).`}
      </p>
      {usage.daily_limit === null ? (
        <p className="text-newspaper-600">There is no daily limit.</p>
      ) : usage.limit_reached ? (
        <p role="status" className="text-amber-900 font-medium">
          Your daily limit of {articleCount(usage.daily_limit)} is reached. New
          articles wait; rating continues {localTimeAhead(usage.resets_at)}.
        </p>
      ) : (
        <p className="text-newspaper-600">
          Your daily limit is {articleCount(usage.daily_limit)}. The count
          starts again {localTimeAhead(usage.resets_at)}.
        </p>
      )}
    </section>
  );
}

export default function LLMSettings() {
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<string | null>(null); // null = not edited

  const { data: promptSetting } = useQuery({
    queryKey: ["settings", "llm_selection_prompt"],
    queryFn: () => getSetting("llm_selection_prompt"),
    retry: false,
  });

  const prompt = draft ?? promptSetting?.value ?? "";

  const saveMutation = useMutation({
    mutationFn: (value: string) =>
      createOrUpdateSetting({ key: "llm_selection_prompt", value }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      alert("Settings saved successfully!");
    },
    onError: (error) => {
      alert(`Failed to save settings: ${error.message}`);
    },
  });

  const handleSave = (e: React.FormEvent) => {
    e.preventDefault();
    saveMutation.mutate(prompt);
  };

  const defaultPrompt = `I'm interested in:
- Technology and innovation
- Science discoveries
- Business and startups
- AI and machine learning

Please select articles that match these interests and provide concise summaries.`;

  return (
    <div className="space-y-6">
      <div>
        <h2 className="newspaper-heading text-2xl mb-2">AI Content Curation</h2>
        <p className="text-sm text-newspaper-600">
          Define your interests and preferences. The AI will use this to select
          and summarize relevant articles.
        </p>
      </div>

      <OwnAIUsage />

      <form onSubmit={handleSave} className="space-y-4">
        <div>
          <label className="block text-sm font-medium mb-2">
            Your Interests & Preferences
          </label>
          <textarea
            value={prompt}
            onChange={(e) => setDraft(e.target.value)}
            className="w-full px-3 py-2 border border-newspaper-300 focus:outline-hidden focus:border-newspaper-900 font-mono text-sm"
            rows={12}
            placeholder={defaultPrompt}
          />
          <p className="text-xs text-newspaper-600 mt-2">
            Describe what topics, themes, or types of content you're interested
            in. Be specific for better results.
          </p>
        </div>

        <div className="flex gap-2">
          <button
            type="submit"
            disabled={saveMutation.isPending}
            className="flex items-center gap-2 px-4 py-2 bg-newspaper-900 text-white hover:bg-newspaper-700 transition-colors disabled:opacity-50"
          >
            <Save className="w-4 h-4" />
            {saveMutation.isPending ? "Saving..." : "Save Preferences"}
          </button>

          {prompt && (
            <button
              type="button"
              onClick={() => setDraft(defaultPrompt)}
              className="px-4 py-2 border border-newspaper-300 hover:bg-newspaper-100 transition-colors"
            >
              Reset to Default
            </button>
          )}
        </div>
      </form>

      <div className="border border-yellow-200 bg-yellow-50 p-4">
        <h4 className="font-semibold text-yellow-900 mb-2">Note</h4>
        <p className="text-sm text-yellow-800">
          AI processing uses OpenAI's API, or the OpenAI-compatible provider set
          in the backend environment variables. Make sure you have configured
          your API key there. Processing large numbers of articles may incur API
          costs.
        </p>
      </div>
    </div>
  );
}
