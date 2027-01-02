import { useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, Newspaper, ThumbsDown, Ticket } from "lucide-react";
import {
  createFeed,
  deleteFeed,
  getFeeds,
  getLearned,
  getWorthSubscribing,
  updateFeed,
  removeLearnedSubject,
  removeOpenedSubject,
  resetLearnedSource,
} from "../../services/api";
import type {
  Feed,
  LearnedSource,
  LearnedSubject,
  OpenedSubject,
} from "../../types";
import { timeAgo } from "../../utils/serverTime";

/** A source's learned level in plain words */
export function levelWords(level: number): string {
  const strongly = Math.abs(level) >= 2 ? "strongly " : "";
  return level > 0 ? `${strongly}preferred` : `${strongly}put lower`;
}

function raisesWords(count: number): string {
  if (count === 0) return "raises no current articles";
  return count === 1 ? "raises 1 article" : `raises ${count} articles`;
}

function openedWords(count: number): string {
  return count === 1 ? "1 article opened" : `${count} articles opened`;
}

function heldBackWords(count: number): string {
  if (count === 0) return "holds back no current articles";
  return count === 1 ? "holds back 1 article" : `holds back ${count} articles`;
}

/** The server's reason when it has one, else a general message */
function apiMessage(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response
    ?.data?.detail;
  return typeof detail === "string" ? detail : "That did not work. Please try again.";
}

function feedName(feed: Feed): string {
  return feed.source_title || feed.title || feed.url;
}

// What a subscription changes: paywall marks and the order of stories
const SUBSCRIPTION_KEYS = [
  "feeds",
  "worthSubscribing",
  "learned",
  "articles",
  "newspaper",
  "newspapers",
  "relatedArticles",
  "savedArticles",
];

const inputClass =
  "min-w-0 w-full px-2 py-1.5 text-sm border border-newspaper-900 bg-white";

/** A subscription through the reader's personal feed address: renew or remove */
function PersonalRow({
  feed,
  busy,
  onRenew,
  onRemove,
}: {
  feed: Feed;
  busy: boolean;
  onRenew: (url: string) => Promise<unknown>;
  onRemove: () => void;
}) {
  const [renewing, setRenewing] = useState(false);
  const [url, setUrl] = useState("");
  const name = feedName(feed);
  return (
    <li
      aria-label={name}
      className="py-3 border-b border-newspaper-200 last:border-b-0"
    >
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <p className="font-semibold break-words">{name}</p>
          <p className="text-xs text-newspaper-600 break-words">
            Through your personal address ({feed.url})
          </p>
          {feed.failing_since && (
            <p className="text-xs text-red-700 mt-1">
              It stopped working: the address may have expired. Get a new one
              from the site and renew it here.
            </p>
          )}
        </div>
        <button
          type="button"
          className={actionButton}
          disabled={busy}
          onClick={() => setRenewing((value) => !value)}
        >
          Renew address
        </button>
        <button
          type="button"
          className={actionButton}
          disabled={busy}
          onClick={() => {
            if (
              confirm(
                `Remove your personal address for ${name}? Articles you already received stay yours.`
              )
            ) {
              onRemove();
            }
          }}
        >
          Remove
        </button>
      </div>
      {renewing && (
        <form
          className="mt-2 flex items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            onRenew(url.trim()).then(
              () => {
                setUrl("");
                setRenewing(false);
              },
              () => {} // The section shows the error
            );
          }}
        >
          <input
            type="url"
            required
            aria-label={`New personal address for ${name}`}
            placeholder="https://…"
            autoComplete="off"
            className={inputClass}
            value={url}
            onChange={(e) => setUrl(e.target.value)}
          />
          <button type="submit" className={actionButton} disabled={busy || !url.trim()}>
            Save
          </button>
        </form>
      )}
    </li>
  );
}

/** Add the personal feed address a paid site gave the reader */
function PersonalAddressForm({
  busy,
  onAdd,
}: {
  busy: boolean;
  onAdd: (name: string, url: string) => Promise<unknown>;
}) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  if (!open) {
    return (
      <button
        type="button"
        className={`${actionButton} mt-3`}
        onClick={() => setOpen(true)}
      >
        Add a personal feed address
      </button>
    );
  }
  return (
    <form
      aria-label="Your address from a paid site"
      className="mt-4 border-t border-newspaper-200 pt-3 space-y-2"
      onSubmit={(e) => {
        e.preventDefault();
        onAdd(name.trim(), url.trim()).then(
          () => {
            setName("");
            setUrl("");
            setOpen(false);
          },
          () => {} // The section shows the error
        );
      }}
    >
      <p className="text-sm text-newspaper-600">
        Many paid sites give their subscribers a feed address of their own. Curio
        keeps it secret: after saving it shows only the site, also to you, and its
        articles are yours alone.
      </p>
      <label className="block text-sm">
        <span className="font-semibold">Source name</span>
        <input
          type="text"
          className={inputClass}
          placeholder="The site's name"
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </label>
      <label className="block text-sm">
        <span className="font-semibold">Personal feed address</span>
        <input
          type="url"
          required
          autoComplete="off"
          className={inputClass}
          placeholder="https://…"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
        />
      </label>
      <div className="flex gap-2">
        <button type="submit" className={actionButton} disabled={busy || !url.trim()}>
          Add personal address
        </button>
        <button type="button" className={actionButton} onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
    </form>
  );
}

