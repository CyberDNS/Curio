import { useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, Newspaper, ThumbsDown } from "lucide-react";
import {
  getLearned,
  removeLearnedSubject,
  removeOpenedSubject,
  resetLearnedSource,
} from "../../services/api";
import type { LearnedSource, LearnedSubject, OpenedSubject } from "../../types";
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

const actionButton =
  "shrink-0 px-3 py-1.5 text-sm border border-newspaper-900 font-semibold hover:bg-newspaper-900 hover:text-white transition-colors disabled:opacity-50";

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
  const busy = removeSubject.isPending || removeOpened.isPending || resetSource.isPending;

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
        </>
      )}
    </div>
  );
}
