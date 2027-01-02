import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Eye, Loader2 } from "lucide-react";
import { createFeed, getTopicOptions, previewTopic } from "../../services/api";
import type { Feed, TopicOptions, TopicPreview, TopicRequest } from "../../types";
import { timeAgo } from "../../utils/serverTime";

export function useTopicOptions() {
  return useQuery({
    queryKey: ["topic-options"],
    queryFn: getTopicOptions,
    staleTime: Infinity,
  });
}

/** "climbing · German · Luxembourg · reuters.com" */
export function topicSummary(feed: Feed, options?: TopicOptions): string {
  const name = (list: { code: string; name: string }[] | undefined, code?: string | null) =>
    code ? (list?.find((c) => c.code === code)?.name ?? code.toUpperCase()) : null;
  return [
    feed.topic_words,
    name(options?.languages, feed.topic_language) ?? "Any language",
    name(options?.regions, feed.topic_region),
    feed.topic_site,
  ]
    .filter(Boolean)
    .join(" · ");
}

const inputClass =
  "w-full px-3 py-2 border border-newspaper-300 bg-white focus:outline-hidden focus:border-newspaper-900";

/** The fields of a topic, shared by the add and the edit form */
export function TopicFields({
  value,
  onChange,
  options,
}: {
  value: TopicRequest;
  onChange: (value: TopicRequest) => void;
  options?: TopicOptions;
}) {
  return (
    <div className="space-y-4">
      <div>
        <label htmlFor="topic-words" className="block text-sm font-medium mb-1">
          Search words *
        </label>
        <input
          id="topic-words"
          type="text"
          value={value.words}
          onChange={(e) => onChange({ ...value, words: e.target.value })}
          className={inputClass}
          placeholder={'climbing, or "Luxembourg politics"'}
          required
        />
      </div>
      <div className="grid gap-4 sm:grid-cols-3">
        <div>
          <label htmlFor="topic-language" className="block text-sm font-medium mb-1">
            Language
          </label>
          <select
            id="topic-language"
            value={value.language ?? ""}
            onChange={(e) => onChange({ ...value, language: e.target.value || null })}
            className={inputClass}
          >
            <option value="">Any language</option>
            {options?.languages.map((l) => (
              <option key={l.code} value={l.code}>
                {l.name}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="topic-region" className="block text-sm font-medium mb-1">
            Region
          </label>
          <select
            id="topic-region"
            value={value.region ?? ""}
            onChange={(e) => onChange({ ...value, region: e.target.value || null })}
            className={inputClass}
          >
            <option value="">Any region</option>
            {options?.regions.map((r) => (
              <option key={r.code} value={r.code}>
                {r.name}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="topic-site" className="block text-sm font-medium mb-1">
            Only from site
          </label>
          <input
            id="topic-site"
            type="text"
            inputMode="url"
            value={value.site ?? ""}
            onChange={(e) => onChange({ ...value, site: e.target.value || null })}
            className={inputClass}
            placeholder="reuters.com"
          />
        </div>
      </div>
    </div>
  );
}

/** Who receives the search words: shown wherever a topic is entered */
export function SearchServiceNote({ options }: { options?: TopicOptions }) {
  if (!options?.service) return null;
  return (
    <p className="text-xs text-newspaper-600">
      The search words, language, region and site are sent to{" "}
      <a
        href={options.service.url}
        target="_blank"
        rel="noopener noreferrer"
        className="underline"
      >
        {options.service.name}
      </a>
      , the news search of this Curio. Each topic brings at most{" "}
      {options.daily_articles} new articles a day.
    </p>
  );
}

// After this long, a preview says that Curio is still searching
const STILL_SEARCHING_AFTER_MS = 5000;

const PREVIEW_TONE: Record<TopicPreview["status"], string> = {
  found: "border-newspaper-300 bg-white",
  nothing_found: "border-newspaper-300 bg-white",
  busy: "border-amber-300 bg-amber-50 text-amber-900",
  unreachable: "border-amber-300 bg-amber-50 text-amber-900",
  failed: "border-amber-300 bg-amber-50 text-amber-900",
  refused: "border-red-200 bg-red-50 text-red-800",
};

function PreviewList({ preview }: { preview: TopicPreview }) {
  return (
    <div className={`border p-3 ${PREVIEW_TONE[preview.status] ?? PREVIEW_TONE.failed}`}>
      <p className="text-sm font-medium flex items-center gap-2" role="status">
        {preview.message}
        {preview.already_added && (
          <span className="inline-flex items-center gap-1 text-xs text-green-700">
            <Check className="w-3 h-3" />
            Already followed
          </span>
        )}
      </p>
      {preview.articles.length > 0 && (
        <ul className="mt-2 space-y-1 text-sm">
          {preview.articles.map((article) => (
            <li key={article.link} className="flex flex-wrap gap-x-2">
              <span className="min-w-0 truncate">{article.title}</span>
              <span className="shrink-0 text-xs text-newspaper-500">
                {article.publisher}
                {article.published_date && ` · ${timeAgo(article.published_date)}`}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export default function TopicForm({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient();
  const { data: options, isLoading } = useTopicOptions();
  const [topic, setTopic] = useState<TopicRequest | null>(null);
  const [preview, setPreview] = useState<TopicPreview | null>(null);
  // Until the reader changes it, the language is their story language
  const value: TopicRequest = topic ?? {
    words: "",
    language: options?.default_language ?? null,
    region: null,
    site: null,
  };
  const change = (next: TopicRequest) => {
    setTopic(next);
    setPreview(null);
  };

  const previewMutation = useMutation({
    mutationFn: previewTopic,
    onSuccess: setPreview,
  });
  // A busy search service makes Curio wait for its turn: say so
  const [stillSearching, setStillSearching] = useState(false);
  const searching = previewMutation.isPending;
  useEffect(() => {
    if (!searching) return;
    const timer = setTimeout(() => setStillSearching(true), STILL_SEARCHING_AFTER_MS);
    return () => clearTimeout(timer);
  }, [searching]);
  // Following needs a preview, unless the preview itself could not be done;
  // only search words the service refuses cannot be followed
  const canFollow =
    (!!preview || previewMutation.isError) &&
    preview?.status !== "refused" &&
    !preview?.already_added;
  const addMutation = useMutation({
    mutationFn: () =>
      createFeed({
        source_type: "topic",
        topic_words: value.words.trim(),
        topic_language: value.language,
        topic_region: value.region,
        topic_site: value.site,
      }),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["feeds"] });
      queryClient.invalidateQueries({ queryKey: ["status"] });
    },
    onSuccess: onClose,
  });

  if (isLoading) {
    return <Loader2 className="w-5 h-5 animate-spin" />;
  }
  if (!options?.service) {
    return (
      <p className="p-3 bg-newspaper-100 border border-newspaper-300 text-sm" role="status">
        Topics are switched off on this server.
      </p>
    );
  }

  const handlePreview = (e: React.FormEvent) => {
    e.preventDefault();
    if (value.words.trim()) {
      setPreview(null);
      setStillSearching(false);
      previewMutation.mutate({ ...value, words: value.words.trim() });
    }
  };

  return (
    <form onSubmit={handlePreview} className="space-y-4">
      <TopicFields value={value} onChange={change} options={options} />
      <SearchServiceNote options={options} />
      {previewMutation.isError && (
        <p className="p-3 bg-red-50 border border-red-200 text-sm text-red-800" role="alert">
          The preview failed: {previewMutation.error.message}
        </p>
      )}
      {searching && stillSearching && (
        <p className="text-sm text-newspaper-600" role="status">
          Still searching. {options.service.name} can be slow, and when it asks to
          search less often, Curio waits for its turn and tries again.
        </p>
      )}
      {preview && <PreviewList preview={preview} />}
      {addMutation.isError && (
        <p className="text-sm text-red-800" role="alert">
          Adding failed: {addMutation.error.message}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <button
          type="submit"
          disabled={previewMutation.isPending || !value.words.trim()}
          className="flex items-center gap-2 px-4 py-2 border border-newspaper-900 hover:bg-newspaper-100 transition-colors disabled:opacity-50"
        >
          {previewMutation.isPending ? (
            <Loader2 className="w-4 h-4 animate-spin" />
          ) : (
            <Eye className="w-4 h-4" />
          )}
          {previewMutation.isPending ? "Searching..." : "Preview"}
        </button>
        <button
          type="button"
          onClick={() => addMutation.mutate()}
          disabled={!canFollow || addMutation.isPending}
          title={
            preview?.status === "refused"
              ? "Change the search words first"
              : preview || previewMutation.isError
                ? undefined
                : "Preview the topic first"
          }
          className="px-4 py-2 bg-newspaper-900 text-white hover:bg-newspaper-700 transition-colors disabled:opacity-50"
        >
          {addMutation.isPending ? "Adding..." : "Follow topic"}
        </button>
        <button
          type="button"
          onClick={onClose}
          className="px-4 py-2 border border-newspaper-300 hover:bg-newspaper-100 transition-colors"
        >
          Cancel
        </button>
      </div>
    </form>
  );
}