const actionButton =
  "shrink-0 px-3 py-1.5 text-sm border border-newspaper-900 font-semibold hover:bg-newspaper-900 hover:text-white transition-colors disabled:opacity-50";

/** A feed address's host, as the server writes it for a personal address */
function hostOf(url: string): string {
  try {
    return new URL(url).hostname.toLowerCase().replace(/^www\./, "");
  } catch {
    return "";
  }
}

function Row({
  label,
  children,
  action,
  busy,
  onAction,
}: {
  label: string;
  children: ReactNode;
  action: string;
  busy: boolean;
  onAction: () => void;
}) {
  return (
    <li
      aria-label={label}
      className="flex items-start gap-3 py-3 border-b border-newspaper-200 last:border-b-0"
    >
      <div className="min-w-0 flex-1">{children}</div>
      <button type="button" className={actionButton} disabled={busy} onClick={onAction}>
        {action}
      </button>
    </li>
  );
}

function SourceList({
  title,
  sources,
  busy,
  onReset,
}: {
  title: string;
  sources: LearnedSource[];
  busy: boolean;
  onReset: (source: LearnedSource) => void;
}) {
  if (sources.length === 0) return null;
  return (
    <div className="mt-3">
      <h4 className="text-xs font-semibold uppercase tracking-wider text-newspaper-600">
        {title}
      </h4>
      <ul aria-label={title}>
        {sources.map((source) => {
          const name = source.name ?? "Unnamed source";
          return (
            <Row
              key={source.feed_id}
              label={name}
              action="Reset"
              busy={busy}
              onAction={() => onReset(source)}
            >
              <p className="font-semibold break-words">{name}</p>
              <p className="text-sm text-newspaper-600">{levelWords(source.level)}</p>
            </Row>
          );
        })}
      </ul>
    </div>
  );
}

