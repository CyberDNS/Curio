import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { importFeedList, previewFeedList } from "../../services/api";
import { MAX_FEED_LIST_BYTES, serverMessage } from "../../utils/feedList";
import type { FeedListImportResult, ListedSource } from "../../types";

function sources(count: number) {
  return count === 1 ? "1 source" : `${count} sources`;
}

function SourceLine({ source }: { source: ListedSource }) {
  return (
    <>
      <span className="font-medium">{source.name}</span>
      <span className="block text-xs text-newspaper-600 break-all">
        {source.url}
      </span>
    </>
  );
}

/** Sources of the file that are not added, with why */
function LeftOutList({
  title,
  items,
  showReason,
}: {
  title: string;
  items: ListedSource[];
  showReason: boolean;
}) {
  if (items.length === 0) return null;
  return (
    <section>
      <h4 className="text-sm font-semibold mb-1">
        {title} ({items.length})
      </h4>
      <ul className="space-y-1 text-sm text-newspaper-700">
        {items.map((source, index) => (
          <li key={`${source.url}-${index}`} className="py-1">
            <SourceLine source={source} />
            {showReason && source.reason && (
              <span className="block text-xs text-red-800">
                {source.reason}
              </span>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

function ImportDone({
  result,
  onClose,
  fetchLater,
}: {
  result: FeedListImportResult;
  onClose: () => void;
  fetchLater: boolean;
}) {
  const them = result.added === 1 ? "it" : "them";
  return (
    <div className="space-y-3" role="status">
      <p className="text-sm font-medium">
        {result.added === 0
          ? "No sources were added."
          : fetchLater
            ? `${sources(result.added)} added. Curio fetches ${them} with your first newspaper.`
            : `${sources(result.added)} added. Curio is fetching ${them} now.`}
      </p>
      <LeftOutList
        title="Not added"
        items={result.not_added}
        showReason={true}
      />
      <button
        type="button"
        onClick={onClose}
        className="px-4 py-2 bg-newspaper-900 text-white hover:bg-newspaper-700 transition-colors"
      >
        Done
      </button>
    </div>
  );
}

/**
 * The sources of a feed list (OPML file) from another RSS reader: which are
 * new, which the reader has already and which cannot be used. Only the new
 * ones the reader leaves ticked are added, and only after they confirm.
 */
export default function FeedListImport({
  file,
  onClose,
  fetchLater = false,
}: {
  file: File;
  onClose: () => void;
  /** In the first steps: fetched only with the first newspaper */
  fetchLater?: boolean;
}) {
  const queryClient = useQueryClient();
  const tooBig = file.size > MAX_FEED_LIST_BYTES;
  const preview = useQuery({
    queryKey: ["feed-list-preview", file.name, file.size, file.lastModified],
    queryFn: () => previewFeedList(file),
    enabled: !tooBig,
    retry: false,
    gcTime: 0,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
  // Unticked by the reader; every new source starts ticked
  const [unticked, setUnticked] = useState<Set<number>>(new Set());

  const importMutation = useMutation({
    mutationFn: (sources: { url: string; name: string }[]) =>
      importFeedList(sources, fetchLater ? { fetchLater } : undefined),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["feeds"] });
      queryClient.invalidateQueries({ queryKey: ["status"] });
    },
  });

  const listed = preview.data?.sources ?? [];
  const fresh = listed
    .map((source, index) => ({ source, index }))
    .filter(({ source }) => source.status === "new");
  const chosen = fresh.filter(({ index }) => !unticked.has(index));
  const toggle = (index: number) =>
    setUnticked((prev) => {
      const next = new Set(prev);
      if (next.has(index)) {
        next.delete(index);
      } else {
        next.add(index);
      }
      return next;
    });
  const limit = preview.data?.daily_limit;

  let content;
  if (importMutation.data) {
    content = (
      <ImportDone
        result={importMutation.data}
        onClose={onClose}
        fetchLater={fetchLater}
      />
    );
  } else if (tooBig || preview.isError) {
    content = (
      <p
        className="p-3 bg-red-50 border border-red-200 text-sm text-red-800"
        role="alert"
      >
        {tooBig
          ? "The file is larger than 1024 KB, more than a feed list needs. Choose the OPML file your RSS reader exported."
          : serverMessage(
              preview.error,
              "The file could not be read. Try again."
            )}
      </p>
    );
  } else if (preview.isPending) {
    content = (
      <p className="flex items-center gap-2 text-sm text-newspaper-700">
        <Loader2 className="w-4 h-4 animate-spin" />
        Reading the file…
      </p>
    );
  } else {
    content = (
      <div className="space-y-4">
        <div className="space-y-2">
          <p className="text-sm font-medium">
            {fresh.length === 0
              ? `The file lists ${sources(listed.length)}, none of them new.`
              : `${sources(chosen.length)} of ${listed.length} in the file will be added.`}
          </p>
          {fresh.length > 0 && limit != null && (
            <p className="text-sm text-newspaper-700">
              Your daily AI limit is {limit} articles, so rating the articles
              of new sources may take longer than usual.
            </p>
          )}
          {importMutation.isError && (
            <p className="text-sm text-red-800" role="alert">
              {serverMessage(
                importMutation.error,
                "Adding the sources failed. Try again."
              )}
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            {fresh.length > 0 && (
              <button
                type="button"
                onClick={() =>
                  importMutation.mutate(
                    chosen.map(({ source }) => ({
                      url: source.url,
                      name: source.name,
                    }))
                  )
                }
                disabled={chosen.length === 0 || importMutation.isPending}
                className="px-4 py-2 bg-newspaper-900 text-white hover:bg-newspaper-700 transition-colors disabled:opacity-50"
              >
                {importMutation.isPending
                  ? "Adding..."
                  : `Add ${sources(chosen.length)}`}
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

        {fresh.length > 0 && (
          <section>
            <div className="flex items-baseline justify-between gap-2 mb-1">
              <h4 className="text-sm font-semibold">New ({fresh.length})</h4>
              {fresh.length > 1 && (
                <button
                  type="button"
                  onClick={() =>
                    setUnticked(
                      chosen.length === 0
                        ? new Set()
                        : new Set(fresh.map(({ index }) => index))
                    )
                  }
                  className="text-xs underline text-newspaper-700 hover:text-newspaper-900 py-2"
                >
                  {chosen.length === 0 ? "Tick all" : "Untick all"}
                </button>
              )}
            </div>
            <ul className="space-y-1">
              {fresh.map(({ source, index }) => (
                <li key={index}>
                  <label className="flex items-start gap-3 py-1 text-sm cursor-pointer">
                    <input
                      type="checkbox"
                      checked={!unticked.has(index)}
                      onChange={() => toggle(index)}
                      className="mt-1 w-4 h-4 shrink-0"
                    />
                    <span className="min-w-0">
                      <SourceLine source={source} />
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          </section>
        )}
        <LeftOutList
          title="Already in Curio"
          items={listed.filter((s) => s.status === "already_added")}
          showReason={false}
        />
        <LeftOutList
          title="Cannot be used"
          items={listed.filter((s) => s.status === "unusable")}
          showReason={true}
        />
      </div>
    );
  }

  return (
    <div className="border border-newspaper-300 p-4 bg-newspaper-50">
      <h3 className="font-semibold mb-1">Import a feed list</h3>
      <p className="text-xs text-newspaper-600 mb-3 break-all">{file.name}</p>
      {content}
    </div>
  );
}
