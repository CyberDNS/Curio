import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, Search, Rss, Newspaper, Check, Hash } from "lucide-react";
import { discoverSources, createFeed } from "../../services/api";
import type { DiscoverResult, SourceOffer } from "../../types";
import { timeAgo } from "../../utils/serverTime";
import TopicForm from "./TopicForm";

const KINDS = {
  rss: { icon: Rss, label: "Feed" },
  news_sitemap: { icon: Newspaper, label: "News sitemap" },
  topic: { icon: Hash, label: "Topic" },
};

export function SourceKind({ kind }: { kind?: string }) {
  const { icon: Icon, label } = KINDS[kind as keyof typeof KINDS] ?? KINDS.rss;
  return (
    <span className="inline-flex items-center gap-1 px-1.5 py-0.5 text-xs border border-newspaper-300 text-newspaper-700 bg-newspaper-50">
      <Icon className="w-3 h-3" />
      {label}
    </span>
  );
}

export function OfferItem({
  offer,
  checked,
  onToggle,
}: {
  offer: SourceOffer;
  checked: boolean;
  onToggle: () => void;
}) {
  return (
    <li className="border border-newspaper-300 bg-white p-3">
      <label className="flex items-start gap-3 cursor-pointer">
        <input
          type="checkbox"
          className="w-4 h-4 mt-1"
          checked={offer.already_added || checked}
          disabled={offer.already_added}
          onChange={onToggle}
          aria-label={`Add ${offer.title}`}
        />
        <div className="flex-1 min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold">{offer.title}</span>
            <SourceKind kind={offer.kind} />
            {offer.already_added && (
              <span className="inline-flex items-center gap-1 text-xs text-green-700">
                <Check className="w-3 h-3" />
                Already added
              </span>
            )}
          </div>
          <p className="text-xs text-newspaper-600 truncate">{offer.url}</p>
          <p className="text-xs text-newspaper-600">
            {offer.article_count === 1
              ? "1 article"
              : `${offer.article_count} articles`}
          </p>
          {offer.latest.length > 0 && (
            <ul className="mt-2 space-y-0.5 text-sm">
              {offer.latest.map((article) => (
                <li key={article.link} className="flex gap-2">
                  <span className="truncate">{article.title}</span>
                  {article.published_date && (
                    <span className="shrink-0 text-xs text-newspaper-500">
                      {timeAgo(article.published_date)}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      </label>
    </li>
  );
}

type Mode = "site" | "topic";

export default function AddSourceForm({ onClose }: { onClose: () => void }) {
  const [mode, setMode] = useState<Mode>("site");
  const tab = (value: Mode, label: string) => (
    <button
      type="button"
      role="tab"
      aria-selected={mode === value}
      onClick={() => setMode(value)}
      className={`px-4 py-2 text-sm border-b-2 transition-colors ${
        mode === value
          ? "border-newspaper-900 font-semibold"
          : "border-transparent text-newspaper-600 hover:text-newspaper-900"
      }`}
    >
      {label}
    </button>
  );
  return (
    <div className="border border-newspaper-300 p-4 bg-newspaper-50">
      <h3 className="font-semibold mb-2">Add a Source</h3>
      <div role="tablist" className="flex gap-2 mb-4 border-b border-newspaper-300">
        {tab("site", "Site or feed")}
        {tab("topic", "Topic")}
      </div>
      {mode === "site" ? (
        <SiteSourceForm onClose={onClose} />
      ) : (
        <div className="space-y-2">
          <p className="text-xs text-newspaper-600">
            Follow a subject across news sites, without a feed of its own.
          </p>
          <TopicForm onClose={onClose} />
        </div>
      )}
    </div>
  );
}

function SiteSourceForm({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient();
  const [address, setAddress] = useState("");
  const [sourceTitle, setSourceTitle] = useState("");
  const [result, setResult] = useState<DiscoverResult | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());

  const discoverMutation = useMutation({
    mutationFn: discoverSources,
    onSuccess: (found) => {
      setResult(found);
      const open = found.offers.filter((o) => !o.already_added);
      // A single source is what the user asked for; several are a choice
      setSelected(new Set(open.length === 1 ? [open[0].url] : []));
    },
  });

  const addMutation = useMutation({
    mutationFn: async (offers: SourceOffer[]) => {
      for (const offer of offers) {
        await createFeed({
          url: offer.url,
          source_type: offer.kind,
          // The name Curio found, until the feed gives its own
          ...(offer.title ? { title: offer.title } : {}),
          ...(sourceTitle ? { source_title: sourceTitle } : {}),
        });
      }
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["feeds"] });
      // The front page says at once that the new articles are on their way
      queryClient.invalidateQueries({ queryKey: ["status"] });
    },
    onSuccess: onClose,
  });

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    if (address.trim()) {
      setResult(null);
      discoverMutation.mutate(address.trim());
    }
  };

  const toggle = (url: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(url)) {
        next.delete(url);
      } else {
        next.add(url);
      }
      return next;
    });

  const chosen =
    result?.offers.filter((o) => !o.already_added && selected.has(o.url)) ?? [];

  return (
    <div>
      <form onSubmit={handleSearch} className="space-y-4">
        <div>
          <label
            htmlFor="source-address"
            className="block text-sm font-medium mb-1"
          >
            Site or feed address *
          </label>
          <div className="flex gap-2">
            <input
              id="source-address"
              type="text"
              inputMode="url"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              className="flex-1 min-w-0 px-3 py-2 border border-newspaper-300 focus:outline-hidden focus:border-newspaper-900"
              placeholder="example.com or https://example.com/feed.xml"
              required
            />
            <button
              type="submit"
              disabled={discoverMutation.isPending}
              className="flex items-center gap-2 px-4 py-2 bg-newspaper-900 text-white hover:bg-newspaper-700 transition-colors disabled:opacity-50"
            >
              {discoverMutation.isPending ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <Search className="w-4 h-4" />
              )}
              {discoverMutation.isPending ? "Searching..." : "Find sources"}
            </button>
          </div>
          <p className="text-xs text-newspaper-600 mt-1">
            Enter a site's address and Curio looks for its feeds and news lists,
            or enter a feed address directly.
          </p>
        </div>
      </form>

      {discoverMutation.isError && (
        <p
          className="mt-4 p-3 bg-red-50 border border-red-200 text-sm text-red-800"
          role="alert"
        >
          The search failed: {discoverMutation.error.message}
        </p>
      )}

      {result && result.status !== "found" && (
        <p
          className="mt-4 p-3 bg-newspaper-100 border border-newspaper-300 text-sm text-newspaper-800"
          role="status"
        >
          {result.message}
        </p>
      )}

      {result && result.offers.length > 0 && (
        <div className="mt-4 space-y-4">
          <p className="text-sm font-medium">
            {result.offers.length === 1
              ? "Found 1 source:"
              : `Found ${result.offers.length} sources. Choose the ones to add:`}
          </p>
          <ul className="space-y-2">
            {result.offers.map((offer) => (
              <OfferItem
                key={offer.url}
                offer={offer}
                checked={selected.has(offer.url)}
                onToggle={() => toggle(offer.url)}
              />
            ))}
          </ul>
          <div>
            <label
              htmlFor="source-title"
              className="block text-sm font-medium mb-1"
            >
              Source Title
            </label>
            <input
              id="source-title"
              type="text"
              value={sourceTitle}
              onChange={(e) => setSourceTitle(e.target.value)}
              className="w-full px-3 py-2 border border-newspaper-300 focus:outline-hidden focus:border-newspaper-900"
              placeholder="New York Times"
            />
            <p className="text-xs text-newspaper-600 mt-1">
              Display name for this source (shown in newspaper)
            </p>
          </div>
          {addMutation.isError && (
            <p className="text-sm text-red-800" role="alert">
              Adding failed: {addMutation.error.message}
            </p>
          )}
        </div>
      )}

      <div className="flex gap-2 mt-4">
        {result && result.offers.length > 0 && (
          <button
            type="button"
            onClick={() => addMutation.mutate(chosen)}
            disabled={chosen.length === 0 || addMutation.isPending}
            className="px-4 py-2 bg-newspaper-900 text-white hover:bg-newspaper-700 transition-colors disabled:opacity-50"
          >
            {addMutation.isPending
              ? "Adding..."
              : chosen.length > 1
                ? `Add ${chosen.length} sources`
                : "Add source"}
          </button>
        )}
        <button
          type="button"
          onClick={onClose}
          className="px-4 py-2 border border-newspaper-300 hover:bg-newspaper-100 transition-colors"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}