export default function LearnedSettings() {
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const { data, isLoading, isError } = useQuery({
    queryKey: ["learned"],
    queryFn: getLearned,
  });

  const afterChange = {
    onMutate: () => setError(null),
    onError: () => setError("That did not work. Please try again."),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["learned"] });
      queryClient.invalidateQueries({ queryKey: ["articles"] });
    },
  };
  const removeSubject = useMutation({
    mutationFn: (subject: LearnedSubject) => removeLearnedSubject(subject.article_id),
    ...afterChange,
  });
  const removeOpened = useMutation({
    mutationFn: (subject: OpenedSubject) => removeOpenedSubject(subject.open_ids),
    ...afterChange,
  });
  const resetSource = useMutation({
    mutationFn: (source: LearnedSource) => resetLearnedSource(source.feed_id),
    ...afterChange,
  });
  const { data: feeds = [] } = useQuery({ queryKey: ["feeds"], queryFn: getFeeds });
  const { data: hint } = useQuery({
    queryKey: ["worthSubscribing"],
    queryFn: getWorthSubscribing,
  });
  const [pick, setPick] = useState("");
  const subscribe = useMutation({
    mutationFn: ({ feedId, subscribed }: { feedId: number; subscribed: boolean }) =>
      updateFeed(feedId, { is_subscribed: subscribed }),
    onMutate: () => setError(null),
    onError: () => setError("That did not work. Please try again."),
    onSuccess: () => setPick(""),
    onSettled: () => {
      for (const key of SUBSCRIPTION_KEYS) {
        queryClient.invalidateQueries({ queryKey: [key] });
      }
    },
  });
  const afterSubscriptionChange = {
    onMutate: () => setError(null),
    onError: (e: unknown) => setError(apiMessage(e)),
    onSettled: () => {
      for (const key of SUBSCRIPTION_KEYS) {
        queryClient.invalidateQueries({ queryKey: [key] });
      }
    },
  };
  const addPersonal = useMutation({
    mutationFn: ({ name, url }: { name: string; url: string }) =>
      createFeed({ url, is_personal: true, source_title: name || undefined }),
    ...afterSubscriptionChange,
    onSettled: () => {
      afterSubscriptionChange.onSettled();
      queryClient.invalidateQueries({ queryKey: ["status"] });
    },
  });
  const renewPersonal = useMutation({
    mutationFn: ({ feedId, url }: { feedId: number; url: string }) =>
      updateFeed(feedId, { url }),
    ...afterSubscriptionChange,
  });
  const removePersonal = useMutation({
    mutationFn: (feedId: number) => deleteFeed(feedId),
    ...afterSubscriptionChange,
  });
  const busy =
    removeSubject.isPending ||
    removeOpened.isPending ||
    resetSource.isPending ||
    subscribe.isPending ||
    addPersonal.isPending ||
    renewPersonal.isPending ||
    removePersonal.isPending;

  const subscribed = feeds.filter((f) => f.is_subscribed);
  const coveredHosts = new Set(
    feeds.filter((f) => f.is_personal).map((f) => f.url.split(" · ")[0])
  );
  const available = feeds.filter((f) => !f.is_subscribed);
  const hintArticles =
    hint &&
    (hint.article_count === 1
      ? "1 paywalled article"
      : `${hint.article_count} paywalled articles`);

  const subjects = data?.subjects ?? [];
  const opened = data?.opened ?? [];
  const sources = data?.sources ?? [];
  const preferred = sources.filter((s) => s.level > 0);
  const putLower = sources.filter((s) => s.level < 0);

  return (
    <div className="space-y-8">
      <div>
        <h2 className="newspaper-heading text-2xl mb-2">What Curio learned</h2>
        <p className="text-sm text-newspaper-600">
          What Curio learned from your votes and the articles you open. Correct it here;
          the next newspaper follows.
        </p>
      </div>

      {error && (
        <p
          role="alert"
          className="px-4 py-2 text-sm border border-red-300 bg-red-50 text-red-800"
        >
          {error}
        </p>
      )}

      {isLoading ? (
        <p className="text-newspaper-600">Loading…</p>
      ) : isError ? (
        <p role="alert" className="text-red-800">
          Could not load what Curio learned.
        </p>
      ) : (
        <>
          <section className="border border-newspaper-300 p-4 sm:p-6 bg-white">
            <div className="flex items-center gap-2 mb-1">
              <ThumbsDown className="w-5 h-5" aria-hidden="true" />
              <h3 className="font-semibold text-lg">Subjects held back</h3>
            </div>
            {subjects.length === 0 ? (
              <p className="text-sm text-newspaper-600">
                Nothing learned here yet. When you vote an article down, Curio scores
                similar articles lower and lists it here.
              </p>
            ) : (
              <>
                <p className="text-sm text-newspaper-600">
                  Articles you voted down. Curio scores similar articles lower.
                </p>
                <ul aria-label="Subjects held back">
                  {subjects.map((subject) => (
                    <Row
                      key={subject.article_id}
                      label={subject.title}
                      action="Remove"
                      busy={busy}
                      onAction={() => removeSubject.mutate(subject)}
                    >
                      <p className="font-semibold break-words">{subject.title}</p>
                      <p className="text-sm text-newspaper-600">
                        {[
                          subject.source,
                          subject.downvoted_at &&
                            `voted down ${timeAgo(subject.downvoted_at)}`,
                          heldBackWords(subject.held_back),
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      </p>
                    </Row>
                  ))}
                </ul>
              </>
            )}
          </section>

          <section className="border border-newspaper-300 p-4 sm:p-6 bg-white">
            <div className="flex items-center gap-2 mb-1">
              <BookOpen className="w-5 h-5" aria-hidden="true" />
              <h3 className="font-semibold text-lg">Subjects you read more of</h3>
            </div>
            {opened.length === 0 ? (
              <p className="text-sm text-newspaper-600">
                Nothing learned here yet. Curio learns this from articles on a subject
                you opened more than once. Such articles then rate a little higher.
              </p>
            ) : (
              <>
                <p className="text-sm text-newspaper-600">
                  Subjects you opened more than once. Curio rates new articles on them
                  a little higher. Remove forgets those opens.
                </p>
                <ul aria-label="Subjects you read more of">
                  {opened.map((subject) => (
                    <Row
                      key={subject.open_ids.join("-")}
                      label={subject.example_titles[0] ?? "Opened subject"}
                      action="Remove"
                      busy={busy}
                      onAction={() => removeOpened.mutate(subject)}
                    >
                      <ul className="font-semibold">
                        {subject.example_titles.map((title) => (
                          <li key={title} className="break-words">
                            {title}
                          </li>
                        ))}
                      </ul>
                      <p className="text-sm text-newspaper-600">
                        {[
                          subject.sources.join(", "),
                          openedWords(subject.opens),
                          raisesWords(subject.raises),
                          `last opened ${timeAgo(subject.last_opened_at)}`,
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      </p>
                    </Row>
                  ))}
                </ul>
              </>
            )}
          </section>

          <section className="border border-newspaper-300 p-4 sm:p-6 bg-white">
            <div className="flex items-center gap-2 mb-1">
              <Newspaper className="w-5 h-5" aria-hidden="true" />
              <h3 className="font-semibold text-lg">Sources</h3>
            </div>
            {sources.length === 0 ? (
              <p className="text-sm text-newspaper-600">
                Nothing learned here yet. Curio learns which sources you prefer from the
                articles you open and vote down.
              </p>
            ) : (
              <>
                <p className="text-sm text-newspaper-600">
                  A preferred source leads a story it shares with others. Reset makes a
                  source neutral; Curio can learn it again from then on.
                </p>
                <SourceList
                  title="Preferred"
                  sources={preferred}
                  busy={busy}
                  onReset={(s) => resetSource.mutate(s)}
                />
                <SourceList
                  title="Put lower"
                  sources={putLower}
                  busy={busy}
                  onReset={(s) => resetSource.mutate(s)}
                />
              </>
            )}
          </section>

          <section className="border border-newspaper-300 p-4 sm:p-6 bg-white">
            <div className="flex items-center gap-2 mb-1">
              <Ticket className="w-5 h-5" aria-hidden="true" />
              <h3 className="font-semibold text-lg">Subscriptions</h3>
            </div>
            <p className="text-sm text-newspaper-600">
              Curio treats paywalled articles of a source you subscribe to as free for
              you.
            </p>
            {hint && (
              <div className="mt-3 flex flex-wrap items-center gap-3">
                <p className="text-sm text-newspaper-600 italic min-w-0 break-words">
                  You ran into {hintArticles} from {hint.source} in the last {hint.days}{" "}
                  days, which might be worth a subscription.
                </p>
                <button
                  type="button"
                  className={actionButton}
                  disabled={busy}
                  onClick={() =>
                    subscribe.mutate({ feedId: hint.feed_id, subscribed: true })
                  }
                >
                  {`Subscribe to ${hint.source}`}
                </button>
              </div>
            )}
            {subscribed.length === 0 ? (
              <p className="mt-3 text-sm text-newspaper-600">
                You subscribe to no source yet.
              </p>
            ) : (
              <ul aria-label="Subscriptions" className="mt-2">
                {subscribed.map((feed) =>
                  feed.is_personal ? (
                    <PersonalRow
                      key={feed.id}
                      feed={feed}
                      busy={busy}
                      onRenew={(url) =>
                        renewPersonal.mutateAsync({ feedId: feed.id, url })
                      }
                      onRemove={() => removePersonal.mutate(feed.id)}
                    />
                  ) : coveredHosts.has(hostOf(feed.url)) ? (
                    <li
                      key={feed.id}
                      aria-label={feedName(feed)}
                      className="py-3 border-b border-newspaper-200 last:border-b-0"
                    >
                      <p className="font-semibold break-words">{feedName(feed)}</p>
                      <p className="text-sm text-newspaper-600">
                        {`Follows your personal address for ${hostOf(feed.url)}`}
                      </p>
                    </li>
                  ) : (
                  <Row
                    key={feed.id}
                    label={feedName(feed)}
                    action="Remove"
                    busy={busy}
                    onAction={() =>
                      subscribe.mutate({ feedId: feed.id, subscribed: false })
                    }
                  >
                    <p className="font-semibold break-words">{feedName(feed)}</p>
                  </Row>
                  )
                )}
              </ul>
            )}
            {available.length > 0 && (
              <div className="mt-3 flex items-center gap-2">
                <select
                  aria-label="Source to subscribe to"
                  className="min-w-0 flex-1 px-2 py-1.5 text-sm border border-newspaper-900 bg-white"
                  value={pick}
                  onChange={(e) => setPick(e.target.value)}
                >
                  <option value="">Choose a source…</option>
                  {available.map((feed) => (
                    <option key={feed.id} value={feed.id}>
                      {feedName(feed)}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className={actionButton}
                  disabled={busy || !pick}
                  onClick={() =>
                    subscribe.mutate({ feedId: Number(pick), subscribed: true })
                  }
                >
                  Add
                </button>
              </div>
            )}
            <PersonalAddressForm
              busy={busy}
              onAdd={(name, url) => addPersonal.mutateAsync({ name, url })}
            />
          </section>
        </>
      )}
    </div>
  );
}
